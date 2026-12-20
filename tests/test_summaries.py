"""Tests for the Auto Summaries feature — pure summary logic, the background
summarizer worker/endpoints, per-chat persistence, settings masking, and the
startup recovery migration."""

import json
from contextlib import contextmanager

import pytest

from helpers import run_node_module
from cozy import shared
from cozy import schema
import cozy.routes.chats as chat_routes
import cozy.routes.llm as llm_routes
from cozy.routes.settings import get_settings
import cozy.routes.summaries as summaries
from cozy.summarizer import (
    append_entry_problems,
    append_summary,
    build_append_messages,
    collapse_story_lines,
    dump_summary_json,
    enforce_cap,
    entry_token_limit,
    estimate_tokens,
    fit_append_entries,
    fork_summary,
    parse_summary,
    parse_summary_json,
    parse_summarizer_output,
    resolve_names,
    strip_thinking_content,
    summary_to_text,
    token_batches,
)


@pytest.fixture(autouse=True)
def no_retry_delay(monkeypatch):
    """A batch retries after a pause; the tests have no endpoint to wait for."""
    monkeypatch.setattr(summaries, 'RETRY_DELAY_SECONDS', 0)


# ── Pure summarizer logic ───────────────────────────────────────────────────

def test_parse_summary_roundtrip():
    text = (
        "STORY SO FAR\n"
        "- Nell pulled Luna from the sea during a storm.\n"
        "- They sailed the Widow's Teeth.\n"
    )
    obj = parse_summary(text)
    assert [l['text'] for l in obj['lines']] == [
        'Nell pulled Luna from the sea during a storm.',
        "They sailed the Widow's Teeth.",
    ]
    assert summary_to_text(obj) == text.strip()


def test_parse_summary_strips_various_bullets_and_decorated_headings():
    obj = parse_summary("**STORY SO FAR**\n* first\n• second\n- third")
    assert [l['text'] for l in obj['lines']] == ['first', 'second', 'third']


def test_parse_summary_keeps_story_beats_on_separate_lines():
    """The story is a timeline; joining unbulleted lines would merge distinct events."""
    obj = parse_summary('STORY SO FAR\n- first beat\nsecond beat')
    assert [l['text'] for l in obj['lines']] == ['first beat', 'second beat']


def test_enforce_cap_drops_the_oldest_entry():
    obj = {'lines': [
        {'text': 'x' * 400},
        {'text': 'a later beat ' * 5},
    ]}
    # The oldest entry (~100 tokens) must go for the summary to fit 60; the later beat
    # (~20) survives.
    capped, warning = enforce_cap(obj, 60)
    assert [l['text'] for l in capped['lines']] == ['a later beat ' * 5]
    # Rolling off the oldest entry is the window working, not something to warn about.
    assert not warning


def test_enforce_cap_shortens_the_last_entry_instead_of_erasing_it():
    obj = {'lines': [{
        'text': 'important recent context ' * 30,
        'start_msg_id': 1,
        'end_msg_id': 10,
    }]}
    capped, warning = enforce_cap(obj, 60)

    assert len(capped['lines']) == 1
    line = capped['lines'][0]
    assert line['text'] != obj['lines'][0]['text']
    assert line['start_msg_id'] == 1 and line['end_msg_id'] == 10
    assert estimate_tokens(summary_to_text(capped)) <= 60
    assert warning and 'shortened' in warning


def test_enforce_cap_noop_when_under():
    obj = {'lines': [{'text': 'short'}]}
    capped, warning = enforce_cap(obj, 1000)
    assert capped['lines'] == obj['lines'] and not warning


def test_enforce_cap_keeps_the_range_on_a_surviving_entry():
    obj = {'lines': [
        {'text': 'x' * 400, 'start_msg_id': 1, 'end_msg_id': 2},
        {'text': 'a later beat', 'start_msg_id': 3, 'end_msg_id': 4},
    ]}
    capped, _ = enforce_cap(obj, 100)
    assert [l['text'] for l in capped['lines']] == ['a later beat']
    assert capped['lines'][0]['start_msg_id'] == 3
    assert capped['lines'][0]['end_msg_id'] == 4


def test_enforce_cap_never_erases_a_nonempty_summary():
    capped, warning = enforce_cap({
        'lines': [{'text': 'important context ' * 20}],
    }, 1)
    assert capped['lines'][0]['text']
    assert warning


def test_estimate_tokens_matches_heuristic():
    # max(words*1.3, utf8_bytes/4): "a b c d" -> words 4*1.3=5.2 -> ceil 6
    assert estimate_tokens('a b c d') == 6
    assert estimate_tokens('') == 0
    # One word of 3-byte characters: 9 of them are 27 bytes -> 7, where 9 chars/4 said 3.
    assert estimate_tokens('こんにちは世界です') == 7
    # An emoji is 4 bytes, one token's worth.
    assert estimate_tokens('🙂🙂🙂🙂🙂🙂🙂🙂') == 8


TOKEN_SAMPLES = [
    'a b c d',
    'Hello there, how are you today?',
    'def f(x):\n    return {"a": [x, x * 2]}',
    'こんにちは世界です。今日はいい天気ですね。',
    'Привет, как дела? Всё хорошо.',
    '„Komm her“, sagte sie. «Très bien», répondit-il.',
    '🙂🙂 family: 👨\u200d👩\u200d👧 done',
    'lone \ud800 surrogate',
]


def test_estimate_tokens_counts_as_the_page_does():
    """The summarizer sizes its batches against the page's meter, so the two
    estimates must agree on every script, not only on English."""
    page = json.loads(run_node_module(f"""
        import {{ estimateTextTokens }} from './static/js/tokenizer.js';
        const samples = {json.dumps(TOKEN_SAMPLES)};
        console.log(JSON.stringify(samples.map(estimateTextTokens)));
    """))
    assert page == [estimate_tokens(sample) for sample in TOKEN_SAMPLES]


def test_summary_to_text_renders_the_heading_and_entries():
    obj = {'lines': [{'text': 'a beat'}, {'text': 'a later beat'}]}
    assert summary_to_text(obj) == 'STORY SO FAR\n- a beat\n- a later beat'
    assert summary_to_text({'lines': []}) == ''


def test_parse_summary_json_tolerates_junk():
    assert parse_summary_json('not json') == {'lines': []}
    assert parse_summary_json('')['lines'] == []
    good = dump_summary_json({'lines': [{'text': 'a'}]})
    assert parse_summary_json(good)['lines'][0]['text'] == 'a'


def test_parse_summary_json_round_trips_message_ranges():
    stored = dump_summary_json({'lines': [
        {'text': 'a beat', 'start_msg_id': 4, 'end_msg_id': 9},
    ]})
    line = parse_summary_json(stored)['lines'][0]
    assert line == {'text': 'a beat', 'start_msg_id': 4, 'end_msg_id': 9}


@pytest.mark.parametrize('line', [
    {'text': 'a beat'},                                   # a fork dropped the range
    {'text': 'a beat', 'start_msg_id': 4},                # half a range
    {'text': 'a beat', 'start_msg_id': 4, 'end_msg_id': 'x'},
    {'text': 'a beat', 'start_msg_id': None, 'end_msg_id': None},
])
def test_parse_summary_json_drops_unusable_ranges(line):
    """Both ends or neither — half a range names nothing the UI can show."""
    out = parse_summary_json(dump_summary_json({'lines': [line]}))['lines'][0]
    assert out['text'] == 'a beat'
    assert 'start_msg_id' not in out and 'end_msg_id' not in out


def test_collapse_story_lines_joins_a_split_reply():
    """The prompt asks for one entry; a model that splits it must not fail the run."""
    obj = parse_summary('STORY SO FAR\n- first half\n- second half')
    assert collapse_story_lines(obj) == {'lines': [{'text': 'first half second half'}]}


def test_collapse_story_lines_leaves_one_entry_and_an_empty_reply_alone():
    single = collapse_story_lines(parse_summary('STORY SO FAR\n- only beat'))
    assert [l['text'] for l in single['lines']] == ['only beat']
    assert collapse_story_lines(parse_summary('STORY SO FAR')) == {'lines': []}


def test_collapse_story_lines_drops_a_copied_back_current_story():
    """A model that echoes CURRENT STORY before its new line must not stamp every older
    entry onto this batch's range."""
    echoed = parse_summary('STORY SO FAR\n- old one\n- old two\n- the new beat')
    out = collapse_story_lines(echoed, ['old one', 'old two'])
    assert [l['text'] for l in out['lines']] == ['the new beat']
    # One line that happens to read like an older entry is still this batch's own.
    quiet = collapse_story_lines(parse_summary('STORY SO FAR\n- old one'), ['old one'])
    assert [l['text'] for l in quiet['lines']] == ['old one']


# ── Append-mode pure logic ──────────────────────────────────────────────────

def test_append_summary_appends_the_entry_stamped_with_its_range():
    prev = {'lines': [{'text': 'S1', 'start_msg_id': 1, 'end_msg_id': 2}]}
    out = append_summary(prev, {'lines': [{'text': 'S2'}]}, (3, 4))
    assert out['lines'] == [
        {'text': 'S1', 'start_msg_id': 1, 'end_msg_id': 2},
        {'text': 'S2', 'start_msg_id': 3, 'end_msg_id': 4},
    ]
    # Inputs are not mutated.
    assert prev['lines'] == [{'text': 'S1', 'start_msg_id': 1, 'end_msg_id': 2}]


def test_append_summary_keeps_identical_text_from_distinct_message_ranges():
    prev = {'lines': [
        {'text': 'They continue onward.', 'start_msg_id': 1, 'end_msg_id': 2},
    ]}
    reply = {'lines': [{'text': 'They continue onward.'}]}

    out = append_summary(prev, reply, (3, 4))
    assert [(line['start_msg_id'], line['end_msg_id']) for line in out['lines']] == [
        (1, 2), (3, 4),
    ]

    # Retrying the same completed range remains idempotent.
    retried = append_summary(out, reply, (3, 4))
    assert retried == out


def test_append_summary_first_batch_from_empty():
    out = append_summary({'lines': []}, parse_summary('STORY SO FAR\n- first'), (1, 2))
    assert [l['text'] for l in out['lines']] == ['first']


