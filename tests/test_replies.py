"""A reply is written and saved by the server, whoever is or isn't listening."""

import json
import socket
import threading
import time

import pytest

from nanook.routes import llm
from nanook.summarizer import close_incomplete_thinking

HOLD = object()
PAYLOAD = {'model': 'test-model', 'messages': [{'role': 'user', 'content': 'hi'}]}


def said(text):
    return {'choices': [{'delta': {'content': text}}]}


def thought(text):
    return {'choices': [{'delta': {'reasoning_content': text}}]}


class Upstream:
    """A model server that lets its reply out up to each HOLD, until released."""

    ok = True
    status_code = 200

    def __init__(self, chunks):
        self.chunks = chunks
        self.release = threading.Event()
        self.closed = threading.Event()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.closed.set()
        return False

    def iter_lines(self, delimiter=None):
        for chunk in self.chunks:
            if chunk is HOLD:
                assert self.release.wait(5)
            elif chunk == '[DONE]':
                yield b'data: [DONE]'
            else:
                yield f'data: {json.dumps(chunk)}'.encode()


@pytest.fixture
def model(client, monkeypatch):
    """Point the chat connection at an Upstream; returns how to script it."""
    client.put('/api/settings', json={'api_endpoint': 'http://upstream.test/v1'})

    def script(*chunks):
        upstream = Upstream(chunks)
        monkeypatch.setattr(llm.http_requests.Session, 'post', staticmethod(lambda *args, **kwargs: upstream))
        return upstream
    return script


def wait_for(condition):
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline, 'timed out'
        time.sleep(0.01)


def events(response):
    """The SSE payloads of a reply stream, parsed where they are JSON."""
    payloads = [line[6:] for line in response.get_data(as_text=True).split('\n')
                if line.startswith('data: ')]
    return [p if p == '[DONE]' else json.loads(p) for p in payloads]


def texts(client, chat):
    return [m['content'] for m in client.get(f'/api/chats/{chat["id"]}/messages').get_json()]


def test_gzip_clients_receive_live_tokens_before_the_reply_finishes(client, sample_chat, model):
    upstream = model(said('Hel'), HOLD, said('lo'), '[DONE]')
    url = f'/api/llm/chat?chat_id={sample_chat["id"]}'
    headers = {'Accept-Encoding': 'gzip'}
    try:
        started = client.post(url, json=PAYLOAD, headers=headers, buffered=False)
        followed = client.get(url, headers=headers, buffered=False)
        for response in (started, followed):
            assert response.mimetype == 'text/event-stream'
            assert 'Content-Encoding' not in response.headers
            assert response.headers['X-Accel-Buffering'] == 'no'
            chunks = iter(response.response)
            assert next(chunks) == b': following\n\n'
            assert b'Hel' in next(chunks)
            assert not upstream.closed.is_set()
    finally:
        upstream.release.set()
    for response in (started, followed):
        assert events(response)[-1]['saved']['content'] == 'Hello'


def test_a_reply_is_saved_though_the_page_never_reads_it(client, sample_chat, model):
    upstream = model(said('Hel'), HOLD, said('lo'), '[DONE]')
    # The page asks, and is gone before the first word.
    client.post(f'/api/llm/chat?chat_id={sample_chat["id"]}', json=PAYLOAD).close()
    assert texts(client, sample_chat) == []

    upstream.release.set()
    wait_for(lambda: texts(client, sample_chat) == ['Hello'])
    message = client.get(f'/api/chats/{sample_chat["id"]}/messages').get_json()[0]
    assert message['role'] == 'character'


def test_an_emoji_split_between_two_chunks_is_saved_as_one_character(client, sample_chat, model):
    # As a server that escapes its JSON sends one: "\ud83d" in a chunk, "\ude00" in the next.
    model(said('Hi \ud83d'), said('\ude00 there'), '[DONE]')
    stream = events(client.post(f'/api/llm/chat?chat_id={sample_chat["id"]}', json=PAYLOAD))
    assert stream[-1]['saved']['content'] == 'Hi \U0001f600 there'
    assert texts(client, sample_chat) == ['Hi \U0001f600 there']


