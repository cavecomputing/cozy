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
import socket
import sqlite3
import threading
import time
import uuid
from contextlib import suppress
from urllib.parse import urlsplit

import requests as http_requests
from flask import Blueprint, request, jsonify, Response

from nanook.routes.messages import insert_message, insert_swipe
from nanook.routes.settings import get_settings
from nanook.shared import get_db, json_body, not_found, text_field
from nanook.summarizer import close_incomplete_thinking, strip_thinking_content

log = logging.getLogger('nanook')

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

# The Chat Completions fields Claude also takes. Everything else Nanook sends is a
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


def _api_origin(endpoint):
    """Compare HTTP destinations, including the scheme and effective port."""
    try:
        parts = urlsplit(endpoint)
        if (parts.scheme not in ('http', 'https') or not parts.hostname
                or parts.username is not None or '\\' in parts.netloc):
            return None
        port = parts.port
    except ValueError:
        return None
    if port is None:
        port = 443 if parts.scheme == 'https' else 80
    return parts.scheme, parts.hostname, port


def summary_llm_settings():
    """Only inherit the main credential for a request to the main origin."""
    s = get_settings()
    main = s.get('api_endpoint', '').strip()
    endpoint = s.get('summary_api_endpoint', '').strip() or main
    key = s.get('summary_api_key', '')
    if not key:
        origin = _api_origin(endpoint)
        if origin and origin == _api_origin(main):
            key = s.get('api_key', '')
    return endpoint, key, s.get('summary_api_model') or s.get('api_model', '')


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
        endpoint, api_key, _ = summary_llm_settings()
    else:
        endpoint, api_key, _ = _llm_settings()
    if not endpoint:
        return jsonify({'ok': False, 'error': 'No endpoint configured'}), 400
    url, headers = _upstream(endpoint, api_key, 'models')
    # Claude's list pages at 20 by default.
    params = {'limit': 1000} if is_anthropic(endpoint) else None
    try:
        r = http_requests.get(url, headers=headers, params=params, timeout=10,
                              allow_redirects=profile != 'summary')
        if profile == 'summary' and r.is_redirect:
            return jsonify({'ok': False, 'error': 'Use the final summarizer endpoint URL.'}), 502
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


def complete(endpoint, api_key, payload, timeout, follow_redirects=True):
    """Ask the model for one whole answer, not streamed, and return its first
    choice in the Chat Completions shape, or None when it sent none.

    The connection test and the summarizer both make this call. A failure
    raises RuntimeError with the sentence a user sees.
    """
    url, headers = _upstream(endpoint, api_key, 'chat/completions')
    anthropic = is_anthropic(endpoint)
    try:
        r = http_requests.post(url, json=to_anthropic(payload) if anthropic else payload,
                               headers=headers, timeout=timeout, allow_redirects=follow_redirects)
        if not follow_redirects and r.is_redirect:
            raise RuntimeError('Use the final endpoint URL. This one redirects.')
        r.raise_for_status()
    except http_requests.RequestException as e:
        raise RuntimeError(_error_detail(e)) from e
    try:
        body = r.json()
    except ValueError as e:
        raise RuntimeError('The model server returned a response that is not JSON.') from e
    if anthropic:
        body = from_anthropic_message(body)
    choices = body.get('choices') if isinstance(body, dict) else None
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        return choices[0]
    return None


