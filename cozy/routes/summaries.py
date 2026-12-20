"""Auto Summaries — background summarization of aged-out chat history.

The run endpoint claims the job in the DB and spawns a **daemon thread**, returning
202 immediately; the worker folds the aged-out messages into the chat's running summary
in batches, persisting after each batch so it survives the browser closing (and leaves
consistent partial progress across a server restart). Status lives on the chat row, so
any worker process can report it — see ``GET …/summary/status``.
"""

import json
import logging
import math
import threading
import time
import uuid

import requests as http_requests
from flask import Blueprint, request, jsonify

from cozy.card_store import character_name
from cozy.routes.chats import chat_to_dict
from cozy.routes.llm import (
    _error_detail, _summary_llm_settings, _upstream, from_anthropic_message, is_anthropic,
    to_anthropic,
)
from cozy.routes.settings import get_settings
from cozy.shared import get_db, not_found
from cozy.summarizer import (
    BATCH_TARGET_TOKENS,
    append_entry_problems,
    append_summary,
    build_append_messages,
    collapse_story_lines,
    dump_summary_json,
    enforce_cap,
    entry_token_limit,
    estimate_tokens,
    fit_append_entries,
    limit_batch_exchanges,
    parse_summary_json,
    parse_summarizer_output,
    resolve_names,
    retry_note,
    strip_thinking_content,
    summary_lines,
    summary_to_text,
    token_batches,
)

log = logging.getLogger('cozy')

summaries_bp = Blueprint('summaries', __name__)

# One production process serves requests with gthread workers. A generation token keeps
# an old HTTP call from mistaking a newly-started run's ``running`` row for its own job.
_job_tokens = {}
_job_tokens_lock = threading.Lock()

# Each batch gets one retry. The pause gives a restarting or overloaded endpoint a
# moment before the same request goes out again.
BATCH_ATTEMPTS = 2
RETRY_DELAY_SECONDS = 5
# The allowance for a retry after a cut-off reply, unless four times the first one is
# more. A model that thinks spends the allowance on its thinking before it writes, and
# resending the first allowance only had it run out at the same place again.
CUTOFF_RETRY_TOKENS = 16384


class SummaryCutOff(RuntimeError):
    """The summarizer ran out of completion tokens before it finished its reply."""


# ── Summarizer LLM call ─────────────────────────────────────────────────────

def call_summarizer(messages, cap_tokens=0, after_cutoff=False):
    """One non-streaming summarizer completion. Mirrors ``test_llm`` in routes/llm.py.

    ``after_cutoff`` asks for the larger retry allowance (``CUTOFF_RETRY_TOKENS``).
    """
    endpoint, api_key, model = _summary_llm_settings()
    if not endpoint:
        raise RuntimeError('No summarizer endpoint configured (Settings → Summaries)')
    if not model:
        raise RuntimeError('No summarizer model configured (Settings → Summaries)')
    url, headers = _upstream(endpoint, api_key, 'chat/completions')
    payload = {'model': model, 'messages': messages, 'stream': False}
    budget = _completion_budget(get_settings(), cap_tokens)
    if after_cutoff:
        budget = max(budget * 4, CUTOFF_RETRY_TOKENS)
    if budget:
        payload['max_tokens'] = budget
    anthropic = is_anthropic(endpoint)
    if anthropic:
        payload = to_anthropic(payload)
    try:
        # A redirect can forward the transcript and custom API key headers.
        r = http_requests.post(url, json=payload, headers=headers, timeout=180,
                               allow_redirects=False)
        if r.is_redirect:
            raise RuntimeError('Use the final summarizer endpoint URL.')
        r.raise_for_status()
    except http_requests.RequestException as e:
        raise RuntimeError(_error_detail(e)) from e
    try:
        body = r.json()
    except ValueError as e:
        raise RuntimeError('Summarizer endpoint returned invalid JSON') from e
    if anthropic:
        body = from_anthropic_message(body)
    if not isinstance(body, dict):
        raise RuntimeError('Summarizer endpoint returned a malformed response')
    choices = body.get('choices')
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise RuntimeError('Summarizer endpoint returned no completion choice')
    if choices[0].get('finish_reason') == 'length':
        # A truncated reply can still parse (the cut lands mid-bullet or right
        # after a heading) and would retire history against chopped memory.
        limit = f' of {budget:,} tokens' if budget else ''
        raise SummaryCutOff(
            f'Summarizer response was cut off by its completion token limit{limit}; use '
            'a summarizer model that does not reason at length (Settings → Summaries) or '
            'raise Max response tokens (Settings → API → Context & generation)'
        )
    message = choices[0].get('message')
    if not isinstance(message, dict):
        raise RuntimeError('Summarizer endpoint returned a malformed completion message')
    content = message.get('content')
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError('Summarizer endpoint returned empty completion content')
    return content.strip()