def test_half_an_emoji_at_the_end_of_a_reply_does_not_stop_it_being_saved(client, sample_chat, model):
    model(said('Cut off \ud83d'), '[DONE]')
    stream = events(client.post(f'/api/llm/chat?chat_id={sample_chat["id"]}', json=PAYLOAD))
    assert stream[-1]['saved']['content'] == 'Cut off \ufffd'
    # The chat is free for its next reply.
    model(said('Next'), '[DONE]')
    assert client.post(f'/api/llm/chat?chat_id={sample_chat["id"]}', json=PAYLOAD).status_code == 200


def test_a_page_that_comes_back_reads_the_reply_from_its_first_word(client, sample_chat, model):
    upstream = model(thought('Hmm.'), said('Hel'), HOLD, said('lo'), '[DONE]')
    url = f'/api/llm/chat?chat_id={sample_chat["id"]}'
    client.post(url, json=PAYLOAD).close()
    wait_for(lambda: len(llm._replies[sample_chat['id']].events) == 2)

    rejoined = client.get(url)
    assert rejoined.status_code == 200
    assert rejoined.content_type.startswith('text/event-stream')
    assert 'X-Swipe-Of' not in rejoined.headers
    upstream.release.set()

    *chunks, done, saved = events(rejoined)
    assert chunks == [thought('Hmm.'), said('Hel'), said('lo')]
    assert done == '[DONE]'
    assert saved['saved']['content'] == '<think>Hmm.</think>Hello'
    assert saved['saved']['id'] == client.get(f'/api/chats/{sample_chat["id"]}/messages').get_json()[0]['id']


def test_a_page_that_comes_back_before_the_first_word_hears_at_once(client, sample_chat, model):
    """The headers go with the first chunk of the body, and until they arrive
    the page has no reply to draw and offers Send, which is refused."""
    upstream = model(HOLD, said('Hello'), '[DONE]')
    url = f'/api/llm/chat?chat_id={sample_chat["id"]}'
    client.post(url, json=PAYLOAD).close()

    stream = client.get(url).response
    first = []
    reader = threading.Thread(target=lambda: first.append(next(stream)), daemon=True)
    reader.start()
    reader.join(1)
    assert first == [b': following\n\n']
    upstream.release.set()
    assert b'"saved"' in b''.join(stream)


def test_the_chat_says_when_no_reply_is_running_and_when_one_just_ended(client, sample_chat, model):
    url = f'/api/llm/chat?chat_id={sample_chat["id"]}'
    assert client.get(url).status_code == 204

    model(said('Hello'), '[DONE]')
    client.post(url, json=PAYLOAD).get_data()
    # A page that loaded the chat a moment before the save has to look again.
    assert client.get(url).status_code == 205

    llm._forget(llm._replies[sample_chat['id']])
    assert client.get(url).status_code == 204


def test_one_reply_at_a_time_per_chat(client, sample_chat, model):
    upstream = model(said('Hel'), HOLD, '[DONE]')
    url = f'/api/llm/chat?chat_id={sample_chat["id"]}'
    first = client.post(url, json=PAYLOAD)

    second = client.post(url, json=PAYLOAD)
    assert second.status_code == 409
    assert 'already' in second.get_json()['error']

    upstream.release.set()
    first.get_data()
    # Once it has ended, the next one may start.
    model(said('again'), '[DONE]')
    assert client.post(url, json=PAYLOAD).status_code == 200


def test_stop_keeps_what_arrived_and_ends_the_stream(client, sample_chat, model):
    upstream = model(thought('Hmm.'), said('Hel'), HOLD, said('lo'), '[DONE]')
    url = f'/api/llm/chat?chat_id={sample_chat["id"]}'
    reading = client.post(url, json=PAYLOAD)
    wait_for(lambda: len(llm._replies[sample_chat['id']].events) == 2)

    assert client.delete(url).get_json() == {'ok': True}

    *chunks, saved = events(reading)
    assert chunks == [thought('Hmm.'), said('Hel')]
    assert saved['saved']['content'] == '<think>Hmm.</think>Hel'
    # An ending the page can tell from a dropped connection.
    assert saved['status'] == 'stopped'
    assert texts(client, sample_chat) == ['<think>Hmm.</think>Hel']

    # The model's next chunk finds nobody waiting, and the request to it is closed.
    upstream.release.set()
    assert upstream.closed.wait(5)
    assert texts(client, sample_chat) == ['<think>Hmm.</think>Hel']


