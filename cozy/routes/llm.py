"""LLM proxy routes — forward chat requests to OpenAI-compatible endpoints.

A reply is read from the model by a thread of its own, not by the request
that asked for it, and that thread saves it to its chat. A page follows the
reply over SSE and may leave and come back; see the Replies section below.

An endpoint on anthropic.com, or one whose path ends in /messages, speaks
Claude's Messages API instead. The browser never knows: requests are
translated on the way out and replies back into the Chat Completions shape
api.js already reads.
"""

import json
import logging
import sqlite3
import threading
import time
from urllib.parse import urlsplit

import requests as http_requests
from flask import Blueprint, request, jsonify, Response

from cozy.routes.messages import insert_message, insert_swipe
from cozy.routes.settings import get_settings
from cozy.shared import get_db, json_body, not_found, text_field
from cozy.summarizer import close_incomplete_thinking, strip_thinking_content

log = logging.getLogger('cozy')

llm_bp = Blueprint('llm', __name__)


def _provider_message(body):
    """The reason a provider gave in an error body, or '' when there is none.

    OpenAI-style APIs nest it as {"error": {"message": ...}}; others use a bare
    "error", "message" or "detail" string. A non-JSON body is passed through
    unless it is an HTML error page, which reads as noise in a toast.
    """
    body = (body or '').strip()
    try:
        data = json.loads(body)
    except ValueError:
        return '' if body.startswith('<') else body[:300]
    if not isinstance(data, dict):
        return body[:300]
    error = data.get('error')
    if isinstance(error, dict):
        error = error.get('message')
    message = error or data.get('message') or data.get('detail')
    return message.strip()[:300] if isinstance(message, str) else body[:300]


def _status_error(status, reason, url, body):
    """An HTTP error from the model server as the sentence a user sees.

    The status a newcomer is most likely to meet gets the fix it usually
    means; the provider's own reason follows, since it names the bad model
    id or rejected parameter when there is one.
    """
    hint = {
        401: 'The server turned down the API key.',
        402: 'The provider says the account is out of credits.',
        403: 'The server refused the request. Check the API key and that it may use this model.',
        404: f'Nothing found at {url}. Check that the endpoint ends in /v1 and the model name is right.',
        429: 'The server is rate limiting requests. Wait a moment, then retry.',
    }.get(status)
    message = f'{status} {reason}.'
    if hint:
        message += f' {hint}'
    detail = _provider_message(body)
    if detail:
        message += f' It said: {detail}'
    return message


def _error_detail(e):
    """A RequestException as the message a user sees.

    A server that can't be reached at all gets a sentence naming the host
    instead of urllib3's retry chain, and an HTTP error status gets
    _status_error(). Certificate and proxy failures keep their own wording,
    since "couldn't reach" would point at the wrong fix.
    """
    if isinstance(e, http_requests.ConnectionError) and not isinstance(
            e, (http_requests.exceptions.SSLError, http_requests.exceptions.ProxyError)):
        host = urlsplit(getattr(e.request, 'url', '')).netloc or 'the model server'
        return f"Couldn't reach {host}. Is the model server running?"
    resp = getattr(e, 'response', None)
    if resp is not None:
        url = getattr(e.request, 'url', None) or resp.url
        return _status_error(resp.status_code, resp.reason, url, resp.text)
    return str(e)


# ── Claude's Messages API ───────────────────────────────────────────────────

ANTHROPIC_VERSION = '2026-10-21'

# The Chat Completions fields Claude also takes. Everything else Cozy sends is a
# sampler it doesn't have, and the Messages API rejects fields it doesn't know.
# temperature, top_p and top_k are among them on this API version.
ANTHROPIC_FIELDS = {'max_tokens', 'stop_sequences', 'metadata', 'thinking', 'output_config',
                    'service_tier', 'inference_geo', 'cache_control', 'stream'}

CACHED = {'type': 'ephemeral'}