@llm_bp.route('/api/llm/test', methods=['POST'])
def test_llm():
    endpoint, api_key, model = _llm_settings()
    if not endpoint:
        return jsonify({'ok': False, 'error': 'No endpoint configured'}), 400
    if not model:
        return jsonify({'ok': False, 'error': 'No model selected'}), 400
    payload = {
        'model': model,
        'messages': [{'role': 'user', 'content': 'Say "hello" and nothing else.'}],
        # Current Claude models always think, and ten tokens can run out
        # before the hello does.
        'max_tokens': 1024 if is_anthropic(endpoint) else 10,
    }
    try:
        choice = complete(endpoint, api_key, payload, timeout=15)
    except RuntimeError as e:
        log.warning('Connection test failed: %s', e)
        return jsonify({'ok': False, 'error': str(e)}), 502
    # A provider may send no choice, or one with null content (reasoning-only
    # output). The connection still works.
    reply = ((choice or {}).get('message') or {}).get('content') or ''
    return jsonify({'ok': True, 'reply': str(reply).strip()})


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

    def __init__(self, chat_id, message_id, generation_id):
        self.id = generation_id
        self.sent = None
        self.chat_id = chat_id
        # The message this is a new swipe of, or None for a new message.
        self.message_id = message_id
        # Every SSE payload so far, replayed to a page that joins late.
        self.events = []
        self.reasoning = []
        self.content = []
        # The tokens the model wrote, thinking included, if its API said.
        self.output_tokens = None
        self.finish_reason = None
        self.done = False
        # Provider details stay in memory. They can contain private text.
        self.error = None
        self.changed = threading.Condition()
        # The socket of the request to the model, once it is connected.
        self.socket = None

    def hang_up(self):
        """End the request to the model, which its thread may be waiting on."""
        if self.socket:
            with suppress(OSError):  # It ended on its own first.
                self.socket.shutdown(socket.SHUT_RDWR)


class StoppableAdapter(http_requests.adapters.HTTPAdapter):
    """Hands a reply the socket its request goes out on.

    requests gives nothing back until the model server answers, and a local
    model answers only once it has read the whole prompt. Until then the socket
    is the only thing a Stop can close.
    """

    def __init__(self, reply):
        super().__init__()
        self.reply = reply

    def get_connection_with_tls_context(self, *args, **kwargs):
        pool = super().get_connection_with_tls_context(*args, **kwargs)
        reply = self.reply

        class Connection(pool.ConnectionCls):
            def connect(self):
                super().connect()
                reply.socket = self.sock
                if reply.done:
                    raise ConnectionAbortedError('Stopped before the request was sent')

        pool.ConnectionCls = Connection
        return pool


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
        text = text.strip()
        saved = None
        if error:
            status = 'failed'
        elif not whole:
            status = 'stopped'
        else:
            status = 'completed' if text else 'empty'
        try:
            # Claim the still-running operation in this database before inserting.
            # A restore can have replaced the chat with another under the same id.
            with get_db() as conn:
                changed = conn.execute(
                    "UPDATE reply_generations SET status=? WHERE id=? AND status='running'",
                    (status, reply.id))
                if not changed.rowcount:
                    raise sqlite3.IntegrityError('The chat or its generation no longer exists')
                if text:
                    if reply.message_id:
                        saved = insert_swipe(conn, reply.message_id, text, reply.output_tokens)
                    else:
                        saved = insert_message(conn, reply.chat_id, 'character', text,
                                               output_tokens=reply.output_tokens)
                    conn.execute('UPDATE reply_generations SET saved_id=? WHERE id=?',
                                 (saved['id'], reply.id))
        except sqlite3.Error as e:
            log.error('Chat reply could not be saved: %s', e)
            error = f'The reply could not be saved: {e}'
            status, saved = 'failed', None
            try:
                with get_db() as conn:
                    conn.execute("UPDATE reply_generations SET status='failed' "
                                 "WHERE id=? AND status='running'", (reply.id,))
            except sqlite3.Error:
                log.exception('Could not record the failed reply')
        # A provider's [DONE] comes before the commit. Only this event ends a
        # Nanook stream, including an intentional Stop that kept no text.
        result = {'status': status, 'generation_id': reply.id}
        if reply.finish_reason:
            result['finish_reason'] = reply.finish_reason
        if saved:
            result['saved'] = saved
        if error:
            result['error'] = error
        reply.events.append(json.dumps(result))
        reply.error = error
        reply.done = True
        reply.changed.notify_all()
    log.debug('Generation %s ended %s, saved id %s', reply.id, status, saved and saved['id'])
    if error:
        # Keep the provider's explanation for the next page to open this chat.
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
        session = http_requests.Session()
        session.mount('http://', StoppableAdapter(reply))
        session.mount('https://', StoppableAdapter(reply))
        with session, session.post(url, json=body, headers=headers, timeout=(10, None), stream=True) as r:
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
                        finish_reason = reply.finish_reason = choice['finish_reason']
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
        if stopped:
            # Before the error, which is only the request being hung up on.
            log.info('Chat reply stopped after %.1fs%s: %d chunks', took, first, token_count)
        elif error:
            log.error('Chat request failed after %.1fs: %s', took, error)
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