@pytest.mark.parametrize('answered', [False, True])
def test_stop_before_the_first_word_closes_the_request(client, sample_chat, answered):
    """A local model reads the whole prompt first. Some servers answer with
    their headers before that and some after, and a Stop has to end both."""
    with socket.create_server(('127.0.0.1', 0)) as server:
        client.put('/api/settings', json={'api_endpoint': f'http://127.0.0.1:{server.getsockname()[1]}/v1'})
        url = f'/api/llm/chat?chat_id={sample_chat["id"]}'
        reading = client.post(url, json=PAYLOAD)
        connection, _ = server.accept()
        with connection:
            connection.settimeout(5)
            received = b''
            while not received.endswith(b'}'):
                received += connection.recv(65536)
            if answered:
                connection.sendall(b'HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n')
                time.sleep(0.1)
            client.delete(url)
            assert connection.recv(1) == b''  # Closed from Nanook's end.
        [end] = events(reading)
        assert end['status'] == 'stopped' and 'error' not in end
        assert texts(client, sample_chat) == []


def test_stop_mid_reasoning_keeps_nothing(client, sample_chat, model):
    """Reasoning is left out of every later prompt: alone it is a blank message."""
    upstream = model(thought('still weighing it up'), HOLD)
    url = f'/api/llm/chat?chat_id={sample_chat["id"]}'
    reading = client.post(url, json=PAYLOAD)
    wait_for(lambda: len(llm._replies[sample_chat['id']].events) == 1)

    client.delete(url)

    first, end = events(reading)
    assert first == thought('still weighing it up')
    assert end['status'] == 'stopped' and 'saved' not in end
    assert texts(client, sample_chat) == []
    upstream.release.set()


def test_a_reply_the_provider_gave_up_on_keeps_its_partial(client, sample_chat, model):
    model(said('Hel'), {'error': {'message': 'Provider returned error', 'code': 502}}, said('lo'))
    reading = client.post(f'/api/llm/chat?chat_id={sample_chat["id"]}', json=PAYLOAD)

    chunk, end = events(reading)
    assert chunk == said('Hel')
    assert end['saved']['content'] == 'Hel'
    assert end['status'] == 'failed' and end['error'] == 'Provider returned error'
    assert texts(client, sample_chat) == ['Hel']


def test_a_reply_that_fails_before_any_text_saves_nothing(client, sample_chat, model):
    model({'error': 'overloaded'})
    reading = client.post(f'/api/llm/chat?chat_id={sample_chat["id"]}', json=PAYLOAD)

    [end] = events(reading)
    assert end['status'] == 'failed' and end['error'] == 'overloaded' and 'saved' not in end
    assert texts(client, sample_chat) == []


def test_a_failure_nobody_heard_is_told_once_to_the_page_that_comes_back(client, sample_chat, model):
    model(said('Hel'), {'error': 'overloaded'})
    url = f'/api/llm/chat?chat_id={sample_chat["id"]}'
    # The page asks and is gone, as a phone put in a pocket is.
    client.post(url, json=PAYLOAD).close()
    wait_for(lambda: llm._replies[sample_chat['id']].done)

    told = client.get(url)
    assert told.status_code == 200
    assert told.get_json() == {'error': 'overloaded', 'cut_short': True, 'swipe_of': None}
    # Once is enough: the next page to open the chat is not told again.
    assert client.get(url).status_code == 204


def test_a_failure_is_forgotten_when_the_chat_is_asked_for_another_reply(client, sample_chat, model):
    url = f'/api/llm/chat?chat_id={sample_chat["id"]}'
    model({'error': 'overloaded'})
    client.post(url, json=PAYLOAD).get_data()
    assert llm._replies[sample_chat['id']].error == 'overloaded'

    model(said('Hello'), '[DONE]')
    client.post(url, json=PAYLOAD).get_data()
    assert client.get(url).status_code == 205


def test_a_new_swipe_is_saved_to_its_message_and_put_on_show(client, sample_chat, model):
    chat_id = sample_chat['id']
    message = client.post(f'/api/chats/{chat_id}/messages', json={
        'role': 'character', 'content': 'first take',
    }).get_json()
    upstream = model(said('second '), HOLD, said('take'), '[DONE]')
    url = f'/api/llm/chat?chat_id={chat_id}'
    client.post(f'{url}&message_id={message["id"]}', json=PAYLOAD).close()
    wait_for(lambda: len(llm._replies[chat_id].events) == 1)

    # A page that rejoins is told which message the swipe belongs to.
    rejoined = client.get(url)
    assert rejoined.headers['X-Swipe-Of'] == str(message['id'])
    upstream.release.set()
    saved = events(rejoined)[-1]['saved']

    assert saved['content'] == 'second take'
    assert saved['message_id'] == message['id']
    [row] = client.get(f'/api/chats/{chat_id}/messages').get_json()
    assert row['content'] == 'second take'
    assert [s['content'] for s in row['swipes']] == ['first take', 'second take']
    assert row['swipe_index'] == 1