def is_anthropic(endpoint):
    """Whether an endpoint speaks Claude's Messages API rather than Chat Completions."""
    parts = urlsplit((endpoint or '').strip())
    host = (parts.hostname or '').lower()
    return (host == 'anthropic.com' or host.endswith('.anthropic.com')
            or parts.path.rstrip('/').endswith('/messages'))


def _upstream(endpoint, api_key, path):
    """The URL and headers for one call to the model server.

    ``path`` is the Chat Completions name, 'chat/completions' or 'models'. A
    Claude endpoint may be typed as the bare host, the /v1 base, or the full
    /v1/messages URL; all three reach the same two paths.
    """
    base = endpoint.strip().rstrip('/')
    headers = {'Content-Type': 'application/json'}
    if not is_anthropic(endpoint):
        if api_key:
            headers['Authorization'] = f'Bearer {api_key}'
        return f'{base}/{path}', headers
    base = base.removesuffix('/messages')
    if not urlsplit(base).path:
        base += '/v1'
    headers['anthropic-version'] = ANTHROPIC_VERSION
    if api_key:
        headers['x-api-key'] = api_key
    return f'{base}/{"messages" if path == "chat/completions" else path}', headers


def to_anthropic(payload):
    """A Chat Completions payload as a Messages API request.

    System turns move to the top-level ``system`` field, and two cache
    breakpoints go in: one on the system prompt, which outlives many turns, and
    one on the latest reply, the end of the history the next request repeats.
    The final user turn is left out of the cache because the post-history
    template rewrites it every turn, so a breakpoint there would never be read.
    """
    body = {key: value for key, value in payload.items() if key in ANTHROPIC_FIELDS}
    body['model'] = payload.get('model')
    body.setdefault('max_tokens', 8192)
    stop = payload.get('stop')
    if stop and 'stop_sequences' not in body:
        body['stop_sequences'] = [stop] if isinstance(stop, str) else list(stop)
    turns = payload.get('messages') or []
    system = '\n\n'.join(m['content'] for m in turns if m.get('role') == 'system' and m.get('content'))
    if system:
        body['system'] = [{'type': 'text', 'text': system, 'cache_control': CACHED}]
    messages = [{'role': m['role'], 'content': m['content']} for m in turns
                if m.get('role') in ('user', 'assistant') and m.get('content')]
    for message in reversed(messages):
        if message['role'] == 'assistant':
            message['content'] = [{'type': 'text', 'text': message['content'], 'cache_control': CACHED}]
            break
    body['messages'] = messages
    return body


def _finish_reason(stop_reason):
    return 'length' if stop_reason == 'max_tokens' else 'stop'


def from_anthropic_message(body):
    """A non-streaming Messages response in the Chat Completions shape.

    Anything that isn't a Messages response passes through untouched, so the
    caller's own checks for a malformed body still apply.
    """
    if not isinstance(body, dict) or not isinstance(body.get('content'), list):
        return body
    text = ''.join(block.get('text', '') for block in body['content']
                   if isinstance(block, dict) and block.get('type') == 'text')
    return {'choices': [{'message': {'role': 'assistant', 'content': text},
                         'finish_reason': _finish_reason(body.get('stop_reason'))}]}


def from_anthropic_event(event):
    """One Messages stream event as the chunk the browser reads.

    Returns a Chat Completions chunk, an ``{"error": ...}`` the browser shows,
    '[DONE]' at the end of the message, or None for the bookkeeping events
    (message_start, ping, block starts and stops) that carry nothing to show.
    """
    kind = event.get('type')
    if kind == 'content_block_delta':
        delta = event.get('delta') or {}
        if delta.get('type') == 'text_delta':
            return {'choices': [{'delta': {'content': delta.get('text', '')}}]}
        if delta.get('type') == 'thinking_delta':
            return {'choices': [{'delta': {'reasoning_content': delta.get('thinking', '')}}]}
    elif kind == 'message_delta':
        stop_reason = (event.get('delta') or {}).get('stop_reason')
        if stop_reason == 'refusal':
            return {'error': 'Claude declined to continue this reply.'}
        if stop_reason:
            chunk = {'choices': [{'delta': {}, 'finish_reason': _finish_reason(stop_reason)}]}
            # Every token Claude wrote, its thinking among them.
            output_tokens = (event.get('usage') or {}).get('output_tokens')
            if output_tokens is not None:
                chunk['usage'] = {'completion_tokens': output_tokens}
            return chunk
    elif kind == 'message_stop':
        return '[DONE]'
    elif kind == 'error':
        error = event.get('error') or {}
        return {'error': f"Claude's API reported an error: {error.get('message') or error.get('type') or 'unknown'}"}
    return None