def test_build_append_messages_asks_for_exactly_one_story_entry():
    from cozy.summarizer import APPEND_INSTRUCTIONS
    msgs = build_append_messages(
        'PREV STORY', [{'role': 'user', 'content': 'hi there'}], 300)
    assert msgs[0]['content'] == APPEND_INSTRUCTIONS
    user = msgs[1]['content']
    assert 'CURRENT STORY' in user and 'PREV STORY' in user
    assert 'hi there' in user
    assert 'exactly ONE new story entry' in user
    assert 'about 150 tokens' in user and '300 tokens' not in user
    assert 'who knows' in APPEND_INSTRUCTIONS and 'private feelings' in APPEND_INSTRUCTIONS
    assert 'quiet exchange' in APPEND_INSTRUCTIONS
    assert 'about 50 tokens' in build_append_messages('', [], 100)[1]['content']
    # The one-entry rule reaches the model through the system prompt too.
    assert 'EXACTLY ONE story line' in APPEND_INSTRUCTIONS


def _ranged_summary():
    return dump_summary_json({'lines': [
        {'text': 'First.', 'start_msg_id': 10, 'end_msg_id': 15},
        {'text': 'Second.', 'start_msg_id': 16, 'end_msg_id': 21},
    ]})


def test_fork_after_the_watermark_keeps_the_whole_summary_remapped():
    new_ids = {old: old + 100 for old in range(10, 30)}
    summary, watermark = fork_summary(_ranged_summary(), 21, 25, new_ids)
    lines = parse_summary_json(summary)['lines']
    assert [l['text'] for l in lines] == ['First.', 'Second.']
    assert (lines[0]['start_msg_id'], lines[0]['end_msg_id']) == (110, 115)
    assert (lines[1]['start_msg_id'], lines[1]['end_msg_id']) == (116, 121)
    assert watermark == 121


def test_fork_inside_the_summary_keeps_only_what_happened_before_it():
    new_ids = {old: old + 100 for old in range(10, 19)}
    summary, watermark = fork_summary(_ranged_summary(), 21, 18, new_ids)
    lines = parse_summary_json(summary)['lines']
    # "Second." covers messages after the fork point.
    assert [l['text'] for l in lines] == ['First.']
    assert watermark == 115


def test_fork_remaps_the_watermark_past_deleted_messages():
    # Message 21, the old watermark, was deleted; 20 is the last copy it still covers.
    new_ids = {old: old + 100 for old in range(10, 21)}
    new_ids.update({22: 122})
    summary, watermark = fork_summary(_ranged_summary(), 21, 22, new_ids)
    lines = parse_summary_json(summary)['lines']
    assert watermark == 120
    # The range whose end is gone keeps its text but no longer claims a label.
    assert 'start_msg_id' not in lines[1] and lines[1]['text'] == 'Second.'


def test_fork_with_nothing_to_carry_over():
    assert fork_summary('', None, 5, {5: 50}) == ('', None)
    assert fork_summary(_ranged_summary(), 21, 12, {10: 1, 11: 2, 12: 3}) == ('', None)


def test_build_append_messages_labels_speakers_by_name():
    msgs = build_append_messages('', [
        {'role': 'character', 'content': 'Halt.', 'name': 'Sasha'},
        {'role': 'user', 'content': 'Hello.', 'name': 'Morgan'},
        {'role': 'user', 'content': 'Unlabelled.'},
    ], 240)
    user = msgs[1]['content']
    assert 'Sasha: Halt.' in user and 'Morgan: Hello.' in user
    # A caller with no names still gets the role labels.
    assert 'User: Unlabelled.' in user


def test_resolve_names_matches_the_frontend():
    assert resolve_names('{{char}} meets {{USER}}.', 'Sasha', 'Morgan') == 'Sasha meets Morgan.'
    # Names are inserted literally, never read as replacement syntax.
    assert resolve_names('{{char}}', r'\1 $&', 'x') == r'\1 $&'
    assert resolve_names(None, 'a', 'b') == ''


def test_entry_token_limit_keeps_room_for_multiple_entries():
    # A 12k summary still tops one batch out at 300.
    assert entry_token_limit(12000) == 300
    # Small summaries scale down so one entry does not occupy most of the summary.
    assert entry_token_limit(800) == 100
    assert entry_token_limit(100) == 48
    assert entry_token_limit(30) == 30
    assert entry_token_limit(0) == 300       # uncapped


def test_append_entry_problems_names_a_line_over_its_limit():
    problems = append_entry_problems({'lines': [{'text': 'sprawling detail ' * 30}]}, 60)
    assert len(problems) == 1
    assert 'story line' in problems[0] and 'limit 60' in problems[0]
    assert append_entry_problems({'lines': [{'text': 'fine'}]}, 60) == []
    assert append_entry_problems({'lines': []}, 60) == ['no story line']


def test_fit_append_entries_trims_the_line_into_its_limit():
    fitted = fit_append_entries({'lines': [{'text': 'sprawling detail ' * 30}]}, 60)
    assert append_entry_problems(fitted, 60) == []
    assert fitted['lines'][0]['text'].startswith('sprawling detail')
    assert fitted['lines'][0]['text'].endswith('…')


def test_parse_summarizer_output_rejects_empty_and_malformed_content():
    for content in ('', 'just some prose', '- a beat with no heading'):
        with pytest.raises(ValueError):
            parse_summarizer_output(content)
    # The heading alone parses to nothing; the worker reports the missing story line.
    assert parse_summarizer_output('STORY SO FAR') == {'lines': []}


def test_parse_summarizer_output_skips_a_preamble_before_the_story_heading():
    obj = parse_summarizer_output('Here is the update:\n\nSTORY SO FAR\n- they reach the gate')
    assert [l['text'] for l in obj['lines']] == ['they reach the gate']


def test_parse_summarizer_output_strips_reasoning_block():
    obj = parse_summarizer_output(
        '<think>private chain of thought</think>\n'
        'STORY SO FAR\n- visible event'
    )
    assert [line['text'] for line in obj['lines']] == ['visible event']


def test_strip_thinking_content_handles_multiple_and_incomplete_blocks():
    assert strip_thinking_content(
        'before<think>one</think>middle<thinking>two</thinking>after'
    ) == 'beforemiddleafter'
    assert strip_thinking_content('visible<|thinking|>unfinished') == 'visible'


def test_strip_thinking_content_drops_reasoning_before_a_lone_close_tag():
    assert strip_thinking_content('Let me weigh this.\n</think>\n\nThe answer.') == 'The answer.'
    assert strip_thinking_content('No reasoning here.') == 'No reasoning here.'


# ── Helpers for endpoint/worker tests ───────────────────────────────────────

def _add_messages(client, chat_id, n):
    ids = []
    for i in range(n):
        role = 'user' if i % 2 == 0 else 'character'
        r = client.post(f'/api/chats/{chat_id}/messages', json={'role': role, 'content': f'msg {i}'})
        assert r.status_code in (200, 201), r.get_data(as_text=True)
        ids.append(r.get_json()['id'])
    return ids


def _batch_every(monkeypatch, n):
    """Size each batch at ``n`` of ``_add_messages``' messages, which estimate at 3 tokens."""
    monkeypatch.setattr(summaries, '_batch_target_tokens', lambda _settings: 3 * n)


def _store_summary(chat_id, summary_obj, watermark=None):
    """Seed server-owned summary state without using the public chat patch route."""
    with shared.get_db() as conn:
        conn.execute(
            'UPDATE chats SET summary_json=?, summary_up_to_msg_id=? WHERE id=?',
            (dump_summary_json(summary_obj), watermark, chat_id),
        )


CANNED = "STORY SO FAR\n- Something happened."


# ── The worker ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize('body', [
    {},
    {'choices': []},
    {'choices': [{}]},
    {'choices': [{'message': {'content': ''}}]},
    {'choices': [{'message': {'content': None}}]},
])
def test_call_summarizer_rejects_malformed_completion_body(client, monkeypatch, body):
    client.put('/api/settings', json={
        'summary_api_endpoint': 'http://summarizer',
        'summary_api_model': 'summary-model',
    })

    class FakeResponse:
        is_redirect = False

        def raise_for_status(self):
            return None

        def json(self):
            return body

    monkeypatch.setattr(llm_routes.http_requests, 'post', lambda *args, **kwargs: FakeResponse())

    with pytest.raises(RuntimeError):
        summaries.call_summarizer([{'role': 'user', 'content': 'summarize'}])


@pytest.mark.parametrize(('cap_tokens', 'expected'), [(50, 512), (500, 625), (4000, 5000)])
def test_call_summarizer_bounds_single_response_with_headroom(
        client, monkeypatch, cap_tokens, expected):
    """The completion stays bounded but keeps headroom over the cap: a
    compress-mode overshoot must hit enforce_cap's oldest-first trim, not the
    provider's newest-first truncation."""
    client.put('/api/settings', json={
        'summary_api_endpoint': 'http://summarizer',
        'summary_api_model': 'summary-model',
    })
    captured = {}

    class FakeResponse:
        is_redirect = False

        def raise_for_status(self):
            return None

        def json(self):
            return {'choices': [{'message': {'content': CANNED}}]}

    def fake_post(*args, **kwargs):
        captured.update(kwargs['json'])
        return FakeResponse()

    monkeypatch.setattr(llm_routes.http_requests, 'post', fake_post)

    assert summaries.call_summarizer(
        [{'role': 'user', 'content': 'summarize'}], cap_tokens
    ) == CANNED
    assert captured['max_tokens'] == expected


def test_call_summarizer_rejects_length_truncated_completion(client, monkeypatch):
    """finish_reason == 'length' means chopped memory; it must fail the batch
    rather than being parsed (a cut mid-bullet still parses cleanly)."""
    client.put('/api/settings', json={
        'summary_api_endpoint': 'http://summarizer',
        'summary_api_model': 'summary-model',
    })

    class FakeResponse:
        is_redirect = False

        def raise_for_status(self):
            return None

        def json(self):
            return {'choices': [{
                'finish_reason': 'length',
                'message': {'content': 'STORY SO FAR\n- Beat one, then the two of them'},
            }]}

    monkeypatch.setattr(llm_routes.http_requests, 'post', lambda *a, **k: FakeResponse())

    with pytest.raises(RuntimeError, match='cut off'):
        summaries.call_summarizer([{'role': 'user', 'content': 'summarize'}], 500)