def test_a_reply_keeps_the_token_count_its_api_reported(client, sample_chat, model):
    """The last chunk of a stream asked for usage has no choices, only the
    count, and that count includes the reasoning."""
    chat_id = sample_chat['id']
    usage = {'choices': [], 'usage': {'prompt_tokens': 40, 'completion_tokens': 57,
                                      'completion_tokens_details': {'reasoning_tokens': 50}}}
    model(thought('Hmm.'), said('Hello'), usage, '[DONE]')
    saved = events(client.post(f'/api/llm/chat?chat_id={chat_id}', json=PAYLOAD))[-1]['saved']
    assert saved['output_tokens'] == 57
    [row] = client.get(f'/api/chats/{chat_id}/messages').get_json()
    # One swipe the page stands the content in for, so the count rides on the message.
    assert 'swipes' not in row and row['output_tokens'] == 57

    model(said('Again'), usage | {'usage': {'completion_tokens': 9}}, '[DONE]')
    swipe = events(client.post(f'/api/llm/chat?chat_id={chat_id}&message_id={row["id"]}',
                               json=PAYLOAD))[-1]['saved']
    assert swipe['output_tokens'] == 9
    [row] = client.get(f'/api/chats/{chat_id}/messages').get_json()
    assert [s['output_tokens'] for s in row['swipes']] == [57, 9]

    # Rewritten, the text is no longer the model's, so neither is the count.
    client.put(f'/api/messages/{row["id"]}', json={'swipe_index': 1, 'content': 'Mine now'})
    [row] = client.get(f'/api/chats/{chat_id}/messages').get_json()
    assert [s['output_tokens'] for s in row['swipes']] == [57, None]


def test_a_reply_without_a_reported_count_has_none(client, sample_chat, model):
    model(said('Hello'), '[DONE]')
    saved = events(client.post(f'/api/llm/chat?chat_id={sample_chat["id"]}', json=PAYLOAD))[-1]['saved']
    [row] = client.get(f'/api/chats/{sample_chat["id"]}/messages').get_json()
    assert 'output_tokens' not in saved and 'output_tokens' not in row


def test_the_reply_has_to_name_a_chat_and_a_message_in_it(client, sample_chat, sample_character, model):
    model(said('Hello'), '[DONE]')
    assert client.post('/api/llm/chat', json=PAYLOAD).status_code == 400
    assert client.post('/api/llm/chat?chat_id=999', json=PAYLOAD).status_code == 404

    other = client.post(f'/api/characters/{sample_character["id"]}/chats', json={'name': 'Other'}).get_json()
    message = client.post(f'/api/chats/{other["id"]}/messages', json={
        'role': 'character', 'content': 'elsewhere',
    }).get_json()
    wrong_chat = client.post(
        f'/api/llm/chat?chat_id={sample_chat["id"]}&message_id={message["id"]}', json=PAYLOAD)
    assert wrong_chat.status_code == 404
    assert llm._replies == {}


def test_a_reply_to_a_chat_deleted_meanwhile_ends_without_one(client, sample_chat, model):
    upstream = model(said('Hel'), HOLD, said('lo'), '[DONE]')
    url = f'/api/llm/chat?chat_id={sample_chat["id"]}'
    reading = client.post(url, json=PAYLOAD)
    wait_for(lambda: len(llm._replies[sample_chat['id']].events) == 1)

    client.delete(f'/api/chats/{sample_chat["id"]}')
    upstream.release.set()

    error = events(reading)[-1]['error']
    assert error.startswith('The reply could not be saved')
    assert llm._replies[sample_chat['id']].done


def test_a_listener_with_nothing_to_hear_is_sent_a_comment_line(client, sample_chat, model, monkeypatch):
    """Writing is how the server finds out that a page has gone."""
    monkeypatch.setattr(llm, 'FOLLOW_IDLE_SECONDS', 0.01)
    upstream = model(HOLD, said('Hello'), '[DONE]')
    stream = client.post(f'/api/llm/chat?chat_id={sample_chat["id"]}', json=PAYLOAD).response

    assert next(stream) == b': following\n\n'
    assert next(stream) == b': waiting\n\n'
    upstream.release.set()
    assert b'"saved"' in b''.join(stream)