def _outcome(row, reply):
    result = dict(row)
    if result['status'] == 'interrupted':
        result['error'] = 'Nanook restarted before the reply finished.'
    elif reply and reply.id == result['id'] and reply.error:
        result.update(status='failed', error=reply.error)
    elif result['status'] == 'failed':
        result['error'] = 'The previous reply failed.'
    return result


def _follow(reply, resume=False):
    """On rejoin, send everything so far in one draw, then only new events."""
    log.debug('Following generation %s, resume=%s', reply.id, resume)

    def events():
        # The status and headers only leave with the first chunk of the body.
        # Before the model's first word there is nothing to replay, and a page
        # rejoining then would wait that long to hear a reply is there at all:
        # with nothing drawn and Send free, only to be told one is under way.
        sent = 0
        snapshot = None
        if resume:
            # Snapshot and cursor move together. Yield outside the lock so
            # even a stalled phone cannot slow down the writer.
            with reply.changed:
                if not reply.done:
                    sent = len(reply.events)
                    snapshot = {'snapshot': True, 'sent': reply.sent,
                                'reasoning': ''.join(reply.reasoning),
                                'content': ''.join(reply.content)}
        yield ': following\n\n'
        if snapshot:
            yield f'data: {json.dumps(snapshot)}\n\n'
        while True:
            with reply.changed:
                reply.changed.wait_for(
                    lambda: reply.done or len(reply.events) > sent, FOLLOW_IDLE_SECONDS)
                batch, done = reply.events[sent:], reply.done
            sent += len(batch)
            yield ''.join(f'data: {event}\n\n' for event in batch) or ': waiting\n\n'
            if done:
                return

    headers = {'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no',
               'X-Generation-Id': reply.id}
    if reply.sent:
        headers['X-Sent-Id'] = str(reply.sent['id'])
    if reply.message_id:
        headers['X-Swipe-Of'] = str(reply.message_id)
    return Response(events(), content_type='text/event-stream', headers=headers)