def _llm_settings():
    """Return (endpoint, api_key, model) from DB."""
    s = get_settings()
    return s.get('api_endpoint', ''), s.get('api_key', ''), s.get('api_model', '')


def _summary_llm_settings():
    """Return summarizer settings, falling back to the main connection per field."""
    s = get_settings()
    return (
        s.get('summary_api_endpoint') or s.get('api_endpoint', ''),
        s.get('summary_api_key') or s.get('api_key', ''),
        s.get('summary_api_model') or s.get('api_model', ''),
    )


def _listed_models(body):
    """The models in a /models response, each a dict with a text ``id``.

    OpenAI-compatible servers answer ``{"data": [...]}``. Some providers
    (aionlabs) use ``{"models": [...]}``, some send the list with nothing
    around it, and some list bare names instead of objects.
    """
    if isinstance(body, dict):
        body = body.get('data') or body.get('models')
    if not isinstance(body, list):
        return []
    models = ({'id': m} if isinstance(m, str) else m for m in body)
    return [m for m in models if isinstance(m, dict) and m.get('id') and isinstance(m['id'], str)]


@llm_bp.route('/api/llm/models', methods=['GET'])
def list_models():
    profile = request.args.get('profile', 'main')
    if profile not in ('main', 'summary'):
        return jsonify({'ok': False, 'error': 'Invalid model profile'}), 400

    if profile == 'summary':
        endpoint, api_key, _ = _summary_llm_settings()
    else:
        endpoint, api_key, _ = _llm_settings()
    if not endpoint:
        return jsonify({'ok': False, 'error': 'No endpoint configured'}), 400
    url, headers = _upstream(endpoint, api_key, 'models')
    # Claude's list pages at 20 by default.
    params = {'limit': 1000} if is_anthropic(endpoint) else None
    try:
        r = http_requests.get(url, headers=headers, params=params, timeout=10)
        r.raise_for_status()
        data = _listed_models(r.json())
        models = sorted(m['id'] for m in data)
        # Claude names the context window max_input_tokens.
        model_details = {m['id']: m.get('context_length') or m['max_input_tokens']
                         for m in data if m.get('context_length') or m.get('max_input_tokens')}
        return jsonify({'ok': True, 'models': models, 'model_details': model_details})
    except http_requests.RequestException as e:
        error = _error_detail(e)
        log.warning('Model list failed: %s', error)
        return jsonify({'ok': False, 'error': error}), 502


@llm_bp.route('/api/llm/test', methods=['POST'])
def test_llm():
    endpoint, api_key, model = _llm_settings()
    if not endpoint:
        return jsonify({'ok': False, 'error': 'No endpoint configured'}), 400
    if not model:
        return jsonify({'ok': False, 'error': 'No model selected'}), 400
    url, headers = _upstream(endpoint, api_key, 'chat/completions')
    payload = {
        'model': model,
        'messages': [{'role': 'user', 'content': 'Say "hello" and nothing else.'}],
        'max_tokens': 10,
    }
    anthropic = is_anthropic(endpoint)
    if anthropic:
        # Current Claude models always think, and ten tokens can run out
        # before the hello does.
        payload = to_anthropic({**payload, 'max_tokens': 1024})
    try:
        r = http_requests.post(url, json=payload, headers=headers, timeout=15)
        r.raise_for_status()
        try:
            body = r.json()
        except ValueError:
            return jsonify({'ok': False, 'error': 'Upstream returned a non-JSON response'}), 502
        if anthropic:
            body = from_anthropic_message(body)
        # Providers may return null content (reasoning-only output), an
        # empty choices list, or a non-dict body — none of those may 500.
        message = {}
        if isinstance(body, dict):
            choices = body.get('choices') or []
            if choices and isinstance(choices[0], dict):
                message = choices[0].get('message') or {}
        reply = message.get('content') or ''
        if not isinstance(reply, str):
            reply = str(reply)
        return jsonify({'ok': True, 'reply': reply.strip()})
    except http_requests.RequestException as e:
        error = _error_detail(e)
        log.warning('Connection test failed: %s', error)
        return jsonify({'ok': False, 'error': error}), 502