def test_a_block_left_open_is_closed_ahead_of_the_response():
    assert close_incomplete_thinking('<think>cut off here') == '<think>cut off here</think>'
    assert close_incomplete_thinking('Preface<thinking>cut off') == '<thinking>cut off</thinking>Preface'
    # Closed and tag-free text pass through untouched.
    assert close_incomplete_thinking('<think>r</think>body') == '<think>r</think>body'
    assert close_incomplete_thinking('reasoning</think>body') == 'reasoning</think>body'
    assert close_incomplete_thinking('plain body') == 'plain body'


def test_a_stopped_reply_closes_the_block_the_model_left_open_in_its_text(client, sample_chat, model):
    upstream = model(said('An answer. <think>second thoughts'), HOLD)
    url = f'/api/llm/chat?chat_id={sample_chat["id"]}'
    reading = client.post(url, json=PAYLOAD)
    wait_for(lambda: len(llm._replies[sample_chat['id']].events) == 1)

    client.delete(url)

    reading.get_data()
    assert texts(client, sample_chat) == ['<think>second thoughts</think>An answer.']
    upstream.release.set()


def test_the_message_sent_is_saved_with_its_reply_and_named_first(client, sample_chat, sample_persona, model):
    upstream = model(HOLD, said('Hi back'), '[DONE]')
    sent = {'content': ' Hello ', 'persona_id': sample_persona['id']}
    # Gone the moment the request is out, as a phone locked straight after Send.
    client.post(f'/api/llm/chat?chat_id={sample_chat["id"]}', json={**PAYLOAD, 'user_message': sent}).close()
    rows = client.get(f'/api/chats/{sample_chat["id"]}/messages').get_json()
    assert [(r['role'], r['content'], r['persona_id']) for r in rows] == [('user', 'Hello', sample_persona['id'])]

    following = client.get(f'/api/llm/chat?chat_id={sample_chat["id"]}')
    upstream.release.set()
    stream = events(following)
    assert stream[0] == {'sent': rows[0]}
    assert texts(client, sample_chat) == ['Hello', 'Hi back']


def test_a_deleted_speaker_cannot_send_from_a_stale_tab(client, sample_chat, sample_persona, model):
    model('[DONE]')
    client.delete(f'/api/personas/{sample_persona["id"]}')
    sent = {'content': 'Hello', 'persona_id': sample_persona['id']}
    refused = client.post(f'/api/llm/chat?chat_id={sample_chat["id"]}', json={**PAYLOAD, 'user_message': sent})
    assert refused.status_code == 404
    assert texts(client, sample_chat) == []
    assert sample_chat['id'] not in llm._replies


def test_a_message_sent_into_a_busy_chat_is_not_saved(client, sample_chat, model):
    upstream = model(HOLD, said('first'), '[DONE]')
    client.post(f'/api/llm/chat?chat_id={sample_chat["id"]}', json=PAYLOAD).close()
    refused = client.post(f'/api/llm/chat?chat_id={sample_chat["id"]}',
                          json={**PAYLOAD, 'user_message': {'content': 'too soon'}})
    assert refused.status_code == 409
    assert client.post(f'/api/llm/chat?chat_id={sample_chat["id"]}',
                       json={**PAYLOAD, 'user_message': {'content': '  '}}).status_code == 400
    upstream.release.set()
    wait_for(lambda: texts(client, sample_chat) == ['first'])


def test_a_page_showing_another_connection_sends_nothing(client, sample_chat, monkeypatch, model):
    """Its model and samplers would go to the address and key of the one in use."""
    upstream = model('[DONE]')
    asked = []
    monkeypatch.setattr(llm.http_requests.Session, 'post', staticmethod(lambda url, json, **kwargs: asked.append(json) or upstream))
    shown = client.get('/api/settings').get_json()['active_connection_id']
    url = f'/api/llm/chat?chat_id={sample_chat["id"]}'
    body = {**PAYLOAD, 'user_message': {'content': 'hi'}}

    refused = client.post(url, json={**body, 'active_connection_id': shown + 1})
    assert refused.status_code == 409
    assert 'switched on another device' in refused.get_json()['error']
    assert asked == [] and texts(client, sample_chat) == []

    client.post(url, json={**body, 'active_connection_id': shown}).close()
    wait_for(lambda: asked)
    assert 'active_connection_id' not in asked[0]