@pytest.mark.parametrize(('max_tokens', 'expected'), [(512, 16384), (8000, 32000)])
def test_call_summarizer_after_a_cutoff_sends_the_larger_allowance(
        client, monkeypatch, max_tokens, expected):
    client.put('/api/settings', json={
        'summary_api_endpoint': 'http://summarizer',
        'summary_api_model': 'summary-model',
        'sampler_max_tokens': str(max_tokens),
    })
    captured = {}

    class FakeResponse:
        is_redirect = False

        def raise_for_status(self):
            return None

        def json(self):
            return {'choices': [{'message': {'content': CANNED}}]}

    def fake_post(*args, **kwargs):
        captured.update(kwargs['json'])
        return FakeResponse()

    monkeypatch.setattr(llm_routes.http_requests, 'post', fake_post)
    summaries.call_summarizer([{'role': 'user', 'content': 'summarize'}], 200, after_cutoff=True)
    assert captured['max_tokens'] == expected


@pytest.mark.parametrize('stop_reason, outcome', [('end_turn', CANNED), ('max_tokens', 'cut off')])
def test_call_summarizer_speaks_claudes_api(client, monkeypatch, stop_reason, outcome):
    """A Claude summarizer endpoint gets a Messages request and its reply is
    read from the text block; max_tokens still fails the batch as cut off."""
    client.put('/api/settings', json={
        'summary_api_endpoint': 'https://api.anthropic.com/v1',
        'summary_api_key': 'sk-ant-test',
        'summary_api_model': 'claude-haiku-5-5',
    })
    captured = {}

    class FakeResponse:
        is_redirect = False

        def raise_for_status(self):
            return None

        def json(self):
            return {'type': 'message', 'stop_reason': stop_reason,
                    'content': [{'type': 'text', 'text': CANNED}]}

    def fake_post(url, json, headers, timeout, allow_redirects):
        assert not allow_redirects
        captured.update(url=url, json=json, headers=headers)
        return FakeResponse()

    monkeypatch.setattr(llm_routes.http_requests, 'post', fake_post)
    messages = [{'role': 'system', 'content': 'rules'}, {'role': 'user', 'content': 'summarize'}]
    if outcome == CANNED:
        assert summaries.call_summarizer(messages, 500) == CANNED.strip()
    else:
        with pytest.raises(RuntimeError, match=outcome):
            summaries.call_summarizer(messages, 500)
    assert captured['url'] == 'https://api.anthropic.com/v1/messages'
    assert captured['headers']['x-api-key'] == 'sk-ant-test'
    assert captured['json']['system'][0]['text'] == 'rules'
    assert captured['json']['messages'] == [{'role': 'user', 'content': 'summarize'}]
    assert captured['json']['max_tokens'] > 0


def test_run_job_folds_and_advances_watermark(client, sample_chat, monkeypatch):
    calls = []
    monkeypatch.setattr(summaries, 'call_summarizer',
                        lambda messages, cap_tokens=0, **_: calls.append(messages) or CANNED)
    ids = _add_messages(client, sample_chat['id'], 5)

    summaries._run_summary_job(sample_chat['id'], ids[-1])

    with shared.get_db() as conn:
        row = conn.execute('SELECT * FROM chats WHERE id=?', (sample_chat['id'],)).fetchone()
    assert row['summary_status'] == 'idle'
    assert row['summary_up_to_msg_id'] == ids[-1]
    obj = parse_summary_json(row['summary_json'])
    assert [l['text'] for l in obj['lines']] == ['Something happened.']
    assert len(calls) >= 1


def test_run_job_batches_by_tokens(client, sample_chat, monkeypatch):
    _batch_every(monkeypatch, 2)
    calls = []
    monkeypatch.setattr(summaries, 'call_summarizer',
                        lambda messages, cap_tokens=0, **_: calls.append(1) or CANNED)
    ids = _add_messages(client, sample_chat['id'], 5)
    summaries._run_summary_job(sample_chat['id'], ids[-1])
    # Two full batches, and the last message is half a batch: enough to stand alone.
    assert len(calls) == 3


@pytest.mark.parametrize('with_boundaries', [False, True])
def test_older_clients_cannot_pack_seven_exchanges_into_one_entry(
        client, sample_chat, monkeypatch, with_boundaries):
    cid = sample_chat['id']
    ids = _add_messages(client, cid, 14)
    replies = iter(('First.', 'Second.'))
    monkeypatch.setattr(summaries, 'call_summarizer',
                        lambda *a, **kw: 'STORY SO FAR\n- ' + next(replies))
    ends = [ids[-1]] if with_boundaries else None
    summaries._run_summary_job(cid, ids[-1], batch_end_ids=ends)
    entries = parse_summary_json(_chat_row(cid)['summary_json'])['lines']
    assert [(line['start_msg_id'], line['end_msg_id']) for line in entries] == [
        (ids[0], ids[11]), (ids[12], ids[13]),
    ]


def test_run_job_folds_a_trailing_sliver_into_the_last_batch(
        client, sample_chat, monkeypatch):
    """Under half a batch left at the end joins the batch before it, not an entry of its own."""
    _batch_every(monkeypatch, 4)
    calls = []
    monkeypatch.setattr(summaries, 'call_summarizer',
                        lambda messages, cap_tokens=0, **_: calls.append(messages) or CANNED)
    ids = _add_messages(client, sample_chat['id'], 5)

    summaries._run_summary_job(sample_chat['id'], ids[-1])

    assert len(calls) == 1
    assert 'msg 4' in calls[0][1]['content']


def test_batches_are_sized_on_the_text_the_browser_measures(
        client, sample_chat, monkeypatch):
    """Reasoning is left out of a message's size, and names are resolved only after it
    is measured: the browser picked the run's end from the stored text."""
    sizes_seen = []
    real_token_batches = summaries.token_batches
    monkeypatch.setattr(
        summaries, 'token_batches',
        lambda sizes, target: sizes_seen.append(sizes) or real_token_batches(sizes, target),
    )
    monkeypatch.setattr(summaries, 'call_summarizer', lambda messages, cap_tokens=0, **_: CANNED)
    stored = '<think>' + 'private reasoning ' * 50 + '</think>' + '{{user}} ' * 40
    message = client.post(f'/api/chats/{sample_chat["id"]}/messages', json={
        'role': 'user', 'content': stored,
    }).get_json()

    summaries._run_summary_job(sample_chat['id'], message['id'])

    visible = strip_thinking_content(stored)
    # The default persona's name is longer than the placeholder, so resolving first
    # would measure a different size.
    assert estimate_tokens(resolve_names(visible, 'TestChar', 'Default Persona')) \
        != estimate_tokens(visible)
    assert sizes_seen == [[estimate_tokens(visible)]]


def test_run_job_sends_names_not_placeholders(client, sample_chat, sample_persona, monkeypatch):
    """The stored greeting keeps {{char}}/{{user}}; the summarizer must read names."""
    sent = []
    monkeypatch.setattr(summaries, 'call_summarizer',
                        lambda messages, cap_tokens=0, **_: sent.append(messages) or CANNED)
    chat_id = sample_chat['id']
    client.put(f'/api/chats/{chat_id}', json={'persona_id': sample_persona['id']})
    greeting = client.post(f'/api/chats/{chat_id}/messages', json={
        'role': 'character', 'content': '{{char}} salutes {{user}} at the gate.',
    }).get_json()
    reply = client.post(f'/api/chats/{chat_id}/messages', json={
        'role': 'user', 'content': 'Hi, {{char}}.', 'persona_id': sample_persona['id'],
    }).get_json()

    summaries._run_summary_job(chat_id, reply['id'])

    prompt = sent[0][1]['content']
    assert '{{' not in prompt
    assert 'TestChar: TestChar salutes TestUser at the gate.' in prompt
    assert 'TestUser: Hi, TestChar.' in prompt
    assert greeting['id'] < reply['id']


def test_run_job_incremental(client, sample_chat, monkeypatch):
    monkeypatch.setattr(summaries, 'call_summarizer', lambda messages, cap_tokens=0, **_: CANNED)
    ids = _add_messages(client, sample_chat['id'], 3)
    summaries._run_summary_job(sample_chat['id'], ids[1])
    with shared.get_db() as conn:
        wm1 = conn.execute('SELECT summary_up_to_msg_id FROM chats WHERE id=?',
                           (sample_chat['id'],)).fetchone()[0]
    assert wm1 == ids[1]
    # Second run only folds messages after the watermark.
    seen = []
    monkeypatch.setattr(summaries, 'call_summarizer',
                        lambda messages, cap_tokens=0, **_: seen.append(messages) or CANNED)
    summaries._run_summary_job(sample_chat['id'], ids[2])
    with shared.get_db() as conn:
        wm2 = conn.execute('SELECT summary_up_to_msg_id FROM chats WHERE id=?',
                           (sample_chat['id'],)).fetchone()[0]
    assert wm2 == ids[2]
    assert 'msg 2' in seen[-1][1]['content']  # only the new message went in


def _chat_row(chat_id):
    with shared.get_db() as conn:
        return conn.execute('SELECT * FROM chats WHERE id=?', (chat_id,)).fetchone()


@pytest.mark.parametrize('action', ['edit', 'delete', 'select', 'add'])
def test_changed_history_rewinds_to_last_unaffected_batch(client, sample_chat, action):
    cid = sample_chat['id']
    ids = _add_messages(client, cid, 6)
    url = f'/api/messages/{ids[3]}'
    if action == 'select':
        client.post(url + '/swipes', json={'content': 'second version'})
    lines = [{'text': f'Entry {i}', 'start_msg_id': ids[i], 'end_msg_id': ids[i+1]}
             for i in (0, 2, 4)]
    _store_summary(cid, {'lines': lines}, ids[-1])
    if action == 'delete':
        result = client.delete(url)
    elif action == 'add':
        result = client.post(url + '/swipes', json={'content': 'another version'})
    elif action == 'select':
        result = client.put(url, json={'swipe_index': 0})
    else:
        result = client.put(url, json={'swipe_index': 0, 'content': 'corrected'})
    assert result.get_json()['memory']['summary_up_to_msg_id'] == ids[1]
    assert parse_summary_json(_chat_row(cid)['summary_json'])['lines'] == lines[:1]
    fork = client.post(f'/api/chats/{cid}/fork?message_id={ids[-1]}').get_json()
    assert [e['text'] for e in fork['summary']['lines']] == ['Entry 0']