# ── Config helpers ──────────────────────────────────────────────────────────

def _context_tokens(settings):
    """``context_max_tokens`` as an int, 32768 when missing or unreadable."""
    raw_ctx = settings.get('context_max_tokens')
    if raw_ctx is None or raw_ctx == '':
        raw_ctx = 32768
    try:
        return int(raw_ctx)
    except (TypeError, ValueError, OverflowError):
        return 32768


def _cap_tokens(settings):
    """Summary size cap in tokens = summary_cap_pct% of context_max_tokens."""
    raw_pct = settings.get('summary_cap_pct')
    if raw_pct is None or raw_pct == '':
        raw_pct = 10
    try:
        pct = float(raw_pct)
    except (TypeError, ValueError, OverflowError):
        pct = 10.0
    if not math.isfinite(pct):
        pct = 10.0
    # Match the number input's documented 1%–90% range even when settings are
    # written directly rather than through the browser UI.
    pct = min(90.0, max(1.0, pct))

    ctx = _context_tokens(settings)
    if ctx <= 0:
        return 0

    # Avoid converting an arbitrarily large Python integer to float during the
    # percentage calculation. Integer ratios keep this operation overflow-safe.
    pct_numerator, pct_denominator = pct.as_integer_ratio()
    return max(1, ctx * pct_numerator // (100 * pct_denominator))


def _response_token_reserve(settings):
    """The main connection's response allowance, mirroring ``getResponseTokenReserve``
    in static/js/context-budget.js: a ``max_tokens`` in ``extra_request_params`` wins
    over the Max response tokens field, because the frontend merges those params *over*
    the samplers. Returns 0 when the configured value is unusable or absent.
    """
    raw = settings.get('extra_request_params')
    if raw:
        try:
            extra = json.loads(raw)
        except (ValueError, TypeError):
            extra = None
        if isinstance(extra, dict) and 'max_tokens' in extra:
            try:
                override = int(extra['max_tokens'])
            except (TypeError, ValueError, OverflowError):
                return 0
            return override if override > 0 else 0
    try:
        # 512 is SAMPLER_DEFAULTS.sampler_max_tokens — samplers are only written to
        # settings once saved, so an untouched install has no row here.
        return max(0, int(settings.get('sampler_max_tokens') or 512))
    except (TypeError, ValueError, OverflowError):
        return 512


def _completion_budget(settings, cap_tokens):
    """The ``max_tokens`` for one summarizer call, or 0 to send none.

    A summary run and a chat completion never overlap — sending waits for the summary
    to finish — so the response allowance already reserved for the main connection is
    free for the summarizer to spend, and a reasoning model needs it: thinking tokens
    are billed against this same budget, and a cut-off reply fails the whole batch.

    The cap-derived floor keeps a large configured summary workable when the main
    connection's allowance is small. Neither number bounds the *stored* summary —
    ``fit_append_entries`` cuts oversized entries down and ``enforce_cap`` trims what
    is kept — so this is a safety valve, and a generous one costs nothing.
    """
    floor = int(cap_tokens * 1.25) if cap_tokens and cap_tokens > 0 else 0
    return max(_response_token_reserve(settings), floor)


def _batch_target_tokens(settings):
    """Fallback for older clients without the browser's exact batch boundaries.

    Only the browser knows the final prompt and lore. Account for the reply
    and reserve the configured story allowance when that measurement is absent.
    """
    ctx = _context_tokens(settings)
    if ctx <= 0:
        return BATCH_TARGET_TOKENS
    usable = ctx - _response_token_reserve(settings) - _cap_tokens(settings)
    return max(1, min(BATCH_TARGET_TOKENS, usable // 5))


# ── Job status helpers ──────────────────────────────────────────────────────

class _SummaryPaused(Exception):
    """Internal control flow when enablement changes during a running job."""


def _require_job_generation(chat_id, job_token):
    if job_token is not None and _job_tokens.get(chat_id) != job_token:
        raise _SummaryPaused


def _release_job_generation(chat_id, job_token):
    """Drop only this worker's generation, never a replacement run's token."""
    if job_token is None:
        return
    with _job_tokens_lock:
        if _job_tokens.get(chat_id) == job_token:
            _job_tokens.pop(chat_id, None)


def _check_job_active(row, require_running):
    if not require_running:
        return
    if row['summary_status'] != 'running' or not row['summary_enabled']:
        raise _SummaryPaused


def _assert_summary_active(chat_id, require_running=False, job_token=None):
    """Re-check the per-chat gate around every potentially slow model call."""
    if not require_running:
        return
    with _job_tokens_lock:
        _require_job_generation(chat_id, job_token)
        with get_db() as conn:
            row = conn.execute(
                'SELECT c.summary_status, c.summary_enabled '
                'FROM chats c WHERE c.id=?',
                (chat_id,),
            ).fetchone()
        if not row:
            raise RuntimeError('Chat was deleted while its summary was running')
        _check_job_active(row, require_running)


def _set_status(chat_id, status=None, detail=None, require_running=False,
                job_token=None):
    sets, params = [], []
    if status is not None:
        sets.append('summary_status=?')
        params.append(status)
    if detail is not None:
        sets.append('summary_status_detail=?')
        params.append(detail)
    if not sets:
        return
    params.append(chat_id)
    where = 'id=?'
    if require_running:
        where += " AND summary_status='running'"
    with _job_tokens_lock:
        if job_token is not None and _job_tokens.get(chat_id) != job_token:
            return False
        with get_db() as conn:
            changed = conn.execute(
                f"UPDATE chats SET {', '.join(sets)} WHERE {where}", params
            ).rowcount
        if (job_token is not None and status in ('idle', 'error')
                and _job_tokens.get(chat_id) == job_token):
            _job_tokens.pop(chat_id, None)
        return bool(changed)


def _persist_summary(chat_id, candidate, watermark, cap_tokens,
                     require_running=False, job_token=None, source=None):
    """Publish one worker checkpoint, but only while the job is still the live one."""
    with _job_tokens_lock:
        _require_job_generation(chat_id, job_token)
        with get_db() as conn:
            # Serialize the enablement re-check with the write it guards, so a disable
            # committing between them cannot slip a stale checkpoint through.
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute(
                'SELECT c.summary_status, c.summary_enabled FROM chats c WHERE c.id=?',
                (chat_id,),
            ).fetchone()
            if not row:
                raise RuntimeError('Chat was deleted while its summary was running')
            _check_job_active(row, require_running)
            if source:
                # The job read the transcript before the network call. The
                # selected swipe may have changed or a message may be gone.
                current = conn.execute(
                    'SELECT id, content FROM message_texts WHERE chat_id=? AND id BETWEEN ? AND ? '
                    'ORDER BY id', (chat_id, source[0]['id'], watermark),
                )
                if [tuple(m) for m in current] != [(m['id'], m['content']) for m in source]:
                    raise ValueError('Messages changed during the update. Cozy will try again.')
            candidate, warning = enforce_cap(candidate, cap_tokens)
            conn.execute(
                'UPDATE chats SET summary_json=?, summary_up_to_msg_id=? WHERE id=?',
                (dump_summary_json(candidate), watermark, chat_id)
            )
        return candidate, warning


def _summary_state(row):
    """The summary-related slice of a chat row, for run/status responses."""
    d = chat_to_dict(row)
    return {
        'id': d['id'],
        'summary_enabled': d.get('summary_enabled'),
        'summary': d.get('summary'),
        'summary_up_to_msg_id': d.get('summary_up_to_msg_id'),
        'summary_status': d.get('summary_status'),
        'summary_status_detail': d.get('summary_status_detail'),
    }


# ── The worker ──────────────────────────────────────────────────────────────

def _speaker_names(conn, chat):
    """The character's and the user's names, as the chat view shows them.

    The user is the chat's own persona, falling back to the default persona — the
    browser's own last choice, which the page falls back to first, never reaches here.
    """
    char = character_name(conn, chat['character_id'])
    persona = None
    if chat['persona_id'] is not None:
        persona = conn.execute(
            'SELECT name FROM persona_profiles WHERE id=?', (chat['persona_id'],)
        ).fetchone()
    if persona is None:
        persona = conn.execute(
            'SELECT name FROM persona_profiles WHERE is_default=1 ORDER BY id LIMIT 1'
        ).fetchone()
    return char, (persona['name'] if persona and persona['name'] else 'User')


def _summarize_batch(chat_id, summary_obj, chunk, cap_tokens, batch_label,
                     require_running=False, job_token=None):
    """Ask the summarizer for one batch's delta. Returns ``(delta, warning)``.

    A batch gets ``BATCH_ATTEMPTS`` tries. A failed request is sent again after a pause,
    and a cut-off one at once with a larger allowance (``CUTOFF_RETRY_TOKENS``); a
    reply that broke the format or the length limits is sent again with a note saying
    what was wrong, since resending the same request invites the same reply. A second
    reply that still overshoots is trimmed to fit and accepted with a warning: failing it
    stalled the chat, because every later run resends the same messages and sending
    waits on the summary. Only a second request or format failure raises.
    """
    entry_tokens = entry_token_limit(cap_tokens)
    system, user = build_append_messages(summary_to_text(summary_obj), chunk, entry_tokens)
    messages = [system, user]
    previous_story = [line['text'] for line in summary_lines(summary_obj)]
    cut_off = False
    for attempt in range(1, BATCH_ATTEMPTS + 1):
        final = attempt == BATCH_ATTEMPTS
        if attempt > 1:
            _set_status(
                chat_id, detail=f'Summarizing… ({batch_label}, retrying)',
                require_running=require_running, job_token=job_token,
            )
        _assert_summary_active(
            chat_id, require_running=require_running, job_token=job_token
        )
        try:
            reply = call_summarizer(messages, entry_tokens, after_cutoff=cut_off)
        except RuntimeError as e:
            if final:
                raise
            log.warning('Summarizer request for chat %s failed, retrying: %s', chat_id, e)
            cut_off = isinstance(e, SummaryCutOff)
            if not cut_off:
                time.sleep(RETRY_DELAY_SECONDS)
            continue
        # A disable may have committed while the HTTP request was in flight. Do not
        # parse or publish that now-stale result.
        _assert_summary_active(
            chat_id, require_running=require_running, job_token=job_token
        )
        try:
            delta = collapse_story_lines(parse_summarizer_output(reply), previous_story)
        except ValueError as e:
            if final:
                raise
            problems = [str(e)]
        else:
            problems = append_entry_problems(delta, entry_tokens)
            if not problems:
                return delta, ''
            if final:
                if not summary_lines(delta):
                    # Leave the checkpoint in place so a later run retries this range.
                    raise ValueError(
                        f'The summarizer wrote no story entry for {batch_label} after a retry. '
                        'These messages still need a summary.'
                    )
                warning = (
                    f'The summarizer still broke its limits on {batch_label} after a '
                    f'retry ({"; ".join(problems)}), so Cozy kept what fit.'
                )
                return fit_append_entries(delta, entry_tokens), warning[:300]
        log.warning('Summarizer reply for chat %s rejected, retrying: %s',
                    chat_id, '; '.join(problems))
        messages = [system, {**user, 'content': user['content'] + retry_note(problems)}]


def _run_summary_job(chat_id, up_to_msg_id, require_running=False, job_token=None, batch_end_ids=None):
    """Fold messages ``(watermark, up_to_msg_id]`` into the chat's running summary,
    one entry per batch. Persists after each batch. Never raises out — terminal state is
    written to ``summary_status`` (``idle`` on success, ``error`` on failure)."""
    warning = ''
    started = time.monotonic()
    try:
        _assert_summary_active(
            chat_id, require_running=require_running, job_token=job_token
        )
        settings = get_settings()
        cap_tokens = _cap_tokens(settings)

        with get_db() as conn:
            row = conn.execute(
                'SELECT summary_json, summary_up_to_msg_id, summary_status, '
                'character_id, persona_id FROM chats WHERE id=?', (chat_id,)
            ).fetchone()
            if not row:
                if require_running:
                    raise RuntimeError('Chat was deleted while its summary was running')
                return
            if require_running and row['summary_status'] != 'running':
                raise _SummaryPaused
            summary_obj = parse_summary_json(row['summary_json'])
            watermark = row['summary_up_to_msg_id'] or 0
            char_name, user_name = _speaker_names(conn, row)
            msgs = (
                conn.execute(
                    'SELECT m.id, m.role, m.content, '
                    'COALESCE(p.name, m.persona_name) AS persona_name FROM message_texts m '
                    'LEFT JOIN persona_profiles p ON p.id = m.persona_id '
                    'WHERE m.chat_id=? AND m.id>? AND m.id<=? ORDER BY m.id ASC',
                    (chat_id, watermark, up_to_msg_id)
                ).fetchall()
                if up_to_msg_id is not None else None
            )

        if msgs is None:
            _set_status(
                chat_id, status='idle', detail='', require_running=require_running,
                job_token=job_token,
            )
            return

        batch = []
        sizes = []
        for msg in msgs:
            # Reasoning blocks never reach the summarizer — they are stripped
            # from the prompt too, so summarizing them would describe text the
            # model never sees. Names are resolved and each line is labelled
            # with its speaker, as the chat view shows it.
            visible = strip_thinking_content(msg['content'])
            if batch_end_ids is None:
                sizes.append(estimate_tokens(visible))
            content = resolve_names(visible, char_name, user_name)
            speaker = ((msg['persona_name'] or user_name) if msg['role'] == 'user'
                       else char_name)
            batch.append({'role': msg['role'], 'content': content, 'name': speaker})
        ids = [m['id'] for m in msgs]
        if not batch:
            _set_status(
                chat_id, status='idle', detail='', require_running=require_running,
                job_token=job_token,
            )
            return

        if batch_end_ids is None:
            bounds = token_batches(sizes, _batch_target_tokens(settings))
        else:
            # Always consume a contiguous prefix of the server's own messages.
            # A job joined or finished since the page measured may already
            # have covered some of the requested batches.
            ends = {end for end in batch_end_ids if end > watermark}
            stops = [i + 1 for i, mid in enumerate(ids) if mid in ends]
            if len(stops) != len(ends) or not stops or stops[-1] != len(ids):
                raise ValueError('Chat history changed. Cozy will try again.')
            bounds = list(zip([0] + stops[:-1], stops))

        # Older pages may omit boundaries or supply token-only batches.
        bounds = list(limit_batch_exchanges(batch, bounds))
        total = len(bounds)
        for bi, (start, stop) in enumerate(bounds):
            chunk = batch[start:stop]
            chunk_ids = ids[start:stop]
            batch_label = f'batch {bi + 1}/{total}'
            _set_status(
                chat_id,
                detail=f'Summarizing… ({batch_label})',
                require_running=require_running,
                job_token=job_token,
            )

            # A stored turn may consist entirely of hidden reasoning. Retire those
            # message ids without asking the model to invent visible memory for them.
            visible_chunk = [
                message for message in chunk
                if str(message.get('content') or '').strip()
            ]
            if not visible_chunk:
                summary_obj, write_warning = _persist_summary(
                    chat_id,
                    summary_obj,
                    chunk_ids[-1],
                    cap_tokens,
                    source=msgs[start:stop],
                    require_running=require_running,
                    job_token=job_token,
                )
                if write_warning:
                    warning = write_warning
                continue

            delta, batch_warning = _summarize_batch(
                chat_id,
                summary_obj,
                visible_chunk,
                cap_tokens,
                batch_label,
                require_running=require_running,
                job_token=job_token,
            )
            candidate = append_summary(
                summary_obj, delta, msg_range=(chunk_ids[0], chunk_ids[-1])
            )
            # _persist_summary enforces the cap on the way to disk and hands back what
            # it stored, so the running object is trimmed exactly once per batch.
            summary_obj, write_warning = _persist_summary(
                chat_id,
                candidate,
                chunk_ids[-1],
                cap_tokens,
                source=msgs[start:stop],
                require_running=require_running,
                job_token=job_token,
            )
            # A reply the model could not fit is the cause of any cap trim that follows,
            # so it is the one worth reporting.
            if batch_warning or write_warning:
                warning = batch_warning or write_warning

        log.info('Summarized %d messages of chat %s in %d batches, %.1fs',
                 len(ids), chat_id, total, time.monotonic() - started)
        if warning:
            log.warning('Summary of chat %s: %s', chat_id, warning)
        _set_status(
            chat_id,
            status='idle',
            detail=warning or '',
            require_running=require_running,
            job_token=job_token,
        )
    except _SummaryPaused:
        # Pausing is an expected control path, not a failed summary. Keep the last
        # committed checkpoint and clear progress so the UI can resume cleanly when
        # re-enabled.
        _set_status(
            chat_id,
            status='idle',
            detail='',
            require_running=require_running,
            job_token=job_token,
        )
    except Exception as e:  # noqa: BLE001 — terminal state must always be recorded
        if isinstance(e, (RuntimeError, ValueError)):
            # The provider failed or answered out of format, or the chat was deleted
            # mid-run: expected outcomes, where a traceback only points back in here.
            log.warning('Summary job failed for chat %s: %s', chat_id, e)
            log.debug('Summary job traceback', exc_info=True)
        else:
            log.exception('Summary job failed for chat %s', chat_id)
        _set_status(
            chat_id,
            status='error',
            detail=str(e)[:300],
            require_running=require_running,
            job_token=job_token,
        )
    finally:
        # A pause may already have moved the row to idle, and deletion leaves no row to
        # update at all. Token ownership, rather than UPDATE rowcount, defines cleanup.
        _release_job_generation(chat_id, job_token)


def _spawn_job(chat_id, up_to_msg_id, job_token, batch_end_ids=None):
    """Start the worker in a daemon thread (indirection so tests can stub it out)."""
    threading.Thread(
        target=_run_summary_job,
        args=(chat_id, up_to_msg_id, True, job_token, batch_end_ids),
        daemon=True,
    ).start()


# ── Routes ──────────────────────────────────────────────────────────────────

@summaries_bp.route('/api/chats/<int:chat_id>/summary/run', methods=['POST'])
def run_summary(chat_id):
    """Kick off a background summary run and return 202 immediately.

    Fold through up_to_msg_id. The browser supplies batch_end_ids in
    ascending order, including that final id. A concurrent run returns 409."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'A JSON object body is required'}), 400
    up_to_msg_id = data.get('up_to_msg_id')
    if (isinstance(up_to_msg_id, bool)
            or not isinstance(up_to_msg_id, int)
            or up_to_msg_id <= 0):
        return jsonify({'error': 'up_to_msg_id must be a positive integer'}), 400

    batch_end_ids = data.get('batch_end_ids')
    if batch_end_ids is not None and (
        not isinstance(batch_end_ids, list) or not batch_end_ids
        or any(type(end) is not int or end <= 0 for end in batch_end_ids)
        or any(a >= b for a, b in zip(batch_end_ids, batch_end_ids[1:]))
        or batch_end_ids[-1] != up_to_msg_id
    ):
        return jsonify({'error': 'Invalid summary batch boundaries'}), 400

    job_token = uuid.uuid4().hex
    with _job_tokens_lock:
        with get_db() as conn:
            # Serialize validation + claim with reset and generation registration so
            # an older worker can never borrow this new run's ``running`` state.
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute('SELECT * FROM chats WHERE id=?', (chat_id,)).fetchone()
            if not row:
                return not_found('Chat')
            boundary = conn.execute(
                'SELECT 1 FROM messages WHERE id=? AND chat_id=?',
                (up_to_msg_id, chat_id),
            ).fetchone()
            if not boundary:
                return jsonify(
                    {'error': 'up_to_msg_id must identify a message in this chat'}
                ), 400
            if batch_end_ids and not conn.execute(
                'SELECT 1 FROM messages WHERE chat_id=? AND id>? LIMIT 1',
                (chat_id, up_to_msg_id),
            ).fetchone():
                return jsonify({'error': 'Keep the newest message in the chat context.'}), 400
            if not row['summary_enabled']:
                return jsonify({'error': 'Auto Summaries are disabled for this chat'}), 409
            # Atomic claim: only start when not already running.
            claimed = conn.execute(
                "UPDATE chats SET summary_status='running', summary_status_detail='Starting…' "
                "WHERE id=? AND summary_status!='running'",
                (chat_id,)
            ).rowcount
            if claimed:
                _job_tokens[chat_id] = job_token
                row = conn.execute('SELECT * FROM chats WHERE id=?', (chat_id,)).fetchone()

    if not claimed:
        return jsonify({'already_running': True, **_summary_state(row)}), 409

    try:
        _spawn_job(chat_id, up_to_msg_id, job_token, batch_end_ids)
    except Exception as e:  # thread creation failure must not leave a permanent claim
        log.exception('Could not start summary job for chat %s', chat_id)
        _set_status(
            chat_id, status='error', detail=str(e)[:300], require_running=True,
            job_token=job_token,
        )
        return jsonify({'error': 'Could not start summary job'}), 500

    return jsonify(_summary_state(row)), 202


@summaries_bp.route('/api/chats/<int:chat_id>/summary/cancel', methods=['POST'])
def cancel_summary(chat_id):
    """Stop an in-progress run, keeping every batch it already folded in.

    The worker checkpoints after each batch, so cancelling a 20-batch backfill part way
    keeps the entries already written and leaves the watermark on the last completed
    batch — a later run resumes from there rather than redoing them. Only the batch in
    flight is discarded.

    Cancelling is a normal outcome, not a failure: the status returns to ``idle`` rather
    than ``error``. Idempotent — cancelling an idle chat is a no-op that reports state.
    """
    with _job_tokens_lock:
        with get_db() as conn:
            # Serialize with the run claim and with worker checkpoints so a cancel
            # cannot land between a worker's gate check and its write.
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute('SELECT * FROM chats WHERE id=?', (chat_id,)).fetchone()
            if not row:
                return not_found('Chat')
            if row['summary_status'] == 'running':
                conn.execute(
                    "UPDATE chats SET summary_status='idle', summary_status_detail='' "
                    "WHERE id=? AND summary_status='running'",
                    (chat_id,),
                )
            fresh = conn.execute('SELECT * FROM chats WHERE id=?', (chat_id,)).fetchone()
        # Drop the live generation token so any worker mid-batch stops before
        # its next model call or checkpoint write.
        _job_tokens.pop(chat_id, None)
    return jsonify(_summary_state(fresh))


@summaries_bp.route('/api/chats/<int:chat_id>/summary/reset', methods=['POST'])
def reset_summary(chat_id):
    """Clear the summary and watermark — a clean slate, no LLM call.

    Useful after changing the context size: growing it can leave a now-unneeded
    summary lingering, and shrinking it may need a fresh start over a different set
    of aged-out messages (follow with a run to regenerate)."""
    with get_db() as conn:
        # Serialize with the run claim so a reset can never invalidate a worker after
        # observing an outdated idle status.
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT * FROM chats WHERE id=?', (chat_id,)).fetchone()
        if not row:
            return not_found('Chat')
        if row['summary_status'] == 'running':
            return jsonify({
                'error': 'Cannot reset a summary while it is running',
                **_summary_state(row),
            }), 409
        conn.execute(
            "UPDATE chats SET summary_json='', summary_up_to_msg_id=NULL, "
            "summary_status='idle', summary_status_detail='' WHERE id=?",
            (chat_id,)
        )
        fresh = conn.execute('SELECT * FROM chats WHERE id=?', (chat_id,)).fetchone()
    return jsonify(_summary_state(fresh))


@summaries_bp.route('/api/chats/<int:chat_id>/summary/status', methods=['GET'])
def summary_status(chat_id):
    """Current summary state for polling: status, progress detail, and the summary."""
    with get_db() as conn:
        row = conn.execute('SELECT * FROM chats WHERE id=?', (chat_id,)).fetchone()
    if not row:
        return not_found('Chat')
    return jsonify(_summary_state(row))