def test_a_page_showing_an_older_chat_sends_nothing(client, sample_chat, monkeypatch, model):
    """The prompt comes from the page, so the model would answer a chat without
    what another device wrote, and the answer would be saved after it."""
    upstream = model('[DONE]')
    asked = []
    monkeypatch.setattr(llm.http_requests.Session, 'post',
                        staticmethod(lambda url, json, **kwargs: asked.append(json) or upstream))
    chat_id = sample_chat['id']
    url = f'/api/llm/chat?chat_id={chat_id}'
    first, reply = (client.post(f'/api/chats/{chat_id}/messages', json={'role': role, 'content': 'hi'}).get_json()['id']
                    for role in ('user', 'character'))

    def send(*shown, **extra):
        return client.post(url, json={**PAYLOAD, 'shown_messages': shown, **extra})

    def refused(*shown):
        response = send(*shown, user_message={'content': 'too late'})
        assert response.status_code == 409
        assert 'changed on another device' in response.get_json()['error']
        assert asked == [] and 'too late' not in texts(client, sample_chat)

    refused([first, 0, None])                          # a message added
    refused([first, 0, None], [reply, 0, None], [reply + 1, 0, None])  # one deleted
    client.post(f'/api/messages/{reply}/swipes', json={'content': 'hi'})
    refused([first, 0, None], [reply, 0, None])        # another swipe on show
    edited = client.put(f'/api/messages/{first}', json={'swipe_index': 0, 'content': 'hello'}).get_json()['edited_at']
    assert edited
    refused([first, 0, None], [reply, 1, None])        # one edited

    # As it is now, it goes, and asking again for the same one is still not a new send.
    named = f'{url}&generation_id=' + 'f' * 32
    body = {**PAYLOAD, 'shown_messages': [[first, 0, edited], [reply, 1, None]], 'user_message': {'content': 'in time'}}
    client.post(named, json=body).get_data()
    assert 'shown_messages' not in asked[0]
    assert client.post(named, json=body).get_json()['status'] == 'empty'
    assert texts(client, sample_chat) == ['hello', 'hi', 'in time']


def test_the_message_sent_is_not_passed_to_the_model(client, sample_chat, monkeypatch, model):
    upstream = model('[DONE]')
    asked = {}
    monkeypatch.setattr(llm.http_requests.Session, 'post', staticmethod(lambda url, json, **kwargs: asked.update(json) or upstream))
    client.post(f'/api/llm/chat?chat_id={sample_chat["id"]}',
                json={**PAYLOAD, 'user_message': {'content': 'hi'}}).close()
    wait_for(lambda: asked)
    assert 'user_message' not in asked


def test_delayed_send_does_not_replace_a_newer_speaker(client, sample_chat, sample_persona, model):
    model(said('OK'), '[DONE]')
    chat_id = sample_chat['id']
    other = client.post('/api/personas', json={'name': 'Nell'}).get_json()
    selection = {'persona_id': other['id'], 'scene_persona_ids': [sample_persona['id']]}
    client.put(f'/api/chats/{chat_id}', json=selection)
    sent = {'content': 'Hi', 'persona_id': sample_persona['id']}
    reply = client.post(f'/api/llm/chat?chat_id={chat_id}', json={**PAYLOAD, 'user_message': sent}, buffered=True)
    assert reply.status_code == 200
    assert client.get(f'/api/chats/{chat_id}/messages').get_json()[0]['persona_id'] == sample_persona['id']
    chats = client.get(f'/api/characters/{sample_chat["character_id"]}/chats').get_json()
    assert chats[0]['persona_id'] == other['id']
    assert chats[0]['scene_persona_ids'] == [sample_persona['id']]