def test_unchanged_text_and_edits_after_summary_keep_memory(client, sample_chat):
    cid = sample_chat['id']
    ids = _add_messages(client, cid, 3)
    _store_summary(cid, {'lines': [{'text': 'Keep me.'}]}, ids[1])
    for index in (0, 2):
        text = 'msg 0' if index == 0 else 'changed'
        result = client.put(f'/api/messages/{ids[index]}', json={'swipe_index': 0, 'content': text})
        assert result.get_json() == {'success': True}
    assert _chat_row(cid)['summary_up_to_msg_id'] == ids[1]


def test_edit_during_model_call_cannot_publish_stale_story(client, sample_chat, monkeypatch):
    cid = sample_chat['id']
    ids = _add_messages(client, cid, 2)

    def edit(messages, *args, **kwargs):
        client.put(f'/api/messages/{ids[0]}', json={'swipe_index': 0, 'content': 'changed'})
        return CANNED

    monkeypatch.setattr(summaries, 'call_summarizer', edit)
    summaries._run_summary_job(cid, ids[-1])
    row = _chat_row(cid)
    assert row['summary_status'] == 'error'
    assert 'Messages changed' in row['summary_status_detail']
    assert row['summary_up_to_msg_id'] is None
    assert not parse_summary_json(row['summary_json'])['lines']


def test_run_job_error_sets_error_status(client, sample_chat, monkeypatch):
    calls = []

    def boom(messages, cap_tokens=0, **_):
        calls.append(messages)
        raise RuntimeError('summarizer exploded')
    monkeypatch.setattr(summaries, 'call_summarizer', boom)
    ids = _add_messages(client, sample_chat['id'], 2)
    summaries._run_summary_job(sample_chat['id'], ids[-1])
    row = _chat_row(sample_chat['id'])
    assert row['summary_status'] == 'error'
    assert 'exploded' in row['summary_status_detail']
    # One retry, then the failure stands.
    assert len(calls) == summaries.BATCH_ATTEMPTS == 2


def test_expected_job_failures_log_one_line_and_bugs_keep_their_traceback(
        client, sample_chat, monkeypatch, caplog):
    ids = _add_messages(client, sample_chat['id'], 2)

    def provider_down(messages, cap_tokens=0, **_):
        raise RuntimeError('503 Service Unavailable')
    monkeypatch.setattr(summaries, 'call_summarizer', provider_down)
    with caplog.at_level('INFO', logger='cozy'):
        summaries._run_summary_job(sample_chat['id'], ids[-1])
    failed = [r for r in caplog.records if 'Summary job failed' in r.getMessage()]
    assert [r.levelname for r in failed] == ['WARNING']
    assert '503 Service Unavailable' in failed[0].getMessage()
    assert not any(r.exc_info for r in caplog.records if r.levelno >= 30)

    caplog.clear()

    def bug(messages, cap_tokens=0, **_):
        raise KeyError('lines')
    monkeypatch.setattr(summaries, 'call_summarizer', bug)
    with caplog.at_level('INFO', logger='cozy'):
        summaries._run_summary_job(sample_chat['id'], ids[-1])
    failed = [r for r in caplog.records if 'Summary job failed' in r.getMessage()]
    assert failed and failed[0].levelname == 'ERROR' and failed[0].exc_info