# ── Replies ─────────────────────────────────────────────────────────────────
# Kept in memory, as the summary jobs are: Docker runs one gunicorn worker, and
# a restart loses a reply that was still being written.

# How long a finished reply stays on record. A page that loaded its chat just
# before the reply was saved asks for it just after, and has to be told to look
# again rather than that nothing is there.
REPLY_KEPT_SECONDS = 15

# How long a page following a reply hears nothing before a comment line goes
# out. Writing is the only way to find out that the page has gone, and a thread
# waits on each one that hasn't been found out yet.
FOLLOW_IDLE_SECONDS = 15


class Reply:
    """A reply being written, as the pages following it need it."""

    def __init__(self, chat_id, message_id):
        self.chat_id = chat_id
        # The message this is a new swipe of, or None for a new message.
        self.message_id = message_id
        # Every SSE payload so far, replayed to a page that joins late.
        self.events = []
        self.reasoning = []
        self.content = []
        # The tokens the model wrote, thinking included, if its API said.
        self.output_tokens = None
        self.done = False
        # What ended it early, if a failure did, and whether part of it was kept.
        self.error = None
        self.cut_short = False
        self.changed = threading.Condition()


# chat id -> its Reply. One at a time per chat.
_replies = {}
_replies_lock = threading.Lock()


def _relay(reply, payload, reasoning='', content=''):
    """Pass one of the model's chunks on. False once a Stop has ended the reply."""
    with reply.changed:
        if reply.done:
            return False
        reply.events.append(payload)
        reply.reasoning.append(reasoning)
        reply.content.append(content)
        reply.changed.notify_all()
        return True


def _save_reply(reply, text):
    with get_db() as conn:
        if reply.message_id:
            return insert_swipe(conn, reply.message_id, text, reply.output_tokens)
        return insert_message(conn, reply.chat_id, 'character', text,
                              output_tokens=reply.output_tokens)


def _finish(reply, whole=False, error=None):
    """End a reply: save what it came to and tell the pages following it.

    Runs once, for whichever comes first of the stream's own end and a Stop. A
    reply that ran to its end is saved as it stands. One cut short, by a Stop
    or an error, is kept only if some of the response itself arrived: reasoning
    is left out of every later prompt, so on its own it would be a blank
    message.
    """
    with reply.changed:
        if reply.done:
            return
        text = ''.join(reply.content)
        reasoning = ''.join(reply.reasoning)
        if reasoning:
            text = f'<think>{reasoning}</think>{text}'
        # A provider that escapes its JSON can split an emoji between two
        # chunks, half in each. Joined here they are still two halves, which
        # the database refuses: the save raised, the reply never ended, and its
        # chat took no other until a restart. The page reads the two as one
        # character, so they are made one here, and a half left over a mark.
        text = text.encode('utf-16', 'surrogatepass').decode('utf-16', 'replace')
        if not whole:
            text = close_incomplete_thinking(text) if strip_thinking_content(text) else ''
        try:
            if text.strip():
                # Ahead of the error, which is where a page stops reading.
                reply.events.append(json.dumps({'saved': _save_reply(reply, text.strip())}))
                reply.cut_short = bool(error)
        except sqlite3.Error as e:
            # Its chat was deleted meanwhile, or the database would not take it.
            log.error('Chat reply could not be saved: %s', e)
            error = f'The reply could not be saved: {e}'
        if error:
            reply.events.append(json.dumps({'error': error}))
        elif not whole:
            # A Stop is an ending. Without this the page reads it as a dropped connection.
            reply.events.append('[DONE]')
        reply.error = error
        reply.done = True
        reply.changed.notify_all()
    if error:
        # Kept for the page that comes back to it: see follow_chat().
        return
    forget = threading.Timer(REPLY_KEPT_SECONDS, _forget, (reply,))
    forget.daemon = True
    forget.start()