def test_generation_rejoins_without_reposting_or_replaying_old_chunks(client, sample_chat, model):
    upstream = model(thought('Hmm'), said('Hel'), HOLD, said('lo'), '[DONE]')
    chat_id = sample_chat['id']
    generation = 'a' * 32
    url = f'/api/llm/chat?chat_id={chat_id}&generation_id={generation}'
    send = {**PAYLOAD, 'user_message': {'content': 'hi'}}
    client.post(url, json=send).close()
    wait_for(lambda: len(llm._replies[chat_id].events) == 3)
    assert client.get(url + '&status=1').get_json()['status'] == 'running'
    # Retry the same submission while still running.
    duplicate = client.post(url, json=send)
    assert duplicate.headers['X-Generation-Id'] == generation
    duplicate.close()
    reader = client.get(url)
    stream = iter(reader.response)
    assert next(stream) == b': following\n\n'
    snapshot = json.loads(next(stream)[6:])
    assert snapshot['reasoning'] == 'Hmm' and snapshot['content'] == 'Hel'
    assert snapshot['sent']['content'] == 'hi'
    upstream.release.set()
    tail, done, end = events(reader)
    assert tail == said('lo') and done == '[DONE]'
    assert end['status'] == 'completed' and end['generation_id'] == generation
    llm._forget(llm._replies[chat_id])
    status = client.get(url).get_json()
    assert status['saved_id'] == end['saved']['id']
    assert status['sent_id'] == snapshot['sent']['id']
    assert client.post(url, json=send).get_json() == status
    assert texts(client, sample_chat) == ['hi', '<think>Hmm</think>Hello']


def test_old_generation_cannot_stop_or_claim_a_new_swipe(client, sample_chat, model):
    chat_id = sample_chat['id']
    url = f'/api/llm/chat?chat_id={chat_id}&generation_id='
    old, new = url + 'a' * 32, url + 'b' * 32
    model(said('original'), '[DONE]')
    msg = events(client.post(old, json=PAYLOAD))[-1]['saved']
    upstream = model(said('again'), HOLD, '[DONE]')
    reading = client.post(new + f'&message_id={msg["id"]}', json=PAYLOAD)
    client.delete(old)
    assert client.get(old).get_json()['saved_id'] == msg['id']
    assert client.get(new + '&status=1').get_json()['status'] == 'running'
    upstream.release.set()
    end = events(reading)[-1]
    outcome = client.get(new).get_json()
    assert outcome['swipe_of'] == msg['id']
    assert outcome['saved_id'] == end['saved']['id']
    assert outcome['status'] == 'completed'


def test_restart_keeps_the_turn_and_reports_the_interrupted_generation(client, sample_chat, model):
    from nanook import schema
    chat_id = sample_chat['id']
    url = f'/api/llm/chat?chat_id={chat_id}'
    named = url + '&generation_id=' + 'c' * 32
    upstream = model(HOLD, said('stale'), '[DONE]')
    reading = client.post(named, json={**PAYLOAD, 'user_message': {'content': 'hi'}})
    llm._replies.clear()
    schema.init_db()
    assert client.get(named).get_json()['status'] == 'interrupted'
    assert 'restarted' in client.get(url).get_json()['error']
    assert client.get(url).status_code == 204
    upstream.release.set()
    reading.get_data()
    assert texts(client, sample_chat) == ['hi']
    assert client.get(named).get_json()['status'] == 'interrupted'


def test_empty_reply_has_an_explicit_ending(client, sample_chat, model):
    model('[DONE]')
    url = f'/api/llm/chat?chat_id={sample_chat["id"]}&generation_id=' + 'd' * 32
    done, end = events(client.post(url, json=PAYLOAD))
    assert done == '[DONE]' and end['status'] == 'empty'
    assert client.get(url).get_json()['status'] == 'empty'


def test_failed_swipe_keeps_a_durable_result_without_copying_private_text(client, sample_chat, model):
    from nanook.shared import get_db
    chat_id = sample_chat['id']
    message = client.post(f'/api/chats/{chat_id}/messages', json={
        'role': 'character', 'content': 'original',
    }).get_json()
    model(said('partial'), {'error': 'private detail'})
    url = f'/api/llm/chat?chat_id={chat_id}&generation_id=' + 'e' * 32
    end = events(client.post(url + f'&message_id={message["id"]}', json=PAYLOAD))[-1]
    assert end['status'] == 'failed'
    assert client.get(url).get_json()['error'] == 'private detail'
    llm._forget(llm._replies[chat_id])
    result = client.get(url).get_json()
    assert result['status'] == 'failed' and result['saved_id'] == end['saved']['id']
    assert 'private detail' not in result['error']
    client.delete(f'/api/chats/{chat_id}')
    with get_db() as conn:
        assert not conn.execute('SELECT * FROM reply_generations').fetchall()