def test_run_job_retries_a_failed_request_once(client, sample_chat, monkeypatch):
    """A dropped connection or a 502 from a restarting endpoint must not end the run."""
    outcomes = iter([RuntimeError('502 Bad Gateway'), CANNED])

    def flaky(messages, cap_tokens=0, **_):
        outcome = next(outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(summaries, 'call_summarizer', flaky)
    ids = _add_messages(client, sample_chat['id'], 2)
    summaries._run_summary_job(sample_chat['id'], ids[-1])

    row = _chat_row(sample_chat['id'])
    assert row['summary_status'] == 'idle'
    assert row['summary_up_to_msg_id'] == ids[-1]


def test_run_job_retries_a_cut_off_reply_at_once_with_room_to_think(
        client, sample_chat, monkeypatch):
    """A thinking model that spends the allowance before it writes is cut off at the
    same place again if the retry resends that allowance, every run after every reply."""
    calls = []

    def thinks_long(messages, cap_tokens=0, after_cutoff=False):
        calls.append(after_cutoff)
        if not after_cutoff:
            raise summaries.SummaryCutOff('cut off')
        return CANNED

    monkeypatch.setattr(summaries, 'call_summarizer', thinks_long)
    monkeypatch.setattr(summaries.time, 'sleep', lambda s: pytest.fail('paused'))
    ids = _add_messages(client, sample_chat['id'], 2)
    summaries._run_summary_job(sample_chat['id'], ids[-1])

    row = _chat_row(sample_chat['id'])
    assert calls == [False, True]
    assert row['summary_status'] == 'idle'
    assert row['summary_up_to_msg_id'] == ids[-1]


@pytest.mark.parametrize('reply', [
    '',
    'not the requested format',
])
def test_run_job_rejects_invalid_model_content_without_advancing(
        client, sample_chat, monkeypatch, reply):
    calls = []
    monkeypatch.setattr(summaries, 'call_summarizer',
                        lambda messages, cap_tokens=0, **_: calls.append(messages) or reply)
    ids = _add_messages(client, sample_chat['id'], 2)

    summaries._run_summary_job(sample_chat['id'], ids[-1])

    row = _chat_row(sample_chat['id'])
    assert row['summary_json'] == ''
    assert row['summary_up_to_msg_id'] is None
    assert row['summary_status'] == 'error'
    # The retry told the model what was wrong with the first reply.
    assert len(calls) == 2
    assert 'YOUR PREVIOUS REPLY WAS REJECTED' in calls[1][1]['content']


def test_run_job_retries_a_missing_story_line_without_skipping_messages(
        client, sample_chat, monkeypatch):
    """A heading without a story must not remove messages from raw history."""
    calls = []
    monkeypatch.setattr(summaries, 'call_summarizer',
                        lambda messages, cap_tokens=0, **_: calls.append(messages)
                        or 'STORY SO FAR')
    ids = _add_messages(client, sample_chat['id'], 2)

    summaries._run_summary_job(sample_chat['id'], ids[-1])

    assert len(calls) == 2
    assert 'no story line' in calls[1][1]['content']
    row = _chat_row(sample_chat['id'])
    assert row['summary_status'] == 'error'
    assert row['summary_up_to_msg_id'] is None
    assert parse_summary_json(row['summary_json'])['lines'] == []
    assert 'no story entry for batch 1/1' in row['summary_status_detail']

    monkeypatch.setattr(summaries, 'call_summarizer', lambda *a, **kw: CANNED)
    summaries._run_summary_job(sample_chat['id'], ids[-1])
    row = _chat_row(sample_chat['id'])
    assert row['summary_up_to_msg_id'] == ids[-1]
    assert parse_summary_json(row['summary_json'])['lines'][0]['start_msg_id'] == ids[0]


@pytest.mark.parametrize('tokens', [175, 260, 300])
def test_entries_above_the_writing_target_are_saved_without_retry(
        client, sample_chat, monkeypatch, tokens):
    client.put('/api/settings', json={'context_max_tokens': '32768', 'summary_cap_pct': '10'})
    entry = 'x' * (tokens * 4)
    calls = []

    def complete(messages, cap_tokens=0, **_):
        calls.append(messages)
        return f'STORY SO FAR\n- {entry}'

    monkeypatch.setattr(summaries, 'call_summarizer', complete)
    cid = sample_chat['id']
    ids = _add_messages(client, cid, 2)
    summaries._run_summary_job(cid, ids[-1])
    assert len(calls) == 1
    assert 'about 150 tokens' in calls[0][1]['content']
    assert parse_summary_json(_chat_row(cid)['summary_json'])['lines'][0]['text'] == entry


def test_overlong_entry_is_sent_back_with_a_note_and_the_corrected_reply_is_kept(
        client, sample_chat, monkeypatch):
    """A line over its limit once stalled the chat: the batch failed, and every later
    run resent the same messages and got the same reply."""
    long_entry = 'They cross the river, ' + 'recounting old debts and favours ' * 60
    replies = iter([
        f'STORY SO FAR\n- {long_entry}',
        'STORY SO FAR\n- They cross the river.',
    ])
    calls = []

    def complete(messages, cap_tokens=0, **_):
        calls.append(messages)
        return next(replies)

    monkeypatch.setattr(summaries, 'call_summarizer', complete)
    ids = _add_messages(client, sample_chat['id'], 2)
    summaries._run_summary_job(sample_chat['id'], ids[-1])

    assert len(calls) == 2
    note = calls[1][1]['content'].split('YOUR PREVIOUS REPLY WAS REJECTED')[1]
    entry_tokens = entry_token_limit(summaries._cap_tokens(get_settings()))
    assert 'story line' in note and f'limit {entry_tokens}' in note
    row = _chat_row(sample_chat['id'])
    assert row['summary_status'] == 'idle'
    assert row['summary_status_detail'] == ''
    assert row['summary_up_to_msg_id'] == ids[-1]
    assert [l['text'] for l in parse_summary_json(row['summary_json'])['lines']] == [
        'They cross the river.',
    ]


def test_overlong_reply_twice_is_trimmed_and_the_run_moves_on(
        client, sample_chat, monkeypatch):
    client.put('/api/settings', json={
        'context_max_tokens': '500',
        'summary_cap_pct': '10',
    })
    # Exercise the retry for a single batch, even with this tiny context.
    _batch_every(monkeypatch, 2)
    over_cap = f"STORY SO FAR\n- {'important context ' * 100}"
    calls = []

    def complete(messages, cap_tokens=0, **_):
        calls.append(messages)
        return over_cap

    monkeypatch.setattr(summaries, 'call_summarizer', complete)
    ids = _add_messages(client, sample_chat['id'], 2)
    summaries._run_summary_job(sample_chat['id'], ids[-1])

    assert len(calls) == 2
    row = _chat_row(sample_chat['id'])
    assert row['summary_status'] == 'idle'
    assert row['summary_up_to_msg_id'] == ids[-1]
    assert 'after a retry' in row['summary_status_detail']
    entry_tokens = entry_token_limit(summaries._cap_tokens(get_settings()))
    story = [l['text'] for l in parse_summary_json(row['summary_json'])['lines']]
    assert story and story[0].startswith('important context')
    assert estimate_tokens(story[0]) <= entry_tokens


def test_append_mode_accumulates_story_across_batches(client, sample_chat, monkeypatch):
    """The core fix: consecutive batches ADD story beats instead of compressing."""
    from cozy.summarizer import APPEND_INSTRUCTIONS
    _batch_every(monkeypatch, 1)
    replies = iter((
        'STORY SO FAR\n- S1 happened',
        'STORY SO FAR\n- S2 happened',
    ))
    calls = []

    def complete(messages, cap_tokens=0, **_):
        calls.append(messages)
        return next(replies)

    monkeypatch.setattr(summaries, 'call_summarizer', complete)
    ids = _add_messages(client, sample_chat['id'], 2)
    summaries._run_summary_job(sample_chat['id'], ids[-1])

    with shared.get_db() as conn:
        row = conn.execute('SELECT summary_json FROM chats WHERE id=?',
                           (sample_chat['id'],)).fetchone()
    story = summary_to_text(parse_summary_json(row['summary_json']))
    assert 'S1 happened' in story and 'S2 happened' in story  # additive, both kept
    # Both batches used the additive builder while under cap.
    assert len(calls) == 2
    assert all(m[0]['content'] == APPEND_INSTRUCTIONS for m in calls)


def test_each_batch_becomes_one_entry_stamped_with_its_message_range(
        client, sample_chat, monkeypatch):
    """The whole contract: N messages in, one ranged entry out, per batch."""
    _batch_every(monkeypatch, 2)
    replies = iter((
        'STORY SO FAR\n- First stretch.',
        'STORY SO FAR\n- Second stretch.',
    ))
    monkeypatch.setattr(
        summaries, 'call_summarizer', lambda messages, cap_tokens=0, **_: next(replies))
    ids = _add_messages(client, sample_chat['id'], 4)

    summaries._run_summary_job(sample_chat['id'], ids[-1])

    with shared.get_db() as conn:
        row = conn.execute('SELECT summary_json FROM chats WHERE id=?',
                           (sample_chat['id'],)).fetchone()
    story = parse_summary_json(row['summary_json'])['lines']
    assert [l['text'] for l in story] == ['First stretch.', 'Second stretch.']
    assert [(l['start_msg_id'], l['end_msg_id']) for l in story] == [
        (ids[0], ids[1]), (ids[2], ids[3]),
    ]


def test_browser_batch_plan_checkpoints_every_message_once_even_after_a_retry(
        client, sample_chat, monkeypatch):
    cid = sample_chat['id']
    client.put(f'/api/chats/{cid}', json={'summary_enabled': True})
    ids = _add_messages(client, cid, 7)
    plan = {'up_to_msg_id': ids[5], 'batch_end_ids': [ids[1], ids[2], ids[5]]}
    jobs = []
    monkeypatch.setattr(summaries, '_spawn_job', lambda *args: jobs.append(args))
    calls = []

    def complete(messages, cap_tokens=0, **_):
        calls.append(messages[1]['content'].split('NEW MESSAGES TO FOLD IN:')[1])
        if len(calls) in (2, 3):
            raise RuntimeError('interrupted')
        return f'STORY SO FAR\n- Event {len(calls)}.'

    monkeypatch.setattr(summaries, 'call_summarizer', complete)
    for status, end in [('error', ids[1]), ('idle', ids[5])]:
        response = client.post(f'/api/chats/{cid}/summary/run', json=plan)
        assert response.status_code == 202
        chat, up_to, token, ends = jobs.pop()
        summaries._run_summary_job(chat, up_to, True, token, ends)
        row = _chat_row(cid)
        assert row['summary_status'] == status
        assert row['summary_up_to_msg_id'] == end

    entries = parse_summary_json(row['summary_json'])['lines']
    assert [(line['start_msg_id'], line['end_msg_id']) for line in entries] == [
        (ids[0], ids[1]), (ids[2], ids[2]), (ids[3], ids[5]),
    ]
    assert [[i for i in range(7) if f'msg {i}' in prompt] for prompt in calls] == [
        [0, 1], [2], [2], [2], [3, 4, 5],
    ]


def test_invalid_summary_plans_cannot_move_the_checkpoint(client, sample_chat):
    cid = sample_chat['id']
    client.put(f'/api/chats/{cid}', json={'summary_enabled': True})
    first, second, last = _add_messages(client, cid, 3)
    for ends in [[], 'bad', [True, second], [0, second], [second, second],
                 [second, first, second], [first], [first, last]]:
        response = client.post(f'/api/chats/{cid}/summary/run', json={
            'up_to_msg_id': last if ends == [first, last] else second,
            'batch_end_ids': ends,
        })
        assert response.status_code == 400
    assert _chat_row(cid)['summary_up_to_msg_id'] is None


def test_missing_batch_boundary_stops_before_any_messages_are_summarized(
        client, sample_chat, monkeypatch):
    cid = sample_chat['id']
    ids = _add_messages(client, cid, 5)
    assert client.delete(f'/api/messages/{ids[2]}').status_code in (200, 204)
    monkeypatch.setattr(summaries, 'call_summarizer', lambda *a, **k: pytest.fail('stale plan'))
    summaries._run_summary_job(cid, ids[3], batch_end_ids=[ids[1], ids[2], ids[3]])
    row = _chat_row(cid)
    assert row['summary_status'] == 'error'
    assert row['summary_up_to_msg_id'] is None


def test_multi_batch_job_reports_overall_progress(client, sample_chat, monkeypatch):
    _batch_every(monkeypatch, 2)
    monkeypatch.setattr(
        summaries, 'call_summarizer', lambda messages, cap_tokens=0, **_: CANNED)
    details = []
    set_status = summaries._set_status

    def record_status(*args, **kwargs):
        details.append(kwargs.get('detail'))
        return set_status(*args, **kwargs)

    monkeypatch.setattr(summaries, '_set_status', record_status)
    ids = _add_messages(client, sample_chat['id'], 5)

    summaries._run_summary_job(sample_chat['id'], ids[-1])

    assert details[:3] == [
        'Summarizing… (batch 1/3)',
        'Summarizing… (batch 2/3)',
        'Summarizing… (batch 3/3)',
    ]


def test_a_split_reply_still_produces_exactly_one_entry(
        client, sample_chat, monkeypatch):
    """A model that ignores the one-entry rule must not desync entries from batches."""
    monkeypatch.setattr(
        summaries, 'call_summarizer',
        lambda messages, cap_tokens=0, **_: (
            'STORY SO FAR\n- Beat one.\n- Beat two.\n- Beat three.'
        ),
    )
    ids = _add_messages(client, sample_chat['id'], 2)

    summaries._run_summary_job(sample_chat['id'], ids[-1])

    with shared.get_db() as conn:
        row = conn.execute('SELECT summary_json FROM chats WHERE id=?',
                           (sample_chat['id'],)).fetchone()
    story = parse_summary_json(row['summary_json'])['lines']
    assert [l['text'] for l in story] == ['Beat one. Beat two. Beat three.']
    assert (story[0]['start_msg_id'], story[0]['end_msg_id']) == (ids[0], ids[-1])


def test_full_summary_sheds_its_oldest_entry(client, sample_chat, monkeypatch):
    """With no compression pass left, the cap is a rolling window over recent entries."""
    client.put('/api/settings', json={
        'context_max_tokens': '600',
        'summary_cap_pct': '10',
    })
    _batch_every(monkeypatch, 1)
    # Each delta fits its 48-token entry limit, while three entries cannot all fit the
    # 60-token summary, exercising ordinary oldest-first rolloff.
    beat = 'a fairly wordy beat carrying real narrative weight ' * 2
    replies = iter((
        f'STORY SO FAR\n- OLDEST {beat}',
        f'STORY SO FAR\n- MIDDLE {beat}',
        f'STORY SO FAR\n- NEWEST {beat}',
    ))
    monkeypatch.setattr(
        summaries, 'call_summarizer', lambda messages, cap_tokens=0, **_: next(replies))
    ids = _add_messages(client, sample_chat['id'], 3)

    summaries._run_summary_job(sample_chat['id'], ids[-1])

    with shared.get_db() as conn:
        row = conn.execute('SELECT summary_json FROM chats WHERE id=?',
                           (sample_chat['id'],)).fetchone()
    stored = summary_to_text(parse_summary_json(row['summary_json']))
    assert 'OLDEST' not in stored      # rolled off
    assert 'NEWEST' in stored          # the recent past survives


def test_append_overflow_cannot_evict_the_previous_entries(client, sample_chat, monkeypatch):
    """An oversized delta is cut to its entry limit, not left to swamp the summary and
    push older memory out through enforce_cap."""
    from cozy.summarizer import APPEND_INSTRUCTIONS
    # An 800-token summary: one entry at most 100 tokens.
    client.put('/api/settings', json={'context_max_tokens': '8000', 'summary_cap_pct': '10'})
    over_cap = f"STORY SO FAR\n- {'sprawling detail ' * 100}"
    calls = []

    def complete(messages, cap_tokens=0, **_):
        calls.append(messages)
        return over_cap

    monkeypatch.setattr(summaries, 'call_summarizer', complete)
    ids = _add_messages(client, sample_chat['id'], 2)
    _store_summary(sample_chat['id'], {
        'lines': [{'text': 'previous useful memory'}],
    }, watermark=ids[0])
    summaries._run_summary_job(sample_chat['id'], ids[-1])

    assert len(calls) == 2
    assert all(call[0]['content'] == APPEND_INSTRUCTIONS for call in calls)
    row = _chat_row(sample_chat['id'])
    story = [l['text'] for l in parse_summary_json(row['summary_json'])['lines']]
    assert story[0] == 'previous useful memory'
    assert story[1].startswith('sprawling detail') and estimate_tokens(story[1]) <= 100
    assert row['summary_up_to_msg_id'] == ids[-1]
    assert row['summary_status'] == 'idle'


def test_run_job_strips_hidden_thinking(client, sample_chat, monkeypatch):
    response = client.post(
        f'/api/chats/{sample_chat["id"]}/messages',
        json={
            'role': 'character',
            'content': '<think>private reasoning</think>The visible answer.',
        },
    )
    message_id = response.get_json()['id']
    calls = []
    monkeypatch.setattr(
        summaries,
        'call_summarizer',
        lambda messages, cap_tokens=0, **_: calls.append(messages) or CANNED,
    )

    summaries._run_summary_job(sample_chat['id'], message_id)

    prompt = calls[0][1]['content']
    assert 'private reasoning' not in prompt
    assert 'The visible answer.' in prompt


def test_thinking_only_chunk_advances_without_model_call(
        client, sample_chat, monkeypatch):
    cid = sample_chat['id']
    original = {'lines': [
        {'text': 'Existing visible memory.'},
    ]}
    _store_summary(cid, original)
    response = client.post(f'/api/chats/{cid}/messages', json={
        'role': 'character',
        'content': '<think>reasoning that should stay hidden</think>',
    })
    message_id = response.get_json()['id']
    monkeypatch.setattr(
        summaries,
        'call_summarizer',
        lambda *args, **kwargs: pytest.fail('thinking-only history must not call the model'),
    )

    summaries._run_summary_job(cid, message_id)

    with shared.get_db() as conn:
        row = conn.execute(
            'SELECT summary_json, summary_up_to_msg_id, summary_status FROM chats WHERE id=?',
            (cid,),
        ).fetchone()
    assert parse_summary_json(row['summary_json']) == original
    assert row['summary_up_to_msg_id'] == message_id
    assert row['summary_status'] == 'idle'


def test_pause_discards_inflight_result_and_keeps_last_checkpoint(
        client, sample_chat, monkeypatch):
    cid = sample_chat['id']
    client.put(f'/api/chats/{cid}', json={'summary_enabled': True})
    _batch_every(monkeypatch, 1)
    ids = _add_messages(client, cid, 2)
    with shared.get_db() as conn:
        conn.execute(
            "UPDATE chats SET summary_status='running', summary_status_detail='Starting…' "
            'WHERE id=?',
            (cid,),
        )
    calls = 0

    def pause_on_second_call(messages, cap_tokens=0, **_):
        nonlocal calls
        calls += 1
        if calls == 2:
            client.put(f'/api/chats/{cid}', json={'summary_enabled': False})
        return CANNED

    monkeypatch.setattr(summaries, 'call_summarizer', pause_on_second_call)

    summaries._run_summary_job(cid, ids[-1], require_running=True)

    with shared.get_db() as conn:
        row = conn.execute(
            'SELECT summary_json, summary_up_to_msg_id, summary_status, '
            'summary_status_detail FROM chats WHERE id=?',
            (cid,),
        ).fetchone()
    assert calls == 2
    assert row['summary_up_to_msg_id'] == ids[0]
    assert parse_summary_json(row['summary_json'])['lines']
    assert row['summary_status'] == 'idle'
    assert row['summary_status_detail'] == ''


def test_disable_reenable_new_run_cannot_revive_old_worker(
        client, sample_chat, monkeypatch):
    cid = sample_chat['id']
    client.put(f'/api/chats/{cid}', json={'summary_enabled': True})
    message_id = _add_messages(client, cid, 1)[0]
    spawned_tokens = []

    def capture_spawn(chat_id, up_to_msg_id, job_token, batch_end_ids):
        assert chat_id == cid and up_to_msg_id == message_id
        spawned_tokens.append(job_token)

    monkeypatch.setattr(summaries, '_spawn_job', capture_spawn)
    first = client.post(
        f'/api/chats/{cid}/summary/run', json={'up_to_msg_id': message_id}
    )
    assert first.status_code == 202
    old_token = spawned_tokens[0]

    def replace_run_during_old_call(messages, cap_tokens=0, **_):
        paused = client.put(f'/api/chats/{cid}', json={'summary_enabled': False})
        assert paused.get_json()['summary_status'] == 'idle'
        client.put(f'/api/chats/{cid}', json={'summary_enabled': True})

        replacement = client.post(
            f'/api/chats/{cid}/summary/run', json={'up_to_msg_id': message_id}
        )
        assert replacement.status_code == 202
        return CANNED

    monkeypatch.setattr(summaries, 'call_summarizer', replace_run_during_old_call)
    summaries._run_summary_job(
        cid,
        message_id,
        require_running=True,
        job_token=old_token,
    )

    assert len(spawned_tokens) == 2
    assert spawned_tokens[1] != old_token
    assert summaries._job_tokens.get(cid) == spawned_tokens[1]
    with shared.get_db() as conn:
        row = conn.execute(
            'SELECT summary_json, summary_up_to_msg_id, summary_status, '
            'summary_status_detail FROM chats WHERE id=?',
            (cid,),
        ).fetchone()
    assert parse_summary_json(row['summary_json']) == {'lines': []}
    assert row['summary_up_to_msg_id'] is None
    assert row['summary_status'] == 'running'
    assert row['summary_status_detail'] == 'Starting…'


@pytest.mark.parametrize('terminal_event', ['pause', 'delete'])
def test_terminal_worker_releases_current_generation_when_status_cannot_change(
        client, sample_chat, monkeypatch, terminal_event):
    cid = sample_chat['id']
    client.put(f'/api/chats/{cid}', json={'summary_enabled': True})
    message_id = _add_messages(client, cid, 1)[0]
    spawned_tokens = []

    monkeypatch.setattr(
        summaries,
        '_spawn_job',
        lambda chat_id, up_to_msg_id, job_token, *a: spawned_tokens.append(job_token),
    )
    started = client.post(
        f'/api/chats/{cid}/summary/run', json={'up_to_msg_id': message_id}
    )
    assert started.status_code == 202
    job_token = spawned_tokens[0]
    assert summaries._job_tokens.get(cid) == job_token

    if terminal_event == 'pause':
        paused = client.put(f'/api/chats/{cid}', json={'summary_enabled': False})
        assert paused.status_code == 200
    else:
        deleted = client.delete(f'/api/chats/{cid}')
        assert deleted.status_code == 200

    monkeypatch.setattr(
        summaries,
        'call_summarizer',
        lambda *args, **kwargs: pytest.fail('paused/deleted worker must not call the model'),
    )
    summaries._run_summary_job(
        cid,
        message_id,
        require_running=True,
        job_token=job_token,
    )

    assert cid not in summaries._job_tokens


def test_run_keeps_batches_completed_before_a_failure(
        client, sample_chat, monkeypatch):
    """A run checkpoints per batch, so a failure keeps the work already paid for.

    The watermark lands on the last batch that succeeded, which is what lets the next
    run resume from there instead of re-summarizing the whole transcript.
    """
    ids = _add_messages(client, sample_chat['id'], 3)
    _batch_every(monkeypatch, 1)
    calls = 0

    def fail_second_batch(messages, cap_tokens=0, **_):
        nonlocal calls
        calls += 1
        # Calls two and three are the second batch's attempt and its retry.
        if calls in (2, 3):
            raise RuntimeError('second batch failed')
        return CANNED

    monkeypatch.setattr(summaries, 'call_summarizer', fail_second_batch)
    summaries._run_summary_job(sample_chat['id'], ids[-1])

    with shared.get_db() as conn:
        after = conn.execute(
            'SELECT summary_json, summary_up_to_msg_id, summary_status FROM chats WHERE id=?',
            (sample_chat['id'],),
        ).fetchone()
    # Batch one committed before batch two failed: its message range is retired, and
    # the summary holds that batch rather than nothing.
    assert after['summary_up_to_msg_id'] == ids[0]
    assert parse_summary_json(after['summary_json'])['lines']
    assert after['summary_status'] == 'error'




# ── Endpoints ───────────────────────────────────────────────────────────────

def test_run_endpoint_overlap_guard(client, sample_chat, monkeypatch):
    # Stub the thread spawn so the claimed 'running' state persists for the test.
    monkeypatch.setattr(summaries, '_spawn_job', lambda *a, **k: None)
    client.put(f'/api/chats/{sample_chat["id"]}', json={'summary_enabled': True})
    ids = _add_messages(client, sample_chat['id'], 2)
    r1 = client.post(f'/api/chats/{sample_chat["id"]}/summary/run', json={'up_to_msg_id': ids[-1]})
    assert r1.status_code == 202
    assert r1.get_json()['summary_status'] == 'running'
    # A second run while one is in flight is a no-op.
    r2 = client.post(f'/api/chats/{sample_chat["id"]}/summary/run', json={'up_to_msg_id': ids[-1]})
    assert r2.status_code == 409
    assert r2.get_json()['already_running'] is True


@pytest.mark.parametrize('boundary', [None, 0, -1, '1', True])
def test_run_endpoint_requires_positive_integer_boundary(
        client, sample_chat, monkeypatch, boundary):
    monkeypatch.setattr(summaries, '_spawn_job', lambda *a, **k: None)
    response = client.post(
        f'/api/chats/{sample_chat["id"]}/summary/run',
        json={'up_to_msg_id': boundary},
    )
    assert response.status_code == 400
    with shared.get_db() as conn:
        status = conn.execute(
            'SELECT summary_status FROM chats WHERE id=?', (sample_chat['id'],)
        ).fetchone()[0]
    assert status == 'idle'


def test_run_endpoint_rejects_boundary_from_another_chat(
        client, sample_chat, sample_character, monkeypatch):
    other = client.post(
        f'/api/characters/{sample_character["id"]}/chats',
        json={'name': 'Other chat'},
    ).get_json()
    other_message = _add_messages(client, other['id'], 1)[0]
    monkeypatch.setattr(summaries, '_spawn_job', lambda *a, **k: None)

    response = client.post(
        f'/api/chats/{sample_chat["id"]}/summary/run',
        json={'up_to_msg_id': other_message},
    )

    assert response.status_code == 400
    assert 'this chat' in response.get_json()['error']


def test_run_endpoint_honors_per_chat_feature_gate(client, sample_chat, monkeypatch):
    message_id = _add_messages(client, sample_chat['id'], 1)[0]
    monkeypatch.setattr(summaries, '_spawn_job', lambda *a, **k: None)

    response = client.post(
        f'/api/chats/{sample_chat["id"]}/summary/run',
        json={'up_to_msg_id': message_id},
    )

    assert response.status_code == 409
    assert 'this chat' in response.get_json()['error']


def test_run_endpoint_missing_chat(client):
    r = client.post('/api/chats/999999/summary/run', json={'up_to_msg_id': 1})
    assert r.status_code == 404


def test_reset_endpoint_clears_summary_and_watermark(client, sample_chat, monkeypatch):
    monkeypatch.setattr(summaries, 'call_summarizer', lambda messages, cap_tokens=0, **_: CANNED)
    ids = _add_messages(client, sample_chat['id'], 3)
    summaries._run_summary_job(sample_chat['id'], ids[-1])
    _store_summary(sample_chat['id'], {
        'lines': [{'text': 'keep?'}],
    }, ids[-1])

    r = client.post(f'/api/chats/{sample_chat["id"]}/summary/reset')
    assert r.status_code == 200
    body = r.get_json()
    assert body['summary'] == {'lines': []}
    assert body['summary_up_to_msg_id'] is None
    assert body['summary_status'] == 'idle'
    with shared.get_db() as conn:
        row = conn.execute('SELECT summary_json, summary_up_to_msg_id FROM chats WHERE id=?',
                           (sample_chat['id'],)).fetchone()
    assert row['summary_json'] == '' and row['summary_up_to_msg_id'] is None


def test_cancel_endpoint_keeps_completed_batches_and_stops_the_rest(
        client, sample_chat, monkeypatch):
    """The point of the button: abandon a long backfill without losing its progress."""
    cid = sample_chat['id']
    client.put(f'/api/chats/{cid}', json={'summary_enabled': True})
    _batch_every(monkeypatch, 1)
    ids = _add_messages(client, cid, 6)
    with shared.get_db() as conn:
        conn.execute(
            "UPDATE chats SET summary_status='running', summary_status_detail='Starting…' "
            'WHERE id=?',
            (cid,),
        )
    calls = 0

    def cancel_during_third_batch(messages, cap_tokens=0, **_):
        nonlocal calls
        calls += 1
        if calls == 3:
            assert client.post(f'/api/chats/{cid}/summary/cancel').status_code == 200
        return CANNED

    monkeypatch.setattr(summaries, 'call_summarizer', cancel_during_third_batch)

    summaries._run_summary_job(cid, ids[-1], require_running=True)

    with shared.get_db() as conn:
        row = conn.execute(
            'SELECT summary_json, summary_up_to_msg_id, summary_status, '
            'summary_status_detail FROM chats WHERE id=?',
            (cid,),
        ).fetchone()
    # The batch in flight when cancel landed is discarded; the two before it are kept.
    assert calls == 3
    assert row['summary_up_to_msg_id'] == ids[1]
    assert parse_summary_json(row['summary_json'])['lines']
    # Cancelling is a normal outcome, not a failure.
    assert row['summary_status'] == 'idle'
    assert row['summary_status_detail'] == ''


def test_cancel_during_the_retry_pause_sends_no_second_request(
        client, sample_chat, monkeypatch):
    cid = sample_chat['id']
    client.put(f'/api/chats/{cid}', json={'summary_enabled': True})
    ids = _add_messages(client, cid, 2)
    with shared.get_db() as conn:
        conn.execute(
            "UPDATE chats SET summary_status='running', summary_status_detail='Starting…' "
            'WHERE id=?',
            (cid,),
        )
    calls = []

    def unreachable(messages, cap_tokens=0, **_):
        calls.append(messages)
        raise RuntimeError('connection refused')

    monkeypatch.setattr(summaries, 'call_summarizer', unreachable)
    monkeypatch.setattr(
        summaries.time, 'sleep',
        lambda seconds: client.post(f'/api/chats/{cid}/summary/cancel'),
    )

    summaries._run_summary_job(cid, ids[-1], require_running=True)

    assert len(calls) == 1
    row = _chat_row(cid)
    assert row['summary_status'] == 'idle'
    assert row['summary_status_detail'] == ''
    assert row['summary_up_to_msg_id'] is None


def test_cancel_endpoint_blocks_a_later_publish_from_the_stopped_worker(
        client, sample_chat, monkeypatch):
    """Dropping the generation token, not just the status, is what makes cancel bite."""
    cid = sample_chat['id']
    client.put(f'/api/chats/{cid}', json={'summary_enabled': True})
    ids = _add_messages(client, cid, 2)
    token = 'live-token'
    summaries._job_tokens[cid] = token
    with shared.get_db() as conn:
        conn.execute("UPDATE chats SET summary_status='running' WHERE id=?", (cid,))

    assert client.post(f'/api/chats/{cid}/summary/cancel').status_code == 200

    assert cid not in summaries._job_tokens
    with pytest.raises(summaries._SummaryPaused):
        summaries._persist_summary(
            cid, {'lines': [{'text': 'late work'}]}, ids[-1], 0,
            require_running=True, job_token=token,
        )
    with shared.get_db() as conn:
        row = conn.execute('SELECT summary_json FROM chats WHERE id=?', (cid,)).fetchone()
    assert row['summary_json'] == ''


def test_cancel_endpoint_is_idempotent_when_nothing_is_running(client, sample_chat):
    cid = sample_chat['id']
    r = client.post(f'/api/chats/{cid}/summary/cancel')
    assert r.status_code == 200
    assert r.get_json()['summary_status'] == 'idle'
    # A second call is equally harmless.
    assert client.post(f'/api/chats/{cid}/summary/cancel').status_code == 200


def test_cancel_endpoint_missing_chat(client):
    assert client.post('/api/chats/999999/summary/cancel').status_code == 404


def test_reset_endpoint_rejects_while_summary_is_running(client, sample_chat, monkeypatch):
    monkeypatch.setattr(summaries, '_spawn_job', lambda *a, **k: None)
    client.put(f'/api/chats/{sample_chat["id"]}', json={'summary_enabled': True})
    message_id = _add_messages(client, sample_chat['id'], 1)[0]
    started = client.post(
        f'/api/chats/{sample_chat["id"]}/summary/run',
        json={'up_to_msg_id': message_id},
    )
    assert started.status_code == 202

    response = client.post(f'/api/chats/{sample_chat["id"]}/summary/reset')

    assert response.status_code == 409
    assert response.get_json()['summary_status'] == 'running'


def test_reset_endpoint_missing_chat(client):
    assert client.post('/api/chats/999999/summary/reset').status_code == 404


def test_status_endpoint(client, sample_chat):
    r = client.get(f'/api/chats/{sample_chat["id"]}/summary/status')
    assert r.status_code == 200
    body = r.get_json()
    assert body['summary_status'] == 'idle'
    assert body['summary'] == {'lines': []}












# ── Chat persistence (update_chat / chat_to_dict) ───────────────────────────

def test_update_chat_can_toggle_summary_enablement(client, sample_chat):
    cid = sample_chat['id']
    r = client.put(f'/api/chats/{cid}', json={'summary_enabled': True})
    assert r.status_code == 200
    assert r.get_json()['summary_enabled'] is True


def test_update_chat_rejects_client_summary_content(client, sample_chat):
    cid = sample_chat['id']
    original = {'lines': [
        {'text': 'Server-owned memory.'},
    ]}
    _store_summary(cid, original)

    response = client.put(f'/api/chats/{cid}', json={
        'summary_json': {'lines': [
            {'text': 'Stale client memory.'},
        ]},
    })

    assert response.status_code == 400
    with shared.get_db() as conn:
        raw = conn.execute('SELECT summary_json FROM chats WHERE id=?', (cid,)).fetchone()[0]
    assert parse_summary_json(raw) == original


def test_generic_chat_patch_cannot_overwrite_interleaved_worker_publish(
        client, sample_chat, monkeypatch):
    cid = sample_chat['id']
    message_id = _add_messages(client, cid, 1)[0]
    monkeypatch.setattr(summaries, 'call_summarizer', lambda messages, cap_tokens=0, **_: CANNED)
    original_get_db = chat_routes.get_db
    interleaved = False

    class InterleavingConnection:
        def __init__(self, conn):
            self._conn = conn

        def execute(self, sql, params=()):
            nonlocal interleaved
            if not interleaved and sql.startswith('UPDATE chats SET'):
                interleaved = True
                summaries._run_summary_job(cid, message_id)
            return self._conn.execute(sql, params)

        def __getattr__(self, name):
            return getattr(self._conn, name)

    @contextmanager
    def interleaving_get_db():
        with original_get_db() as conn:
            yield InterleavingConnection(conn)

    monkeypatch.setattr(chat_routes, 'get_db', interleaving_get_db)

    response = client.put(f'/api/chats/{cid}', json={'name': 'Renamed safely'})

    assert response.status_code == 200
    assert interleaved is True
    with shared.get_db() as conn:
        row = conn.execute(
            'SELECT name, summary_json, summary_up_to_msg_id FROM chats WHERE id=?',
            (cid,),
        ).fetchone()
    assert row['name'] == 'Renamed safely'
    assert row['summary_up_to_msg_id'] == message_id
    assert 'Something happened.' in summary_to_text(parse_summary_json(row['summary_json']))


def test_update_chat_ignores_client_watermark(client, sample_chat):
    cid = sample_chat['id']
    client.put(f'/api/chats/{cid}', json={'summary_up_to_msg_id': 12345})
    with shared.get_db() as conn:
        wm = conn.execute('SELECT summary_up_to_msg_id FROM chats WHERE id=?', (cid,)).fetchone()[0]
    assert wm is None  # watermark is server-managed only


# ── Settings masking + config ───────────────────────────────────────────────

def test_summary_api_key_masked_and_not_clobbered(client):
    client.put('/api/settings', json={'summary_api_key': 'secretkey1234'})
    r = client.get('/api/settings')
    body = r.get_json()
    assert 'summary_api_key' not in body
    assert body['summary_api_key_set'] is True
    assert body['summary_api_key_masked'] and body['summary_api_key_masked'] != 'secretkey1234'
    # Echoing the masked placeholder back must not overwrite the real key.
    client.put('/api/settings', json={'summary_api_key': body['summary_api_key_masked']})
    assert get_settings().get('summary_api_key') == 'secretkey1234'
    # An explicit empty value is different from the mask and restores main-key fallback.
    cleared = client.put('/api/settings', json={'summary_api_key': ''}).get_json()
    assert get_settings().get('summary_api_key') == ''
    assert cleared['summary_api_key_set'] is False


def test_summary_llm_settings_fallback(client):
    client.put('/api/settings', json={
        'api_endpoint': 'http://main', 'api_key': 'mainkey', 'api_model': 'main-model',
    })
    # Blank summary_* -> falls back to the main connection.
    assert summaries.summary_llm_settings() == ('http://main', 'mainkey', 'main-model')
    client.put('/api/settings', json={
        'summary_api_endpoint': 'http://sum', 'summary_api_model': 'sum-model',
    })
    ep, key, model = summaries.summary_llm_settings()
    assert ep == 'http://sum' and model == 'sum-model' and key == ''


@pytest.mark.parametrize('endpoint, inherited', [
    ('', True), ('https://MAIN.test:443/other', True),
    ('http://main.test/v1', False), ('https://main.test:444', False),
    ('https://main.test.example', False), ('https://main.test:bad', False),
    ('https://user@main.test', False), ('https://other.test/v1/messages', False),
])
def test_summary_key_matches_main_origin(client, endpoint, inherited):
    client.put('/api/settings', json={
        'api_endpoint': 'https://main.test/v1', 'api_key': 'main',
        'summary_api_endpoint': endpoint,
    })
    assert summaries.summary_llm_settings()[1] == ('main' if inherited else '')
    client.put('/api/settings', json={'summary_api_key': 'dedicated'})
    assert summaries.summary_llm_settings()[1] == 'dedicated'


def test_summary_does_not_forward_credentials_or_follow_redirects(client, monkeypatch):
    client.put('/api/settings', json={
        'api_endpoint': 'https://main.test', 'api_key': 'main', 'api_model': 'model',
        'summary_api_endpoint': 'https://other.test/v1/messages',
    })

    def redirect(url, **kwargs):
        assert not kwargs['allow_redirects']
        assert 'x-api-key' not in kwargs['headers']
        assert 'Authorization' not in kwargs['headers']
        return type('Redirect', (), {'is_redirect': True})()

    monkeypatch.setattr(llm_routes.http_requests, 'post', redirect)
    monkeypatch.setattr(llm_routes.http_requests, 'get', redirect)
    with pytest.raises(RuntimeError, match="final endpoint URL"):
        summaries.call_summarizer([])
    assert client.get('/api/llm/models?profile=summary').status_code == 502


def test_config_defaults_seeded(client):
    s = get_settings()
    assert s['summary_cap_pct'] == '10'
    # A batch is an amount of text now, so there is no message count left to set.
    assert 'summary_trigger_interval' not in s
    # A batch is now one entry, so there is no second pass left to size.
    assert 'summary_compress_batch' not in s


# ── Batch sizing ────────────────────────────────────────────────────────────


def test_token_batches_close_on_the_message_that_reaches_the_target():
    assert token_batches([4, 4, 4, 4, 4, 4], 10) == [(0, 3), (3, 6)]


def test_token_batches_give_an_oversized_message_a_batch_of_its_own():
    assert token_batches([2, 50, 2, 2, 2, 2], 10) == [(0, 1), (1, 2), (2, 6)]
    assert token_batches([3100, 5000, 1500], 3200) == [(0, 1), (1, 2), (2, 3)]
    assert token_batches([50, 50], 10) == [(0, 1), (1, 2)]


def test_token_batches_fold_a_trailing_sliver_into_the_previous_batch():
    # 4 tokens left over is under half of 10: it joins the batch before it.
    assert token_batches([6, 6, 4], 10) == [(0, 3)]
    # 5 is half: enough to stand as a batch of its own.
    assert token_batches([6, 6, 5], 10) == [(0, 2), (2, 3)]


def test_token_batches_keep_a_short_run_as_one_batch():
    assert token_batches([1, 2], 10) == [(0, 2)]
    assert token_batches([], 10) == []


def test_token_batches_carry_zero_size_messages_along():
    """A turn that was all hidden reasoning measures 0 and rides with its neighbours."""
    assert token_batches([0, 0, 10, 0, 10], 10) == [(0, 3), (3, 5)]
    assert token_batches([0, 0], 10) == [(0, 2)]


@pytest.mark.parametrize('context, expected', [
    ('32768', 4000),
    ('128000', 4000),
    ('16384', 2846),
    ('8192', 1372),
    ('4', 1),
    ('0', 4000),
    ('', 4000),
    ('not-a-number', 4000),
])
def test_legacy_batch_target_reserves_space_for_reply_and_summary(context, expected):
    assert summaries._batch_target_tokens({'context_max_tokens': context}) == expected


# ── Summary cap sizing ──────────────────────────────────────────────────────


def test_unlimited_context_disables_summary_cap():
    assert summaries._cap_tokens({
        'context_max_tokens': '0',
        'summary_cap_pct': '10',
    }) == 0


@pytest.mark.parametrize(
    'pct',
    ['not-a-number', 'nan', 'inf', '-inf', float('nan'), float('inf'), 10 ** 400],
)
def test_summary_cap_defaults_malformed_or_non_finite_percent(pct):
    assert summaries._cap_tokens({
        'context_max_tokens': '1000',
        'summary_cap_pct': pct,
    }) == 100


@pytest.mark.parametrize(
    ('pct', 'expected'),
    [('0', 10), ('-5', 10), ('1', 10), ('90', 900), ('91', 900), ('1e308', 900)],
)
def test_summary_cap_clamps_percent_to_ui_bounds(pct, expected):
    assert summaries._cap_tokens({
        'context_max_tokens': '1000',
        'summary_cap_pct': pct,
    }) == expected


@pytest.mark.parametrize(
    'context_tokens',
    ['not-an-integer', 'nan', 'inf', '-inf', float('nan'), float('inf')],
)
def test_summary_cap_defaults_malformed_or_non_finite_context(context_tokens):
    assert summaries._cap_tokens({
        'context_max_tokens': context_tokens,
        'summary_cap_pct': '10',
    }) == 3276


def test_summary_cap_handles_arbitrarily_large_context_without_float_overflow():
    context_tokens = 10 ** 400
    assert summaries._cap_tokens({
        'context_max_tokens': context_tokens,
        'summary_cap_pct': '90',
    }) == context_tokens * 9 // 10


# ── Completion budget ───────────────────────────────────────────────────────


def test_completion_budget_uses_the_main_connections_response_reserve():
    """A summary run and a chat completion never overlap, so the summarizer spends the
    allowance already reserved for the main connection — headroom a reasoning model
    needs, since its thinking is billed against this same budget."""
    assert summaries._completion_budget({'sampler_max_tokens': '4096'}, 3276) == 4096


def test_completion_budget_keeps_the_cap_derived_floor():
    # A small Max response tokens must not starve a large configured summary.
    assert summaries._completion_budget({'sampler_max_tokens': '512'}, 3276) == 4095


def test_completion_budget_prefers_extra_params_max_tokens():
    # buildChatPayload merges extra_request_params *over* the samplers, so that value
    # is what the main connection actually sends.
    assert summaries._completion_budget(
        {'sampler_max_tokens': '512', 'extra_request_params': '{"max_tokens": 8000}'}, 0
    ) == 8000


@pytest.mark.parametrize('raw', ['', 'not json', '[]', '{}', '{"temperature": 0.7}'])
def test_completion_budget_falls_back_when_extra_params_carry_no_max_tokens(raw):
    assert summaries._completion_budget(
        {'sampler_max_tokens': '2048', 'extra_request_params': raw}, 0
    ) == 2048


@pytest.mark.parametrize('bad', ['0', '-1', 'lots'])
def test_completion_budget_sends_none_for_an_unusable_override(bad):
    # An unusable override still wins in the real payload, so honour it as "no bound"
    # rather than quietly substituting a limit the main connection would not send.
    assert summaries._completion_budget(
        {'sampler_max_tokens': '2048',
         'extra_request_params': '{"max_tokens": %s}' % json.dumps(bad)}, 0
    ) == 0


@pytest.mark.parametrize('raw', [None, '', 'lots'])
def test_completion_budget_defaults_without_a_saved_sampler_row(raw):
    # Samplers only reach settings once saved; SAMPLER_DEFAULTS is 512.
    assert summaries._completion_budget({'sampler_max_tokens': raw}, 0) == 512


# ── Migration ───────────────────────────────────────────────────────────────

def test_migration_idempotent_and_columns_present():
    # Fixture already ran init_db once; a second call must not error.
    schema.init_db()
    with shared.get_db() as conn:
        cols = {c[1] for c in conn.execute('PRAGMA table_info(chats)').fetchall()}
    for col in ('summary_enabled', 'summary_json', 'summary_up_to_msg_id',
                'summary_status', 'summary_status_detail'):
        assert col in cols


def test_startup_recovery_resets_running(client, sample_chat):
    cid = sample_chat['id']
    with shared.get_db() as conn:
        conn.execute(
            "UPDATE chats SET summary_status='running', summary_status_detail='stale progress' "
            'WHERE id=?',
            (cid,),
        )
    schema.init_db()  # should clear stale 'running'
    with shared.get_db() as conn:
        row = conn.execute(
            'SELECT summary_status, summary_status_detail FROM chats WHERE id=?', (cid,)
        ).fetchone()
    assert row['summary_status'] == 'idle'
    assert row['summary_status_detail'] == ''


def test_migration_22_keeps_only_the_story_entries(client, sample_chat):
    cid = sample_chat['id']
    with shared.get_db() as conn:
        conn.execute('DELETE FROM schema_migrations WHERE version=22')
        conn.execute('UPDATE chats SET summary_json=? WHERE id=?', (json.dumps({'lines': [
            {'section': 'story', 'text': 'A beat.', 'start_msg_id': 1, 'end_msg_id': 2},
            {'section': 'bonds', 'text': 'A and B: allies.'},
        ]}), cid))
    schema.init_db()
    with shared.get_db() as conn:
        stored = conn.execute('SELECT summary_json FROM chats WHERE id=?', (cid,)).fetchone()
    assert json.loads(stored['summary_json']) == {'lines': [
        {'text': 'A beat.', 'start_msg_id': 1, 'end_msg_id': 2},
    ]}