def _forget(reply):
    with _replies_lock:
        if _replies.get(reply.chat_id) is reply:
            del _replies[reply.chat_id]


def _write_reply(reply, url, headers, body, anthropic, logged_url):
    """Read a reply from the model to its end, whether or not a page is listening."""
    token_count = 0
    # Diagnostics for truncation reports: why did the stream stop?
    #   finish_reason 'length' -> hit max_tokens (raise it / reasoning ate it)
    #   finish_reason 'stop'   -> model decided it was done
    #   saw_done False         -> upstream/proxy severed the stream early
    finish_reason = None
    saw_done = False
    # What went wrong, for the log and for the page.
    error = None
    shown_error = None
    whole = False
    started = time.monotonic()
    first_chunk_after = None
    try:
        # (connect, read) tuple: bound the connection attempt at 10s, but
        # never time out waiting for tokens. Slow local backends (llama.cpp
        # on weak hardware) can take minutes on prompt prefill before the
        # first token; the user stops a runaway generation with the Stop
        # button instead. See issue #6.
        with http_requests.post(url, json=body, headers=headers, timeout=(10, None), stream=True) as r:
            if not r.ok:
                # Read the body before raising — the provider's actual
                # complaint (bad model id, rejected parameter, …) lives
                # there, and raise_for_status() discards it.
                r.encoding = 'utf-8'
                error = (f'{r.status_code} {r.reason} from {logged_url}: '
                         f'{(r.text or "").strip()[:500]}')
                shown_error = _status_error(r.status_code, r.reason, url, r.text)
                return
            # Split on \n alone. Decoded lines go through str.splitlines(),
            # which also breaks at U+2028, U+2029 and U+0085 — characters
            # JSON may carry unescaped — and the halves of that event were
            # dropped as unparseable.
            for raw in r.iter_lines(delimiter=b'\n'):
                line = raw.decode('utf-8', 'replace').rstrip('\r')
                # SSE allows "data:" with or without the space after it;
                # the browser reads this proxy's own "data: " form.
                if not line.startswith('data:'):
                    continue
                payload = line[5:].removeprefix(' ')
                chunk = None
                if anthropic:
                    try:
                        chunk = from_anthropic_event(json.loads(payload))
                    except (ValueError, AttributeError):
                        continue
                    if chunk is None:
                        continue
                    payload = chunk if chunk == '[DONE]' else json.dumps(chunk)
                if payload.startswith('[DONE]'):
                    saw_done = True
                    _relay(reply, '[DONE]')
                    break
                if first_chunk_after is None:
                    first_chunk_after = time.monotonic() - started
                # The reply is put together here as the page puts it together
                # from the same chunks, since this is the copy that is saved.
                reasoning = content = ''
                try:
                    if chunk is None:
                        chunk = json.loads(payload)
                    if chunk.get('error'):
                        # The provider gave up mid-reply. Not passed on as it
                        # is: what was kept has to reach the page first.
                        error = shown_error = _provider_message(payload)
                        return
                    # The last chunk of a Chat Completions stream asked for
                    # usage carries it and no choices.
                    usage = chunk.get('usage') or {}
                    if isinstance(usage.get('completion_tokens'), int):
                        reply.output_tokens = usage['completion_tokens']
                    choice = chunk.get('choices', [{}])[0]
                    delta = choice.get('delta') or {}
                    reasoning = delta.get('reasoning_content') or delta.get('reasoning') or ''
                    content = delta.get('content') or ''
                    if content:
                        token_count += 1
                    if choice.get('finish_reason'):
                        finish_reason = choice['finish_reason']
                except (ValueError, IndexError, AttributeError, TypeError):
                    # A chunk shaped unlike the rest must not end the reply it
                    # belongs to.
                    pass
                if not _relay(reply, payload, str(reasoning), str(content)):
                    return
            whole = True
    except http_requests.RequestException as e:
        # The raw exception for the log, the readable one for the toast.
        error = e
        shown_error = _error_detail(e)
    finally:
        stopped = reply.done
        took = time.monotonic() - started
        first = '' if first_chunk_after is None else f', first after {first_chunk_after:.1f}s'
        if error:
            log.error('Chat request failed after %.1fs: %s', took, error)
        elif stopped:
            log.info('Chat reply stopped after %.1fs%s: %d chunks', took, first, token_count)
        elif not saw_done and finish_reason is None:
            # No [DONE] and no finish_reason: the upstream connection ended
            # mid-stream. Usually a reverse proxy / load balancer timeout or
            # response buffering in front of the endpoint. Surfaces to the
            # user as a silently truncated reply.
            log.warning('Chat reply ended without [DONE] or a finish reason after '
                        '%.1fs%s: %d chunks (a proxy closed or buffered the stream?)',
                        took, first, token_count)
        else:
            # 'length' means max_tokens ran out, often to reasoning output.
            log.info('Chat reply in %.1fs%s: %d chunks, finish %s',
                     took, first, token_count, finish_reason or '(none)')
        if log.isEnabledFor(logging.DEBUG):
            text = ''.join(reply.content)
            preview = (text[:200] + '…') if len(text) > 200 else text
            log.debug('  Text:   %s', preview)
        _finish(reply, whole, shown_error)