def _messages_on_show(conn, chat_id):
    """What a page has to be showing for its prompt to be this chat's: each
    message's id, which of its swipes is on show, and when that was last edited."""
    return [list(row) for row in conn.execute('''
        SELECT m.id, (SELECT COUNT(*) FROM message_swipes WHERE message_id = m.id AND id < s.id), s.edited_at
        FROM messages m JOIN message_swipes s ON s.message_id = m.id AND s.selected = 1
        WHERE m.chat_id = ? ORDER BY m.id''', (chat_id,))]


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

    ``shown_messages`` is the messages the page wrote its prompt from, as
    ``_messages_on_show()`` lists them. If another device has changed the chat
    since, nothing is saved or asked.
    """
    data = json_body()
    if not data:
        return jsonify({'ok': False, 'error': 'Invalid or missing JSON body'}), 400
    # The model and samplers in the body are the page's, and the address and key
    # are the connection's in use. The page names the connection it took its own
    # from, so that a request is never made of two.
    settings = get_settings()
    shown = data.pop('active_connection_id', None)
    if shown is not None and shown != settings['active_connection_id']:
        return jsonify({'ok': False, 'error': 'The API connection was switched on another device, so nothing was '
                                              'sent. This page has the new one now. Try again.'}), 409
    endpoint = settings['api_endpoint']
    if not endpoint:
        return jsonify({'ok': False, 'error': 'No endpoint configured'}), 400
    # Nanook's, not the model's, so they go no further than here.
    shown_messages = data.pop('shown_messages', None)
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
    url, headers = _upstream(endpoint, settings['api_key'], 'chat/completions')

    # Older pages did not supply an id. A new page knows it before the
    # first byte leaves, even if the acknowledgment never reaches the phone.
    generation_id = request.args.get('generation_id')
    if generation_id is None:
        generation_id = uuid.uuid4().hex
    if len(generation_id) != 32 or any(c not in '0123456789abcdef' for c in generation_id):
        return jsonify({'error': 'Invalid generation id'}), 400
    reply = Reply(chat_id, message_id, generation_id)
    with _replies_lock:
        running = _replies.get(chat_id)
        with get_db() as conn:
            # The write lock comes first: insert_message() checks the speaker
            # still exists, and nothing may delete it before the insert.
            conn.execute('BEGIN IMMEDIATE')
            previous = conn.execute('SELECT * FROM reply_generations WHERE id=?', (generation_id,)).fetchone()
            if previous:
                if previous['chat_id'] != chat_id or previous['swipe_of'] != message_id:
                    return jsonify({'error': 'Generation belongs to another request'}), 409
                if running and running.id == generation_id and not running.done:
                    return _follow(running, resume=True)
                return jsonify(_outcome(previous, running))
            if running and not running.done:
                return jsonify({'ok': False, 'error': 'A reply is already being written in this chat'}), 409
            # After the look for this same generation, whose own message the
            # page asking again does not know is saved.
            if shown_messages is not None and shown_messages != _messages_on_show(conn, chat_id):
                return jsonify({'ok': False, 'error': 'This chat was changed on another device, so nothing was '
                                                      'sent. This page has the latest now. Try again.'}), 409
            if sent:
                reply.sent = insert_message(conn, chat_id, 'user', text_field(sent, 'content'), sent.get('persona_id'))
                if reply.sent is None:
                    return not_found('Persona')
                reply.events.append(json.dumps({'sent': reply.sent}))
            conn.execute('INSERT INTO reply_generations (id, chat_id, sent_id, swipe_of) VALUES (?,?,?,?)',
                         (reply.id, chat_id, reply.sent and reply.sent['id'], message_id))
        _replies[chat_id] = reply
    log.debug('Started generation %s for chat %s', reply.id, chat_id)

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
    """Follow one generation, or discover the current reply on opening a chat."""
    chat_id = request.args.get('chat_id', type=int)
    generation_id = request.args.get('generation_id')
    with _replies_lock:
        reply = _replies.get(chat_id)
        if generation_id is not None:
            if (reply and reply.id == generation_id and not reply.done
                    and 'status' not in request.args):
                return _follow(reply, resume=True)
            with get_db() as conn:
                row = conn.execute('SELECT * FROM reply_generations WHERE id=? AND chat_id=?',
                                   (generation_id, chat_id)).fetchone()
            return jsonify(_outcome(row, reply)) if row else not_found('Generation')
        if reply and not reply.done:
            return _follow(reply)
        # Opening a chat reports the latest failure once, including a server
        # restart. An exact lookup above always remains repeatable.
        with get_db() as conn:
            last = conn.execute('SELECT * FROM reply_generations WHERE chat_id=? ORDER BY rowid DESC LIMIT 1',
                                (chat_id,)).fetchone()
            if last and not last['notified'] and last['status'] in ('failed', 'interrupted'):
                error = _outcome(last, reply)['error']
                conn.execute('UPDATE reply_generations SET notified=1 WHERE id=?', (last['id'],))
                if reply and reply.id == last['id']:
                    del _replies[chat_id]
                return jsonify({'error': error, 'cut_short': bool(last['saved_id']),
                                'swipe_of': last['swipe_of']})
        return '', 205 if reply and not reply.error else 204


@llm_bp.route('/api/llm/chat', methods=['DELETE'])
def stop_chat():
    """Stop the reply being written for a chat, keeping what has arrived of it.

    The pages following it hear the ending on their streams. The request to
    the model is closed at once, so a local model doesn't work on unheard.
    """
    reply = _replies.get(request.args.get('chat_id', type=int))
    if reply and request.args.get('generation_id', reply.id) == reply.id:
        _finish(reply)
        reply.hang_up()
    return jsonify({'ok': True})