def _follow(reply):
    """The SSE response that plays a reply from its start and keeps up with it."""
    def events():
        # The status and headers only leave with the first chunk of the body.
        # Before the model's first word there is nothing to replay, and a page
        # rejoining then would wait that long to hear a reply is there at all:
        # with nothing drawn and Send free, only to be told one is under way.
        yield ': following\n\n'
        sent = 0
        while True:
            with reply.changed:
                reply.changed.wait_for(
                    lambda: reply.done or len(reply.events) > sent, FOLLOW_IDLE_SECONDS)
                batch, done = reply.events[sent:], reply.done
            sent += len(batch)
            yield ''.join(f'data: {event}\n\n' for event in batch) or ': waiting\n\n'
            if done:
                return

    headers = {'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'}
    if reply.message_id:
        headers['X-Swipe-Of'] = str(reply.message_id)
    return Response(events(), content_type='text/event-stream', headers=headers)


@llm_bp.route('/api/llm/chat', methods=['POST'])
def llm_chat():
    """Start the reply to a chat and follow it.

    ``chat_id`` names the chat, and ``message_id`` the message to add the
    reply to as a new swipe, where it is not a new message. ``user_message`` in
    the body is the message being sent, ``{content, persona_id}``, saved here
    with the reply started, and named first on the stream as ``{"sent": row}``.
    Saved by a request of its own, it was parted from its reply whenever the
    page was stopped between the two: a phone locked straight after Send kept
    the message and never asked for the reply.
    """
    endpoint, api_key, _ = _llm_settings()
    if not endpoint:
        return jsonify({'ok': False, 'error': 'No endpoint configured'}), 400
    data = json_body()
    if not data:
        return jsonify({'ok': False, 'error': 'Invalid or missing JSON body'}), 400
    # Cozy's, not the model's, so it goes no further than here.
    sent = data.pop('user_message', None)
    if sent is not None and not (isinstance(sent, dict) and text_field(sent, 'content')):
        return jsonify({'ok': False, 'error': 'user_message needs content'}), 400
    if not data.get('model'):
        return jsonify({'ok': False, 'error': 'No model specified'}), 400
    chat_id = request.args.get('chat_id', type=int)
    message_id = request.args.get('message_id', type=int)
    if not chat_id:
        # A page loaded before replies were saved here still sends none.
        return jsonify({'ok': False, 'error': 'chat_id is required. Reload the page.'}), 400
    with get_db() as conn:
        if message_id:
            found = conn.execute('SELECT 1 FROM messages WHERE id=? AND chat_id=?',
                                 (message_id, chat_id)).fetchone()
        else:
            found = conn.execute('SELECT 1 FROM chats WHERE id=?', (chat_id,)).fetchone()
    if not found:
        return not_found('Message' if message_id else 'Chat')

    data['stream'] = True
    anthropic = is_anthropic(endpoint)
    if not anthropic:
        # The count of tokens the reply took, reasoning included, comes only
        # when asked for.
        data.setdefault('stream_options', {'include_usage': True})
    url, headers = _upstream(endpoint, api_key, 'chat/completions')

    reply = Reply(chat_id, message_id)
    with _replies_lock:
        running = _replies.get(chat_id)
        if running and not running.done:
            return jsonify({'ok': False, 'error': 'A reply is already being written in this chat'}), 409
        if sent:
            with get_db() as conn:
                row = insert_message(conn, chat_id, 'user', text_field(sent, 'content'), sent.get('persona_id'))
            if row is None:
                return not_found('Persona')
            reply.events.append(json.dumps({'sent': row}))
        _replies[chat_id] = reply

    # One line at INFO says what was asked of which server. Chat text is
    # private, so previews and the samplers (Extra request parameters can
    # carry anything) wait for DEBUG, and credentials typed into the endpoint
    # never reach the log.
    parts = urlsplit(url)
    logged_url = parts._replace(netloc=parts.netloc.rpartition('@')[2], query='').geturl()
    log.info('Chat request: model %s, %d messages, to %s',
             data.get('model'), len(data.get('messages', [])), logged_url)
    if log.isEnabledFor(logging.DEBUG):
        for msg in data.get('messages', []):
            role = msg.get('role', '?')
            content = msg.get('content', '')
            preview = (content[:120] + '…') if len(content) > 120 else content
            log.debug('  [%s] %s', role, preview)
        samplers = {k: v for k, v in data.items()
                    if k not in ('model', 'messages', 'stream')}
        if samplers:
            log.debug('  Samplers: %s', json.dumps(samplers))

    threading.Thread(
        target=_write_reply,
        args=(reply, url, headers, to_anthropic(data) if anthropic else data, anthropic, logged_url),
        daemon=True,
    ).start()
    return _follow(reply)


@llm_bp.route('/api/llm/chat', methods=['GET'])
def follow_chat():
    """Rejoin the reply being written for a chat, from its first word.

    204 when there is none. 205 when one ended moments ago: the chat this page
    holds may be from before it was saved, so the page should load it again.

    A reply that failed is answered with why, as JSON, to the first page that
    asks. The failure went out on the reply's own stream, but the page that
    sent for it may have been long gone by then, a phone in a pocket, and would
    come back to a message with no reply and nothing to say what happened. It
    stays on record until it is told once or the chat is asked for another.
    """
    reply = _replies.get(request.args.get('chat_id', type=int))
    if not reply:
        return '', 204
    if reply.error:
        _forget(reply)
        return jsonify({'error': reply.error, 'cut_short': reply.cut_short, 'swipe_of': reply.message_id})
    if reply.done:
        return '', 205
    return _follow(reply)


@llm_bp.route('/api/llm/chat', methods=['DELETE'])
def stop_chat():
    """Stop the reply being written for a chat, keeping what has arrived of it.

    The pages following it hear the ending on their streams. The request to
    the model is closed when its next chunk arrives and finds nobody waiting.
    """
    reply = _replies.get(request.args.get('chat_id', type=int))
    if reply:
        _finish(reply)
    return jsonify({'ok': True})
