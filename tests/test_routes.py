"""Tests for backend API routes."""

import gzip
import json
import os
import re
from contextlib import contextmanager
from io import BytesIO

import pytest

from nanook import shared
from nanook import defaults
from nanook import schema
from nanook.build_info import BuildInfo
import nanook.routes.llm as llm_module
from nanook.routes import chats as chats_module, messages as messages_module, settings as settings_module
from nanook.png_utils import make_minimal_png

from .helpers import bundled_prompt_titles

COMMIT = '0123456789abcdef0123456789abcdef01234567'


class TestSettings:
    def test_read_default_settings(self, client):
        r = client.get('/api/settings')
        assert r.status_code == 200
        data = r.get_json()
        # Fresh DB has no settings except defaults
        assert isinstance(data, dict)

    def test_write_and_read_settings(self, client):
        r = client.put('/api/settings', json={'api_endpoint': 'http://localhost:8080/v1'})
        assert r.status_code == 200
        data = r.get_json()
        assert data['api_endpoint'] == 'http://localhost:8080/v1'

    def test_sampler_settings_persist(self, client):
        client.put('/api/settings', json={
            'sampler_temperature': '0.7',
            'sampler_top_p': '0.9',
            'sampler_max_tokens': '1024',
        })
        r = client.get('/api/settings')
        data = r.get_json()
        assert data['sampler_temperature'] == '0.7'
        assert data['sampler_top_p'] == '0.9'
        assert data['sampler_max_tokens'] == '1024'

    def test_api_key_is_masked(self, client):
        client.put('/api/settings', json={'api_key': 'sk-test-secret-key-12345'})
        r = client.get('/api/settings')
        data = r.get_json()
        assert data['api_key_set'] is True
        assert data['api_key_masked'] == 'sk-…2345'
        # Raw key should not be in response
        assert 'sk-test-secret-key-12345' not in str(data)

    def test_api_key_can_be_explicitly_cleared(self, client):
        client.put('/api/settings', json={'api_key': 'sk-test-secret-key-12345'})
        cleared = client.put('/api/settings', json={'api_key': ''})
        assert cleared.status_code == 200
        assert cleared.get_json()['api_key_set'] is False
        assert settings_module.get_settings()['api_key'] == ''

    def test_send_thinking_setting_is_rejected(self, client):
        """Thinking is never sent back in context — the toggle is gone, and the
        key is no longer writable."""
        client.put('/api/settings', json={'send_thinking': '1'})
        assert 'send_thinking' not in client.get('/api/settings').get_json()

    def test_context_token_default_and_write(self, client):
        r = client.get('/api/settings')
        assert r.get_json()['context_max_tokens'] == '32768'
        client.put('/api/settings', json={'context_max_tokens': '8192'})
        r = client.get('/api/settings')
        assert r.get_json()['context_max_tokens'] == '8192'

    def test_context_token_meter_defaults_hidden_and_persists(self, client):
        r = client.get('/api/settings')
        assert r.get_json()['show_context_token_meter'] == '0'
        client.put('/api/settings', json={'show_context_token_meter': '1'})
        r = client.get('/api/settings')
        assert r.get_json()['show_context_token_meter'] == '1'

    def test_use_character_prompts_defaults_off_and_persists(self, client):
        r = client.get('/api/settings')
        assert r.get_json()['use_character_prompts'] == '0'
        client.put('/api/settings', json={'use_character_prompts': '1'})
        r = client.get('/api/settings')
        assert r.get_json()['use_character_prompts'] == '1'

    def test_setup_is_owed_by_a_fresh_install_until_it_is_done(self, client):
        # The fixture's database is created new for each test.
        assert client.get('/api/settings').get_json()['setup_pending'] == '1'
        client.put('/api/settings', json={'setup_pending': '0'})
        assert client.get('/api/settings').get_json()['setup_pending'] == '0'
        schema.init_db()
        assert client.get('/api/settings').get_json()['setup_pending'] == '0'

    def test_an_existing_install_is_not_sent_through_setup(self, client):
        # A database from before the setup existed has no row for it.
        with shared.get_db() as conn:
            conn.execute("DELETE FROM settings WHERE key='setup_pending'")
        schema.init_db()
        assert client.get('/api/settings').get_json()['setup_pending'] == '0'

    def test_retired_gallery_setting_is_rejected(self, client):
        client.put('/api/settings', json={'show_gallery_button': '0'})
        r = client.get('/api/settings')
        assert 'show_gallery_button' not in r.get_json()

    def test_context_token_zero_means_no_cap(self, client):
        # 0 is a valid value meaning "no cap" — round-trip preserves the literal "0"
        # so the frontend's `"0" || default` truthy-string check still picks it up.
        client.put('/api/settings', json={'context_max_tokens': '0'})
        r = client.get('/api/settings')
        assert r.get_json()['context_max_tokens'] == '0'

    def test_numeric_zero_setting_persists_as_zero(self, client):
        client.put('/api/settings', json={'context_max_tokens': 0})
        r = client.get('/api/settings')
        assert r.get_json()['context_max_tokens'] == '0'


class TestSystemPrompts:
    def test_list_includes_the_bundled_presets(self, client):
        defaults.seed_default_prompts()

        r = client.get('/api/system-prompts')
        assert r.status_code == 200
        prompts = r.get_json()
        names = {p['name'] for p in prompts}
        assert set(bundled_prompt_titles()) <= names

        house = next(p for p in prompts if defaults.STANDARD_NANOBEAR_RE.match(p['name']))
        # Two boxes of plain text: Nanook places the card and the memory itself.
        assert house['content'].strip()
        assert '{{description}}' not in house['content']
        assert '<system_instructions' not in house['content']

    def test_list_groups_editions_by_name_newest_first(self, client):
        # Inserted deliberately out of order, the way an upgrade lands them:
        # the seeder appends new editions after every existing row.
        for name in ('NanoBear v2.1', 'NanoBear Author v2.1', 'NanoBear v2.10',
                     'NanoBear Author v2.2', 'NanoBear v2.2', 'NanoBear', 'Mine'):
            assert client.post(
                '/api/system-prompts', json={'name': name, 'content': 'x'},
            ).status_code == 201

        listed = [p['name'] for p in client.get('/api/system-prompts').get_json()]
        # Names group alphabetically without their versions; inside a group the
        # version descends, "v2.10" above "v2.2", and no version comes last.
        assert listed == [
            'Mine',
            'NanoBear v2.10', 'NanoBear v2.2', 'NanoBear v2.1', 'NanoBear',
            'NanoBear Author v2.2', 'NanoBear Author v2.1',
        ]

    def test_create_prompt(self, client):
        r = client.post('/api/system-prompts', json={
            'name': 'Custom RP',
            'content': 'You are {{char}}.',
            'post_history_content': '((OOC: Keep it moving.))',
        })
        assert r.status_code == 201
        data = r.get_json()
        assert data['name'] == 'Custom RP'
        assert data['content'] == 'You are {{char}}.'
        assert data['post_history_content'] == '((OOC: Keep it moving.))'
        assert 'id' in data

    def test_update_prompt(self, client):
        defaults.seed_default_prompts()
        prompts = client.get('/api/system-prompts').get_json()
        pid = prompts[0]['id']
        r = client.put(f'/api/system-prompts/{pid}', json={
            'content': 'Updated content.',
            'post_history_content': 'Updated post history.',
        })
        assert r.status_code == 200
        body = r.get_json()
        assert body['content'] == 'Updated content.'
        assert body['post_history_content'] == 'Updated post history.'

    def test_delete_prompt(self, client):
        # Create then delete
        created = client.post('/api/system-prompts', json={'name': 'Temp'}).get_json()
        r = client.delete(f'/api/system-prompts/{created["id"]}')
        assert r.status_code == 200
        assert r.get_json()['success'] is True

    def test_deleting_the_active_prompt_clears_the_selection(self, client):
        created = client.post('/api/system-prompts', json={'name': 'Temp'}).get_json()
        client.put('/api/settings', json={'active_system_prompt': str(created['id'])})
        client.delete(f'/api/system-prompts/{created["id"]}')
        assert client.get('/api/settings').get_json()['active_system_prompt'] == ''

    def test_delete_prompt_404(self, client):
        r = client.delete('/api/system-prompts/99999')
        assert r.status_code == 404
        assert r.get_json()['error'] == 'System prompt not found'

    def test_create_prompt_missing_name(self, client):
        r = client.post('/api/system-prompts', json={'content': 'No name'})
        assert r.status_code == 400

    def test_create_prompt_duplicate_name(self, client):
        client.post('/api/system-prompts', json={'name': 'Twice'})
        r = client.post('/api/system-prompts', json={'name': 'Twice'})
        assert r.status_code == 409
        assert 'already exists' in r.get_json()['error']

    def test_rename_prompt_onto_existing_name(self, client):
        client.post('/api/system-prompts', json={'name': 'Taken'})
        other = client.post('/api/system-prompts', json={'name': 'Free'}).get_json()
        r = client.put(f'/api/system-prompts/{other["id"]}', json={'name': 'Taken'})
        assert r.status_code == 409
        # Saving a prompt without changing its name is not a clash with itself.
        same = client.put(f'/api/system-prompts/{other["id"]}',
                          json={'name': 'Free', 'content': 'edited'})
        assert same.status_code == 200
        assert same.get_json()['content'] == 'edited'

    def test_export_prompt_round_trips_through_import(self, client):
        created = client.post('/api/system-prompts', json={
            'name': 'Roundtrip v1.4',
            'content': 'You are {{char}}. End.',
            'post_history_content': '((OOC: End with motion.))',
            'type': 'story',
        }).get_json()

        # Export
        r = client.get(f'/api/system-prompts/{created["id"]}/export')
        assert r.status_code == 200
        assert r.headers['Content-Type'].startswith('application/json')
        assert 'attachment' in r.headers['Content-Disposition']
        body = json.loads(r.data.decode('utf-8'))
        assert 'filename="Roundtrip v1.4.json"' in r.headers['Content-Disposition']
        assert body == {
            'content': 'You are {{char}}. End.',
            'post_history_content': '((OOC: End with motion.))',
            'type': 'story',
        }

        # Re-importing a name already taken is a duplicate.
        exported = r.data
        r = client.post(
            '/api/system-prompts/import',
            data={'file': (BytesIO(exported), 'Roundtrip v1.4.json')},
            content_type='multipart/form-data',
        )
        assert r.status_code == 409
        assert 'already exists' in r.get_json()['error']

        # The next version of it is a name that is free, and sits beside it.
        r = client.post(
            '/api/system-prompts/import',
            data={'file': (BytesIO(exported), 'Roundtrip v1.5.json')},
            content_type='multipart/form-data',
        )
        assert r.status_code == 201
        imported = r.get_json()
        assert imported['name'] == 'Roundtrip v1.5'
        assert imported['content'] == 'You are {{char}}. End.'
        assert imported['post_history_content'] == '((OOC: End with motion.))'
        assert imported['type'] == 'story'
        assert imported['id'] != created['id']

    @pytest.mark.parametrize('name, filename', [
        ('NanoBear v2.1', 'NanoBear v2.1.json'),
        ('Mine', 'Mine.json'),
        ("Matt's (dark) v4.0.1", "Matt's (dark) v4.0.1.json"),
        ('RP: "dark" v1.0', 'RP dark v1.0.json'),
    ])
    def test_export_filename_is_the_name(self, client, name, filename):
        # Import reads the name back off the filename.
        created = client.post('/api/system-prompts', json={'name': name}).get_json()
        r = client.get(f'/api/system-prompts/{created["id"]}/export')
        assert f'filename="{filename}"' in r.headers['Content-Disposition']

    def test_prompt_text_must_be_a_string(self, client):
        r = client.post('/api/system-prompts', json={'name': 'Bad', 'content': 5})
        assert r.status_code == 400
        created = client.post('/api/system-prompts', json={'name': 'BadUpdate'}).get_json()
        r = client.put(f'/api/system-prompts/{created["id"]}',
                       json={'post_history_content': ['x']})
        assert r.status_code == 400
        r = client.post(
            '/api/system-prompts/import',
            data={'file': (BytesIO(b'{"name":"BadImport","content":5}'), 'bad.json')},
            content_type='multipart/form-data',
        )
        assert r.status_code == 400

    def test_prompt_type_changes_alone_and_has_to_exist(self, client):
        created = client.post('/api/system-prompts', json={'name': 'Mine', 'content': 'Words'}).get_json()
        assert created['type'] == 'roleplay'
        url = f'/api/system-prompts/{created["id"]}'
        changed = client.put(url, json={'type': 'story'}).get_json()
        assert (changed['type'], changed['content']) == ('story', 'Words')
        assert client.put(url, json={'type': 'novel'}).status_code == 400
        assert client.put(url, json={'content': 'New words'}).get_json()['type'] == 'story'

    def test_import_prompt_rejects_non_json(self, client):
        r = client.post(
            '/api/system-prompts/import',
            data={'file': (BytesIO(b'not json at all'), 'bad.json')},
            content_type='multipart/form-data',
        )
        assert r.status_code == 400

    @pytest.mark.parametrize('filename, name', [
        ('Night v4.1.json', 'Night v4.1'),
        ('Night v4.1.JSON', 'Night v4.1'),
        ('Night v4.json', 'Night v4'),
        ('Night.json', 'Night'),
    ])
    def test_import_names_the_prompt_by_its_filename(self, client, filename, name):
        r = client.post(
            '/api/system-prompts/import',
            data={'file': (BytesIO(b'{"name":"Inside v9.9","content":"hi"}'), filename)},
            content_type='multipart/form-data',
        )
        assert r.status_code == 201
        body = r.get_json()
        assert body['name'] == name
        assert body['post_history_content'] == ''

    def test_import_refuses_a_file_with_no_name(self, client):
        r = client.post(
            '/api/system-prompts/import',
            data={'file': (BytesIO(b'{"content":"hi"}'), '.json')},
            content_type='multipart/form-data',
        )
        assert r.status_code == 400

    def test_import_prompt_accepts_system_only_json(self, client):
        r = client.post(
            '/api/system-prompts/import',
            data={'file': (BytesIO(b'{"content":"system only"}'), 'Legacy.json')},
            content_type='multipart/form-data',
        )
        assert r.status_code == 201
        body = r.get_json()
        assert body['name'] == 'Legacy'
        assert body['content'] == 'system only'
        assert body['post_history_content'] == ''
        assert body['type'] == 'roleplay'

    def test_import_turns_a_template_from_the_old_editor_into_plain_text(self, client):
        """A file exported before the fixed layout still imports, as its words."""
        template = {
            'name': 'Old',
            'content': (
                '<system_instructions status="enabled">\nPlay {{char}}.\n</system_instructions>\n\n'
                '<character>\n{{description}}\n\n'
                '{{#personality}}[Character Personality]\n{{personality}}{{/personality}}\n</character>'
            ),
            'post_history_content': (
                '<post_history_instructions status="enabled">\nKeep it short.\n'
                '</post_history_instructions>'
            ),
        }
        r = client.post(
            '/api/system-prompts/import',
            data={'file': (BytesIO(json.dumps(template).encode()), 'old.json')},
            content_type='multipart/form-data',
        )
        assert r.status_code == 201
        body = r.get_json()
        assert body['content'] == 'Play {{char}}.'
        assert body['post_history_content'] == 'Keep it short.'

    def test_export_missing_prompt_returns_404(self, client):
        r = client.get('/api/system-prompts/99999/export')
        assert r.status_code == 404


class TestMessages:
    @pytest.mark.parametrize('route, module', [
        ('messages', messages_module),
        ('export', chats_module),
    ])
    @pytest.mark.parametrize('change', ['delete', 'select'])
    def test_history_reads_messages_and_swipes_in_one_snapshot(
        self, client, sample_chat, monkeypatch, route, module, change,
    ):
        url = f'/api/chats/{sample_chat["id"]}'
        message = client.post(f'{url}/messages', json={
            'role': 'character', 'content': 'First reply',
        }).get_json()
        msg_id = message['id']
        alt = client.post(f'/api/messages/{msg_id}/swipes', json={
            'content': 'Alternate reply',
        }).get_json()

        changed = False

        def change_after_read(sql):
            nonlocal changed
            if changed or 'FROM message_swipes s' not in sql:
                return
            # A second connection commits after the reader loaded the messages.
            with shared.get_db() as writer:
                if change == 'delete':
                    writer.execute('DELETE FROM messages WHERE id=?', (msg_id,))
                else:
                    writer.execute('UPDATE message_swipes SET selected=0 WHERE message_id=?', (msg_id,))
                    writer.execute('UPDATE message_swipes SET selected=1 WHERE message_id=? AND id!=?',
                                   (msg_id, alt['id']))
            changed = True

        @contextmanager
        def traced_db():
            with shared.get_db() as conn:
                conn.set_trace_callback(change_after_read)
                yield conn

        with monkeypatch.context() as patch:
            patch.setattr(module, 'get_db', traced_db)
            response = client.get(f'{url}/{route}')
        assert changed
        assert response.status_code == 200
        if route == 'messages':
            [reply] = response.get_json()
            assert (reply['content'], reply['swipe_index']) == ('Alternate reply', 1)
        else:
            _, reply = map(json.loads, response.get_data(as_text=True).splitlines())
            assert (reply['mes'], reply['swipe_id']) == ('Alternate reply', 1)
        after = client.get(f'{url}/messages').get_json()
        assert [r['content'] for r in after] == ([] if change == 'delete' else ['First reply'])

    def test_only_large_history_reads_use_gzip(self, client, sample_chat):
        url = f'/api/chats/{sample_chat["id"]}/messages'
        headers = {'Accept-Encoding': 'br, gzip'}
        client.post(url, json={'role': 'user', 'content': 'a' * 1000})
        assert 'Content-Encoding' not in client.get(url, headers=headers).headers
        posted = client.post(url, headers=headers, json={
            'role': 'character', 'content': 'Hello 世界! ' * 600,
        })
        assert posted.status_code == 201
        assert 'Content-Encoding' not in posted.headers

        plain = client.get(url)
        zipped = client.get(url, headers=headers)
        assert 'Accept-Encoding' in plain.vary and 'Accept-Encoding' in zipped.vary
        assert zipped.headers['Content-Encoding'] == 'gzip'
        assert zipped.mimetype == plain.mimetype == 'application/json'
        assert zipped.content_length == len(zipped.data) < len(plain.data)
        assert gzip.decompress(zipped.data) == plain.data
        for value in ('identity', 'br', 'gzip;q=0, *;q=1', 'gzip;q=0.5, identity;q=1'):
            response = client.get(url, headers={'Accept-Encoding': value})
            assert 'Content-Encoding' not in response.headers
            assert response.data == plain.data

    def test_add_message_creates_swipe(self, client, sample_chat):
        chat_id = sample_chat['id']
        r = client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'user',
            'content': 'Hello!',
        })
        assert r.status_code == 201
        msg = r.get_json()
        assert msg['role'] == 'user'
        assert msg['content'] == 'Hello!'
        with shared.get_db() as conn:
            swipes = conn.execute(
                'SELECT content FROM message_swipes WHERE message_id=?', (msg['id'],)
            ).fetchall()
        assert [s['content'] for s in swipes] == ['Hello!']

    def test_a_lone_copy_of_the_content_is_not_sent_as_swipes(self, client, sample_chat):
        """Every message has a first swipe holding its own text. Sent along, it
        doubled the size of a chat, so `swipes` appears only once it says more
        than `content` does: a second swipe, or an edit."""
        chat_id = sample_chat['id']
        plain = client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'user', 'content': 'Never touched',
        }).get_json()
        swiped = client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'character', 'content': 'First take',
        }).get_json()
        edited = client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'user', 'content': 'Typo',
        }).get_json()
        assert 'swipes' not in plain and 'swipes' not in swiped

        client.post(f'/api/messages/{swiped["id"]}/swipes', json={'content': 'Second take'})
        client.put(f'/api/messages/{edited["id"]}', json={
            'content': 'Fixed', 'swipe_index': 0,
        })

        listed = {m['id']: m for m in client.get(f'/api/chats/{chat_id}/messages').get_json()}
        assert 'swipes' not in listed[plain['id']]
        assert [s['content'] for s in listed[swiped['id']]['swipes']] == ['First take', 'Second take']
        # One swipe still, but it carries the edit mark the page shows.
        assert [s['content'] for s in listed[edited['id']]['swipes']] == ['Fixed']
        assert listed[edited['id']]['swipes'][0]['edited_at'] is not None

    def test_user_message_names_its_persona(self, client, sample_chat, sample_persona):
        chat_id = sample_chat['id']
        r = client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'user',
            'content': 'Hello!',
            'persona_id': sample_persona['id'],
        })
        assert r.status_code == 201
        created = r.get_json()
        assert created['persona_name'] == 'TestUser'

        listed = client.get(f'/api/chats/{chat_id}/messages').get_json()
        assert listed[0]['persona_name'] == 'TestUser'
        assert listed[0]['content'] == 'Hello!'

    def test_list_messages_ordered(self, client, sample_chat):
        chat_id = sample_chat['id']
        first = client.post(f'/api/chats/{chat_id}/messages', json={'role': 'user', 'content': 'First'}).get_json()
        second = client.post(f'/api/chats/{chat_id}/messages', json={'role': 'character', 'content': 'Second'}).get_json()
        with shared.get_db() as conn:
            conn.execute(
                'UPDATE messages SET created_at=? WHERE id IN (?, ?)',
                ('2026-05-15 12:00:00', first['id'], second['id'])
            )
        r = client.get(f'/api/chats/{chat_id}/messages')
        msgs = r.get_json()
        assert len(msgs) == 2
        assert msgs[0]['content'] == 'First'
        assert msgs[1]['content'] == 'Second'

    def test_list_many_messages_with_swipes(self, client, sample_chat):
        chat_id = sample_chat['id']
        with shared.get_db() as conn:
            for i in range(1200):
                cur = conn.execute(
                    'INSERT INTO messages (chat_id, role) VALUES (?, ?)',
                    (chat_id, 'user' if i % 2 == 0 else 'character')
                )
                conn.execute(
                    'INSERT INTO message_swipes (message_id, content, selected) VALUES (?, ?, 1)',
                    (cur.lastrowid, f'Message {i}')
                )

        r = client.get(f'/api/chats/{chat_id}/messages')
        assert r.status_code == 200
        msgs = r.get_json()
        assert len(msgs) == 1200
        assert msgs[0]['content'] == 'Message 0'
        assert msgs[-1]['content'] == 'Message 1199'
        assert not any('swipes' in m for m in msgs)

    def test_add_swipe(self, client, sample_chat):
        chat_id = sample_chat['id']
        msg = client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'character', 'content': 'Original',
        }).get_json()
        r = client.post(f'/api/messages/{msg["id"]}/swipes', json={
            'content': 'Alternative response',
        })
        assert r.status_code == 201
        swipe = r.get_json()
        assert swipe['content'] == 'Alternative response'

    def test_update_message(self, client, sample_chat):
        chat_id = sample_chat['id']
        msg = client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'user', 'content': 'Original text',
        }).get_json()
        r = client.put(f'/api/messages/{msg["id"]}', json={
            'content': 'Edited text', 'swipe_index': 0,
        })
        assert r.status_code == 200
        assert r.get_json()['success'] is True
        listed = client.get(f'/api/chats/{chat_id}/messages').get_json()
        assert listed[0]['content'] == 'Edited text'

    def test_an_edit_rewrites_the_swipe_it_names(self, client, sample_chat):
        chat_id = sample_chat['id']
        msg = client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'character', 'content': 'First take',
        }).get_json()
        client.post(f'/api/messages/{msg["id"]}/swipes', json={'content': 'Second take'})

        r = client.put(f'/api/messages/{msg["id"]}', json={
            'content': 'Second take (edited)', 'swipe_index': 1,
        })
        assert r.status_code == 200

        listed = client.get(f'/api/chats/{chat_id}/messages').get_json()
        edited = next(m for m in listed if m['id'] == msg['id'])
        assert edited['content'] == 'Second take (edited)'
        swipe_texts = [s['content'] for s in edited['swipes']]
        assert swipe_texts == ['First take', 'Second take (edited)']

    def test_edit_rewrites_only_the_swipe_being_edited(self, client, sample_chat):
        """Two swipes can hold the same text — a regenerate that repeats itself.

        Matching on content rewrote both, so the original was unrecoverable from
        either slot. The index names which one the user was actually looking at.
        """
        chat_id = sample_chat['id']
        msg = client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'character', 'content': 'Same take',
        }).get_json()
        client.post(f'/api/messages/{msg["id"]}/swipes', json={'content': 'Other take'})
        # The model regenerates and returns the first reply verbatim.
        client.post(f'/api/messages/{msg["id"]}/swipes', json={'content': 'Same take'})

        r = client.put(f'/api/messages/{msg["id"]}', json={
            'content': 'Edited', 'swipe_index': 2,
        })
        assert r.status_code == 200

        listed = client.get(f'/api/chats/{chat_id}/messages').get_json()
        edited = next(m for m in listed if m['id'] == msg['id'])
        assert [s['content'] for s in edited['swipes']] == [
            'Same take', 'Other take', 'Edited',
        ]

    def test_an_edit_that_names_no_swipe_is_refused(self, client, sample_chat):
        """With no index it could only land on the swipe on show, which is not
        always the one the page had up. A page loaded before selection went by
        index pages through swipes by sending their text alone, and reading
        that as an edit would overwrite one swipe with another's text."""
        chat_id = sample_chat['id']
        msg = client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'character', 'content': 'First take',
        }).get_json()
        client.post(f'/api/messages/{msg["id"]}/swipes', json={'content': 'Second take'})

        absent = client.put(f'/api/messages/{msg["id"]}', json={'content': 'First take'})
        assert absent.status_code == 400
        assert 'swipe_index' in absent.get_json()['error']
        beyond = client.put(f'/api/messages/{msg["id"]}', json={
            'content': 'Edited', 'swipe_index': 99,
        })
        assert beyond.status_code == 404

        listed = client.get(f'/api/chats/{chat_id}/messages').get_json()
        untouched = next(m for m in listed if m['id'] == msg['id'])
        assert untouched['content'] == 'Second take'
        assert [s['content'] for s in untouched['swipes']] == ['First take', 'Second take']
        assert untouched['swipe_index'] == 1

    def test_edit_marks_only_the_swipe_whose_text_changed(self, client, sample_chat):
        chat_id = sample_chat['id']
        msg = client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'character', 'content': 'First take',
        }).get_json()
        client.post(f'/api/messages/{msg["id"]}/swipes', json={'content': 'Second take'})

        client.put(f'/api/messages/{msg["id"]}', json={
            'content': 'Second take, reworded', 'swipe_index': 1,
        })

        listed = client.get(f'/api/chats/{chat_id}/messages').get_json()
        swipes = next(m for m in listed if m['id'] == msg['id'])['swipes']
        assert swipes[0]['edited_at'] is None
        assert swipes[1]['edited_at'] is not None

    def test_saving_an_edit_without_changing_the_text_does_not_mark_it(self, client, sample_chat):
        chat_id = sample_chat['id']
        msg = client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'user', 'content': 'Same text',
        }).get_json()

        client.put(f'/api/messages/{msg["id"]}', json={
            'content': 'Same text', 'swipe_index': 0,
        })

        listed = client.get(f'/api/chats/{chat_id}/messages').get_json()
        # Unmarked, the lone swipe is still a plain copy and is not sent at all.
        assert 'swipes' not in next(m for m in listed if m['id'] == msg['id'])

    def test_picking_a_swipe_does_not_mark_it_edited(self, client, sample_chat):
        chat_id = sample_chat['id']
        msg = client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'character', 'content': 'First take',
        }).get_json()
        client.post(f'/api/messages/{msg["id"]}/swipes', json={'content': 'Second take'})

        assert client.put(f'/api/messages/{msg["id"]}', json={'swipe_index': 0}).status_code == 200

        listed = client.get(f'/api/chats/{chat_id}/messages').get_json()
        swipes = next(m for m in listed if m['id'] == msg['id'])['swipes']
        assert [s['edited_at'] for s in swipes] == [None, None]

    def test_picking_a_swipe_shows_it_and_leaves_the_others_alone(self, client, sample_chat):
        chat_id = sample_chat['id']
        msg = client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'character', 'content': 'First take',
        }).get_json()
        client.post(f'/api/messages/{msg["id"]}/swipes', json={'content': 'Second take'})

        def shown():
            listed = client.get(f'/api/chats/{chat_id}/messages').get_json()
            return next(m for m in listed if m['id'] == msg['id'])

        # A new swipe is the one on show.
        assert (shown()['content'], shown()['swipe_index']) == ('Second take', 1)

        r = client.put(f'/api/messages/{msg["id"]}', json={'swipe_index': 0})
        assert r.status_code == 200
        assert (shown()['content'], shown()['swipe_index']) == ('First take', 0)
        assert [s['content'] for s in shown()['swipes']] == ['First take', 'Second take']

        assert client.put(f'/api/messages/{msg["id"]}', json={'swipe_index': 2}).status_code == 404
        assert (shown()['content'], shown()['swipe_index']) == ('First take', 0)

    def test_the_swipe_on_show_is_recorded_not_found_by_its_text(self, client, sample_chat):
        """A regenerate that repeats itself leaves two swipes with the same
        text. Matching on text put the first of them on show after a reload,
        whichever the reader had picked."""
        chat_id = sample_chat['id']
        msg = client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'character', 'content': 'Same take',
        }).get_json()
        client.post(f'/api/messages/{msg["id"]}/swipes', json={'content': 'Other take'})
        client.post(f'/api/messages/{msg["id"]}/swipes', json={'content': 'Same take'})

        listed = client.get(f'/api/chats/{chat_id}/messages').get_json()
        assert next(m for m in listed if m['id'] == msg['id'])['swipe_index'] == 2

        # An edit also puts the swipe it rewrote on show.
        client.put(f'/api/messages/{msg["id"]}', json={'content': 'Other take!', 'swipe_index': 1})
        listed = client.get(f'/api/chats/{chat_id}/messages').get_json()
        edited = next(m for m in listed if m['id'] == msg['id'])
        assert (edited['content'], edited['swipe_index']) == ('Other take!', 1)

    @pytest.mark.parametrize('field', ['active_lorebook_id', 'persona_id'])
    @pytest.mark.parametrize('bad', ['true', 'false', 'Infinity'])
    def test_update_chat_rejects_bool_or_inf_fk(self, client, sample_chat, field, bad):
        r = client.put(
            f'/api/chats/{sample_chat["id"]}',
            data='{"%s": %s}' % (field, bad),
            content_type='application/json',
        )
        assert r.status_code == 400


class TestChatJsonlImportExport:
    def test_export_chat_as_sillytavern_jsonl(self, client, sample_chat):
        chat_id = sample_chat['id']
        user_msg = client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'user', 'content': 'Hello!',
        }).get_json()
        msg = client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'character', 'content': 'Original',
        }).get_json()
        client.post(f'/api/messages/{msg["id"]}/swipes', json={'content': 'Alternative'})
        with shared.get_db() as conn:
            conn.execute(
                'UPDATE messages SET created_at=? WHERE id IN (?, ?)',
                ('2026-05-15 12:00:00', user_msg['id'], msg['id'])
            )

        r = client.get(f'/api/chats/{chat_id}/export')
        assert r.status_code == 200
        assert r.headers['Content-Type'].startswith('application/jsonl')
        assert 'attachment' in r.headers['Content-Disposition']

        lines = [json.loads(line) for line in r.data.decode('utf-8').splitlines()]
        assert lines[0]['character_name'] == 'TestChar'
        assert lines[1]['is_user'] is True
        assert lines[1]['mes'] == 'Hello!'
        assert lines[2]['is_user'] is False
        assert lines[2]['mes'] == 'Alternative'
        assert lines[2]['swipes'] == ['Original', 'Alternative']
        assert lines[2]['swipe_id'] == 1

    def test_export_is_named_for_the_character_then_the_chat(self, client, sample_character):
        char_id = sample_character['id']
        stamped = client.post(f'/api/characters/{char_id}/chats', json={'name': '2026-03-22:20-06-42'}).get_json()
        r = client.get(f'/api/chats/{stamped["id"]}/export')
        assert 'filename="TestChar - 2026-03-22 20-06-42.jsonl"' in r.headers['Content-Disposition']

        # A name with nothing a header can carry as it is leaves no dangling
        # separator there, and goes whole into the encoded form beside it.
        unsafe = client.post(f'/api/characters/{char_id}/chats', json={'name': '夏の夜'}).get_json()
        r = client.get(f'/api/chats/{unsafe["id"]}/export')
        assert 'filename="TestChar.jsonl"' in r.headers['Content-Disposition']
        assert "filename*=UTF-8''TestChar%20-%20%E5%A4%8F%E3%81%AE%E5%A4%9C.jsonl" in r.headers['Content-Disposition']

    def test_import_sillytavern_jsonl_with_swipes(self, client, sample_character):
        payload = '\n'.join(json.dumps(line) for line in [
            {'user_name': 'Alice', 'character_name': 'TestChar', 'create_date': '2026-05-07T12:00:00Z', 'chat_metadata': {}},
            {'name': 'Alice', 'is_user': True, 'send_date': '2026-05-07T12:00:01Z', 'mes': 'Hi'},
            {'name': 'TestChar', 'is_user': False, 'send_date': '2026-05-07T12:00:02Z', 'mes': 'Alt B',
             'swipe_id': 1, 'swipes': ['Alt A', 'Alt B'], 'extra': {'source': 'test'}},
        ]).encode('utf-8')

        r = client.post(
            f'/api/chats/import?character_id={sample_character["id"]}',
            data={'file': (BytesIO(payload), 'st-chat.jsonl')},
            content_type='multipart/form-data',
        )
        assert r.status_code == 201
        imported = r.get_json()
        assert imported['id']
        assert imported['warnings'] == ['Line 3: ignored extra metadata']

        messages = client.get(f'/api/chats/{imported["id"]}/messages').get_json()
        assert [m['role'] for m in messages] == ['user', 'character']
        assert messages[0]['content'] == 'Hi'
        assert messages[1]['content'] == 'Alt B'
        assert [s['content'] for s in messages[1]['swipes']] == ['Alt A', 'Alt B']
        assert messages[1]['swipe_index'] == 1

    def test_the_swipe_on_show_survives_export_and_import_among_identical_ones(
            self, client, sample_chat):
        """`swipe_id` used to be found by matching text, so the second of two
        swipes that read the same went out, and came back, as the first."""
        chat_id = sample_chat['id']
        msg = client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'character', 'content': 'Same take',
        }).get_json()
        client.post(f'/api/messages/{msg["id"]}/swipes', json={'content': 'Other take'})
        client.post(f'/api/messages/{msg["id"]}/swipes', json={'content': 'Same take'})

        exported = client.get(f'/api/chats/{chat_id}/export').data
        line = json.loads(exported.decode('utf-8').splitlines()[1])
        assert (line['swipes'], line['swipe_id']) == (['Same take', 'Other take', 'Same take'], 2)

        imported = client.post(
            f'/api/chats/import?character_id={sample_chat["character_id"]}',
            data={'file': (BytesIO(exported), 'round-trip.jsonl')},
            content_type='multipart/form-data',
        ).get_json()
        again = client.get(f'/api/chats/{imported["id"]}/messages').get_json()[0]
        assert (again['content'], again['swipe_index']) == ('Same take', 2)

        forked = client.post(f'/api/chats/{chat_id}/fork?message_id={msg["id"]}').get_json()
        copied = client.get(f'/api/chats/{forked["id"]}/messages').get_json()[0]
        assert (copied['content'], copied['swipe_index']) == ('Same take', 2)

    def test_import_keeps_the_first_message_of_a_file_with_no_header(self, client, sample_character):
        """The first line was always taken for SillyTavern's header, so a file
        that opens on a message lost that message without a word."""
        payload = '\n'.join(json.dumps(line) for line in [
            {'name': 'TestChar', 'is_user': False, 'mes': 'Opening line', 'extra': {}},
            {'name': 'Alice', 'is_user': True, 'mes': 'Reply'},
        ]).encode('utf-8')

        r = client.post(
            f'/api/chats/import?character_id={sample_character["id"]}',
            data={'file': (BytesIO(payload), 'other-tool.jsonl')},
            content_type='multipart/form-data',
        )
        assert r.status_code == 201
        imported = r.get_json()
        assert imported['name'] == 'other-tool'
        assert imported['warnings'] == ['Line 1: ignored extra metadata']
        messages = client.get(f'/api/chats/{imported["id"]}/messages').get_json()
        assert [(m['role'], m['content']) for m in messages] == [
            ('character', 'Opening line'), ('user', 'Reply'),
        ]

    def test_import_shows_a_swipe_it_kept_when_the_selected_one_is_blank(self, client, sample_character):
        """A blank swipe is skipped, so a message that selected one used to show
        text that none of its swipes held."""
        payload = '{"user_name": "Alice"}\n{"is_user": false, "mes": "A", "swipes": ["A", "  "], "swipe_id": 1}'
        r = client.post(
            f'/api/chats/import?character_id={sample_character["id"]}',
            data={'file': (BytesIO(payload.encode('utf-8')), 'blank.jsonl')},
            content_type='multipart/form-data',
        )
        assert r.get_json()['warnings'] == ['Line 2: the selected swipe was blank; selected the first that is not']
        message = client.get(f'/api/chats/{r.get_json()["id"]}/messages').get_json()[0]
        assert message['content'] == 'A' and 'swipes' not in message

    @pytest.mark.parametrize('swipe_id', ['Infinity', 'NaN', '"two"', '[1]'])
    def test_import_survives_a_swipe_id_that_is_not_a_number(self, client, sample_character, swipe_id):
        """json.loads reads a bare Infinity, and int() raises OverflowError on
        it rather than the ValueError the others give."""
        payload = ('{"user_name": "Alice"}\n'
                   '{"is_user": false, "mes": "A", "swipes": ["A", "B"], "swipe_id": %s}' % swipe_id)
        r = client.post(
            f'/api/chats/import?character_id={sample_character["id"]}',
            data={'file': (BytesIO(payload.encode('utf-8')), 'odd.jsonl')},
            content_type='multipart/form-data',
        )
        assert r.status_code == 201
        assert r.get_json()['warnings'] == ['Line 2: invalid swipe_id; selected the first swipe']

    def test_import_rejects_invalid_jsonl(self, client, sample_character):
        r = client.post(
            f'/api/chats/import?character_id={sample_character["id"]}',
            data={'file': (BytesIO(b'{"ok": true}\nnot json'), 'bad.jsonl')},
            content_type='multipart/form-data',
        )
        assert r.status_code == 400
        assert 'Line 2' in r.get_json()['error']


class TestCharacters:
    def test_create_character(self, client):
        png = make_minimal_png()
        r = client.post('/api/characters', data={
            'data': '{"name": "Alice"}',
            'image': (BytesIO(png), 'alice.png', 'image/png'),
        }, content_type='multipart/form-data')
        assert r.status_code == 201
        assert r.get_json()['name'] == 'Alice'

    def test_character_has_card_fields(self, client, sample_character):
        """Verify character API returns all fields the request builder needs."""
        r = client.get('/api/characters')
        chars = r.get_json()
        char = next(c for c in chars if c['id'] == sample_character['id'])
        for field in ['description', 'personality', 'scenario', 'first_mes',
                      'mes_example', 'system_prompt', 'post_history_instructions']:
            assert field in char


class TestLLMProxy:
    def test_chat_no_endpoint_returns_400(self, client):
        r = client.post('/api/llm/chat', json={
            'model': 'test',
            'messages': [{'role': 'user', 'content': 'hi'}],
        })
        assert r.status_code == 400
        assert r.get_json()['ok'] is False

    def test_chat_no_model_returns_400(self, client):
        client.put('/api/settings', json={'api_endpoint': 'http://localhost:9999/v1'})
        r = client.post('/api/llm/chat', json={
            'messages': [{'role': 'user', 'content': 'hi'}],
        })
        assert r.status_code == 400
        assert 'model' in r.get_json()['error'].lower()

    def test_chat_streams_sse_content_type(self, client, sample_chat):
        """When endpoint+model are set, response should be SSE (even if upstream fails)."""
        client.put('/api/settings', json={
            'api_endpoint': 'http://127.0.0.1:1/v1',
            'api_model': 'test-model',
        })
        r = client.post(f'/api/llm/chat?chat_id={sample_chat["id"]}', json={
            'model': 'test-model',
            'messages': [{'role': 'user', 'content': 'hi'}],
        })
        assert r.content_type.startswith('text/event-stream')

    def test_chat_forwards_system_prompt_unchanged(self, client, monkeypatch, sample_chat):
        """The proxy should not replace the frontend-built system message."""
        captured = {}

        class UpstreamResponse:
            encoding = 'utf-8'
            ok = True
            status_code = 200

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def raise_for_status(self):
                return None

            def iter_lines(self, delimiter=None):
                yield b'data: {"choices":[{"delta":{"content":"ok"}}]}'
                yield b'data: [DONE]'

        def fake_post(url, json, headers, timeout, stream=False):
            captured['url'] = url
            captured['json'] = json
            captured['headers'] = headers
            captured['stream'] = stream
            return UpstreamResponse()

        monkeypatch.setattr(llm_module.http_requests.Session, 'post', staticmethod(fake_post))
        client.put('/api/settings', json={
            'api_endpoint': 'http://upstream.test/v1',
            'api_model': 'test-model',
            'api_key': 'sk-test-key',
        })
        custom_system = 'CUSTOM SYSTEM PROMPT: stay in character.'

        r = client.post(f'/api/llm/chat?chat_id={sample_chat["id"]}', json={
            'model': 'test-model',
            'messages': [
                {'role': 'system', 'content': custom_system},
                {'role': 'user', 'content': 'hi'},
            ],
        })

        assert r.content_type.startswith('text/event-stream')
        assert 'data: [DONE]' in r.get_data(as_text=True)
        assert captured['url'] == 'http://upstream.test/v1/chat/completions'
        assert captured['headers']['Authorization'] == 'Bearer sk-test-key'
        assert captured['stream'] is True
        assert captured['json']['stream'] is True
        assert captured['json']['stream_options'] == {'include_usage': True}
        assert captured['json']['messages'][0] == {
            'role': 'system',
            'content': custom_system,
        }

    def test_chat_log_leaves_out_credentials_and_chat_text(self, client, monkeypatch, caplog, sample_chat):
        """A request and its reply are a line each at INFO, and neither carries
        the key, a password typed into the endpoint, or what was said."""
        def fake_post(*args, **kwargs):
            upstream = llm_module.http_requests.models.Response()
            upstream.status_code = 200
            upstream.raw = BytesIO(
                b'data: {"choices":[{"delta":{"content":"a private reply"}}]}\n\n'
                b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n'
                b'data: [DONE]\n\n'
            )
            return upstream

        monkeypatch.setattr(llm_module.http_requests.Session, 'post', staticmethod(fake_post))
        client.put('/api/settings', json={
            'api_endpoint': 'http://me:hunter2@upstream.test/v1',
            'api_key': 'sk-secret',
        })
        with caplog.at_level('INFO', logger='nanook'):
            client.post(f'/api/llm/chat?chat_id={sample_chat["id"]}', json={
                'model': 'test-model', 'temperature': 0.7,
                'messages': [{'role': 'user', 'content': 'a private line'}],
            }).get_data()

        lines = [r.getMessage() for r in caplog.records]
        assert lines[0] == ('Chat request: model test-model, 1 messages, '
                            'to http://upstream.test/v1/chat/completions')
        assert lines[1].startswith('Chat reply in ')
        assert lines[1].endswith(': 1 chunks, finish stop')
        assert len(lines) == 2
        for secret in ('hunter2', 'sk-secret', 'a private', 'temperature'):
            assert secret not in '\n'.join(lines)

    def test_chat_relays_every_well_formed_event(self, client, monkeypatch, sample_chat):
        """SSE shapes real servers send, through requests' own line reader.

        "data:" without its space is valid SSE. U+2028, U+2029 and U+0085 may sit
        unescaped in JSON, and str.splitlines() broke an event at each of them.
        A null delta or a non-object chunk must not end the reply.
        """
        events = [
            'data:{"choices":[{"delta":{"content":"no space "}}]}',
            'data: {"choices":[{"delta":{"content":"a\u2028b\u2029c\u0085d "}}]}',
            ': keepalive',
            'data: {"choices":[{"delta":null}]}',
            'data: "ping"',
            'data: {"choices":[{"delta":{"content":"crlf"},"finish_reason":"stop"}]}',
            'data:[DONE]',
        ]
        body = '\r\n\r\n'.join(events).encode('utf-8') + b'\r\n\r\n'

        def fake_post(*args, **kwargs):
            upstream = llm_module.http_requests.models.Response()
            upstream.status_code = 200
            upstream.raw = BytesIO(body)
            return upstream

        monkeypatch.setattr(llm_module.http_requests.Session, 'post', staticmethod(fake_post))
        client.put('/api/settings', json={'api_endpoint': 'http://upstream.test/v1'})
        r = client.post(f'/api/llm/chat?chat_id={sample_chat["id"]}', json={
            'model': 'test-model', 'messages': [{'role': 'user', 'content': 'hi'}],
        })

        # Comment lines (": …") carry nothing, as in any SSE stream.
        lines = [line for line in r.get_data(as_text=True).split('\n') if line and not line.startswith(':')]
        assert lines[-2] == 'data: [DONE]'
        text = ''
        for line in lines[:-2]:
            assert line.startswith('data: ')
            chunk = json.loads(line[6:])
            if isinstance(chunk, dict):
                text += (chunk['choices'][0]['delta'] or {}).get('content', '')
        assert text == 'no space a\u2028b\u2029c\u0085d crlf'
        # The reply saved is the one the page was shown.
        assert json.loads(lines[-1][6:])['saved']['content'] == text

    def test_chat_upstream_error_body_reaches_client(self, client, monkeypatch, sample_chat):
        """A 4xx from the provider must surface its response body, not just the status."""
        class ErrorResponse:
            encoding = 'utf-8'
            ok = False
            status_code = 400
            reason = 'Bad Request'
            text = '{"error": {"message": "model not found: aion-2.0"}}'

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

        monkeypatch.setattr(llm_module.http_requests.Session, 'post',
                            staticmethod(lambda *a, **kw: ErrorResponse()))
        client.put('/api/settings', json={
            'api_endpoint': 'http://upstream.test/v1',
            'api_model': 'test-model',
        })
        r = client.post(f'/api/llm/chat?chat_id={sample_chat["id"]}', json={
            'model': 'test-model',
            'messages': [{'role': 'user', 'content': 'hi'}],
        })
        body = r.get_data(as_text=True)
        assert '400' in body
        assert 'model not found: aion-2.0' in body

    def test_wrong_key_reads_as_a_sentence(self, client, monkeypatch, sample_chat):
        """A 401 names the likely fix and the provider's reason, not raw JSON."""
        class Unauthorized:
            encoding = 'utf-8'
            ok = False
            status_code = 401
            reason = 'Unauthorized'
            text = '{"error": {"message": "No auth credentials found", "code": 401}}'

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

        monkeypatch.setattr(llm_module.http_requests.Session, 'post',
                            staticmethod(lambda *a, **kw: Unauthorized()))
        client.put('/api/settings', json={
            'api_endpoint': 'http://upstream.test/v1',
            'api_model': 'test-model',
        })
        r = client.post(f'/api/llm/chat?chat_id={sample_chat["id"]}', json={
            'model': 'test-model',
            'messages': [{'role': 'user', 'content': 'hi'}],
        })
        error = json.loads(r.get_data(as_text=True).split('data: ', 1)[1])['error']
        assert error == ('401 Unauthorized. The server turned down the API key. '
                         'It said: No auth credentials found')

    def test_status_error_wording(self):
        url = 'http://upstream.test/v1/chat/completions'
        not_found = llm_module._status_error(
            404, 'Not Found', url, '{"error": "The model \'x\' does not exist"}')
        assert f'Nothing found at {url}.' in not_found
        assert not_found.endswith("It said: The model 'x' does not exist")
        # An HTML error page is noise; a plain-text body is the reason itself.
        assert llm_module._status_error(502, 'Bad Gateway', url, '<html>nginx</html>') \
            == '502 Bad Gateway.'
        assert llm_module._status_error(500, 'Server Error', url, 'out of memory') \
            == '500 Server Error. It said: out of memory'

    def test_unreachable_server_is_named_rather_than_dumped(self, client, sample_chat):
        """A refused connection reads as a sentence, not urllib3's retry chain."""
        client.put('/api/settings', json={
            'api_endpoint': 'http://127.0.0.1:1/v1',
            'api_model': 'test-model',
        })
        sentence = "Couldn't reach 127.0.0.1:1. Is the model server running?"
        r = client.post(f'/api/llm/chat?chat_id={sample_chat["id"]}', json={
            'model': 'test-model',
            'messages': [{'role': 'user', 'content': 'hi'}],
        })
        body = r.get_data(as_text=True)
        assert sentence in body
        assert 'Max retries' not in body
        assert client.post('/api/llm/test').get_json()['error'] == sentence

    def test_models_endpoint_requires_endpoint(self, client):
        r = client.get('/api/llm/models')
        assert r.status_code == 400
        assert 'endpoint' in r.get_json()['error'].lower()

    def test_models_endpoint_accepts_models_key(self, client, monkeypatch):
        """Some providers (aionlabs) return {"models": [...]} instead of {"data": [...]}."""
        class ModelsResponse:
            def raise_for_status(self):
                return None

            def json(self):
                return {'models': [
                    {'id': 'aion-labs/aion-2.0', 'context_length': 131072},
                    {'id': 'aion-labs/aion-rp-llama-3.1-8b', 'context_length': 32768},
                ]}

        monkeypatch.setattr(llm_module.http_requests, 'get',
                            lambda *a, **kw: ModelsResponse())
        client.put('/api/settings', json={'api_endpoint': 'http://upstream.test/v1'})
        r = client.get('/api/llm/models')
        body = r.get_json()
        assert body['ok'] is True
        assert body['models'] == ['aion-labs/aion-2.0', 'aion-labs/aion-rp-llama-3.1-8b']
        assert body['model_details']['aion-labs/aion-2.0'] == 131072

    @pytest.mark.parametrize('upstream, listed', [
        ([{'id': 'b-model', 'context_length': 8192}, {'id': 'a-model'}], ['a-model', 'b-model']),
        ({'models': ['b-model', 'a-model']}, ['a-model', 'b-model']),
        ({'data': [{'id': 'a-model'}, 'b-model', None, 7, {'id': None}, {'name': 'no id'}]},
         ['a-model', 'b-model']),
        ({'data': 'nothing listed'}, []),
        ('nothing listed', []),
    ])
    def test_models_endpoint_reads_other_shapes_of_list(self, client, monkeypatch, upstream, listed):
        """A list with no object around it failed on `.get`, and the picker
        showed "Failed to fetch: Internal server error"."""
        class ModelsResponse:
            def raise_for_status(self):
                return None

            def json(self):
                return upstream

        monkeypatch.setattr(llm_module.http_requests, 'get',
                            lambda *a, **kw: ModelsResponse())
        client.put('/api/settings', json={'api_endpoint': 'http://upstream.test/v1'})
        r = client.get('/api/llm/models')
        assert r.status_code == 200
        assert r.get_json()['models'] == listed

    def test_models_endpoint_uses_summary_profile_credentials(self, client, monkeypatch):
        captured = {}

        class ModelsResponse:
            is_redirect = False

            def raise_for_status(self):
                return None

            def json(self):
                return {'data': [{'id': 'summary-model'}]}

        def fake_get(url, **kwargs):
            assert not kwargs['allow_redirects']
            captured['url'] = url
            captured['headers'] = kwargs['headers']
            return ModelsResponse()

        monkeypatch.setattr(llm_module.http_requests, 'get', fake_get)
        client.put('/api/settings', json={
            'api_endpoint': 'http://main.test/v1',
            'api_key': 'main-key',
            'summary_api_endpoint': 'http://summary.test/v1',
            'summary_api_key': 'summary-key',
        })

        r = client.get('/api/llm/models?profile=summary')

        assert r.status_code == 200
        assert r.get_json()['models'] == ['summary-model']
        assert captured['url'] == 'http://summary.test/v1/models'
        assert captured['headers']['Authorization'] == 'Bearer summary-key'

    def test_summary_model_list_keeps_main_key_off_another_server(self, client, monkeypatch):
        captured = {}

        class ModelsResponse:
            is_redirect = False

            def raise_for_status(self):
                return None

            def json(self):
                return {'data': []}

        def fake_get(url, **kwargs):
            assert not kwargs['allow_redirects']
            captured['url'] = url
            captured['headers'] = kwargs['headers']
            return ModelsResponse()

        monkeypatch.setattr(llm_module.http_requests, 'get', fake_get)
        client.put('/api/settings', json={
            'api_endpoint': 'http://main.test/v1',
            'api_key': 'main-key',
            'summary_api_endpoint': 'http://summary.test/v1',
            'summary_api_key': '',
        })

        r = client.get('/api/llm/models?profile=summary')

        assert r.status_code == 200
        assert captured['url'] == 'http://summary.test/v1/models'
        assert 'Authorization' not in captured['headers']

    def test_models_endpoint_rejects_invalid_profile(self, client):
        r = client.get('/api/llm/models?profile=unknown')
        assert r.status_code == 400
        assert r.get_json() == {'ok': False, 'error': 'Invalid model profile'}

    def test_test_endpoint_requires_endpoint(self, client):
        r = client.post('/api/llm/test')
        assert r.status_code == 400
        body = r.get_json()
        assert body['ok'] is False

    def test_test_endpoint_tolerates_null_content(self, client, monkeypatch):
        """OpenRouter returns content:null for some models — must not 500."""

        class NullContentResponse:
            def raise_for_status(self):
                return None

            def json(self):
                return {'choices': [{'message': {'role': 'assistant', 'content': None}}]}

        monkeypatch.setattr(llm_module.http_requests, 'post',
                            lambda *a, **kw: NullContentResponse())
        client.put('/api/settings', json={
            'api_endpoint': 'http://upstream.test/v1',
            'api_model': 'test-model',
        })
        r = client.post('/api/llm/test')
        assert r.status_code == 200
        body = r.get_json()
        assert body == {'ok': True, 'reply': ''}

    def test_test_endpoint_tolerates_empty_choices(self, client, monkeypatch):
        class EmptyChoicesResponse:
            def raise_for_status(self):
                return None

            def json(self):
                return {'choices': []}

        monkeypatch.setattr(llm_module.http_requests, 'post',
                            lambda *a, **kw: EmptyChoicesResponse())
        client.put('/api/settings', json={
            'api_endpoint': 'http://upstream.test/v1',
            'api_model': 'test-model',
        })
        r = client.post('/api/llm/test')
        assert r.status_code == 200
        assert r.get_json() == {'ok': True, 'reply': ''}

    def test_test_endpoint_rejects_non_json_body(self, client, monkeypatch):
        import json as json_module

        class NonJsonResponse:
            text = '<html>proxy error</html>'

            def raise_for_status(self):
                return None

            def json(self):
                raise json_module.JSONDecodeError('x', self.text, 0)

        monkeypatch.setattr(llm_module.http_requests, 'post',
                            lambda *a, **kw: NonJsonResponse())
        client.put('/api/settings', json={
            'api_endpoint': 'http://upstream.test/v1',
            'api_model': 'test-model',
        })
        r = client.post('/api/llm/test')
        assert r.status_code == 502
        assert r.get_json()['ok'] is False


class TestClaudeEndpoint:
    """A Claude endpoint gets the Messages API, with no setting to say so.

    The container these tests were written in can't reach Anthropic, so the
    upstream is faked with the request and event shapes from the API docs.
    """

    @pytest.mark.parametrize('endpoint, url', [
        ('https://api.anthropic.com', 'https://api.anthropic.com/v1/messages'),
        ('https://api.anthropic.com/v1/', 'https://api.anthropic.com/v1/messages'),
        ('https://api.anthropic.com/v1/messages', 'https://api.anthropic.com/v1/messages'),
        ('http://proxy.test/claude/v1/messages', 'http://proxy.test/claude/v1/messages'),
        ('http://localhost:8080/v1', 'http://localhost:8080/v1/chat/completions'),
        ('https://openrouter.ai/api/v1', 'https://openrouter.ai/api/v1/chat/completions'),
    ])
    def test_endpoint_picks_the_format(self, endpoint, url):
        assert llm_module._upstream(endpoint, 'k', 'chat/completions')[0] == url

    def test_headers_carry_the_key_and_version(self):
        _, headers = llm_module._upstream('https://api.anthropic.com/v1', 'sk-ant-x', 'models')
        assert headers['x-api-key'] == 'sk-ant-x'
        assert headers['anthropic-version'] == llm_module.ANTHROPIC_VERSION
        assert 'Authorization' not in headers

    def test_payload_moves_system_drops_samplers_and_caches(self):
        body = llm_module.to_anthropic({
            'model': 'claude-opus-5-5',
            'messages': [
                {'role': 'system', 'content': 'Stay in character.'},
                {'role': 'user', 'content': '[Start]'},
                {'role': 'assistant', 'content': 'Hello there.'},
                {'role': 'user', 'content': 'Hi!'},
            ],
            'max_tokens': 512, 'temperature': 0.8, 'min_p': 0.05, 'seed': 7,
            'stop': 'User:', 'stream': True,
        })
        assert body == {
            'model': 'claude-opus-5-5',
            'max_tokens': 512,
            'stream': True,
            'stop_sequences': ['User:'],
            'system': [{'type': 'text', 'text': 'Stay in character.',
                        'cache_control': {'type': 'ephemeral'}}],
            'messages': [
                {'role': 'user', 'content': '[Start]'},
                {'role': 'assistant', 'content': [{'type': 'text', 'text': 'Hello there.',
                                                   'cache_control': {'type': 'ephemeral'}}]},
                {'role': 'user', 'content': 'Hi!'},
            ],
        }

    def test_payload_without_max_tokens_gets_one(self):
        body = llm_module.to_anthropic({'model': 'm', 'messages': [{'role': 'user', 'content': 'x'}]})
        assert body['max_tokens'] > 0
        assert 'system' not in body

    def test_chat_stream_reads_like_chat_completions(self, client, monkeypatch, sample_chat):
        captured = {}
        events = [
            {'type': 'message_start', 'message': {'id': 'msg_1'}},
            {'type': 'content_block_start', 'index': 0, 'content_block': {'type': 'thinking', 'thinking': ''}},
            {'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'thinking_delta', 'thinking': 'Hmm.'}},
            {'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'signature_delta', 'signature': 'x'}},
            {'type': 'content_block_stop', 'index': 0},
            {'type': 'ping'},
            {'type': 'content_block_delta', 'index': 1, 'delta': {'type': 'text_delta', 'text': 'Hel'}},
            {'type': 'content_block_delta', 'index': 1, 'delta': {'type': 'text_delta', 'text': 'lo'}},
            {'type': 'message_delta', 'delta': {'stop_reason': 'max_tokens'}, 'usage': {'output_tokens': 3}},
            {'type': 'message_stop'},
        ]

        class Upstream:
            ok = True

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def iter_lines(self, delimiter=None):
                for event in events:
                    yield f'event: {event["type"]}'.encode()
                    yield f'data: {json.dumps(event)}'.encode()
                    yield b''

        def fake_post(url, json, headers, timeout, stream=False):
            captured.update(url=url, json=json, headers=headers)
            return Upstream()

        monkeypatch.setattr(llm_module.http_requests.Session, 'post', staticmethod(fake_post))
        client.put('/api/settings', json={
            'api_endpoint': 'https://api.anthropic.com/v1',
            'api_key': 'sk-ant-test',
        })
        r = client.post(f'/api/llm/chat?chat_id={sample_chat["id"]}', json={
            'model': 'claude-opus-5-5', 'max_tokens': 512, 'temperature': 1.0,
            'messages': [{'role': 'system', 'content': 'S'}, {'role': 'user', 'content': 'hi'}],
        })
        chunks = [line[6:] for line in r.get_data(as_text=True).split('\n') if line.startswith('data: ')]

        assert captured['url'] == 'https://api.anthropic.com/v1/messages'
        assert captured['headers']['x-api-key'] == 'sk-ant-test'
        assert captured['json']['stream'] is True
        assert 'temperature' not in captured['json']
        assert 'stream_options' not in captured['json']
        assert captured['json']['system'][0]['text'] == 'S'
        assert [json.loads(c) for c in chunks[:-2]] == [
            {'choices': [{'delta': {'reasoning_content': 'Hmm.'}}]},
            {'choices': [{'delta': {'content': 'Hel'}}]},
            {'choices': [{'delta': {'content': 'lo'}}]},
            {'choices': [{'delta': {}, 'finish_reason': 'length'}], 'usage': {'completion_tokens': 3}},
        ]
        assert chunks[-2] == '[DONE]'
        saved = json.loads(chunks[-1])['saved']
        assert saved['content'] == '<think>Hmm.</think>Hello'
        # Claude's count of what it wrote, its thinking included.
        assert saved['output_tokens'] == 3

    @pytest.mark.parametrize('event, shown', [
        ({'type': 'error', 'error': {'type': 'overloaded_error', 'message': 'Overloaded'}},
         "Claude's API reported an error: Overloaded"),
        ({'type': 'message_delta', 'delta': {'stop_reason': 'refusal'}},
         'Claude declined to continue this reply.'),
    ])
    def test_stream_problems_reach_the_toast(self, event, shown):
        assert llm_module.from_anthropic_event(event) == {'error': shown}

    def test_http_error_names_claudes_reason(self):
        body = json.dumps({'type': 'error', 'error': {
            'type': 'not_found_error', 'message': 'model: claude-nope'}})
        assert 'model: claude-nope' in llm_module._status_error(
            404, 'Not Found', 'https://api.anthropic.com/v1/messages', body)

    def test_test_connection_reads_the_text_block(self, client, monkeypatch):
        captured = {}

        class Reply:
            def raise_for_status(self):
                return None

            def json(self):
                return {'type': 'message', 'stop_reason': 'end_turn', 'content': [
                    {'type': 'thinking', 'thinking': ''},
                    {'type': 'text', 'text': 'hello'},
                ]}

        def fake_post(url, json, headers, timeout, allow_redirects):
            captured.update(url=url, json=json)
            return Reply()

        monkeypatch.setattr(llm_module.http_requests, 'post', fake_post)
        client.put('/api/settings', json={
            'api_endpoint': 'https://api.anthropic.com/v1',
            'api_model': 'claude-opus-5-5',
        })
        assert client.post('/api/llm/test').get_json() == {'ok': True, 'reply': 'hello'}
        assert captured['url'] == 'https://api.anthropic.com/v1/messages'

    def test_models_list_reads_claudes_shape(self, client, monkeypatch):
        captured = {}

        class Models:
            def raise_for_status(self):
                return None

            def json(self):
                return {'data': [
                    {'type': 'model', 'id': 'claude-opus-5-5', 'max_input_tokens': 1000000},
                    {'type': 'model', 'id': 'claude-haiku-5-5', 'max_input_tokens': 1000000},
                ], 'has_more': False}

        def fake_get(url, headers, params, timeout, allow_redirects):
            assert allow_redirects
            captured.update(url=url, headers=headers, params=params)
            return Models()

        monkeypatch.setattr(llm_module.http_requests, 'get', fake_get)
        client.put('/api/settings', json={
            'api_endpoint': 'https://api.anthropic.com/v1/messages',
            'api_key': 'sk-ant-test',
        })
        body = client.get('/api/llm/models').get_json()
        assert captured['url'] == 'https://api.anthropic.com/v1/models'
        assert captured['headers']['x-api-key'] == 'sk-ant-test'
        assert body['models'] == ['claude-haiku-5-5', 'claude-opus-5-5']
        assert body['model_details']['claude-opus-5-5'] == 1000000


# ── Messages: delete + cascade ─────────────────────────────────────────────

class TestMessageDelete:
    def test_delete_message_removes_swipes(self, client, sample_chat):
        chat_id = sample_chat['id']
        msg = client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'character', 'content': 'Original',
        }).get_json()
        client.post(f'/api/messages/{msg["id"]}/swipes', json={'content': 'Alt 1'})
        client.post(f'/api/messages/{msg["id"]}/swipes', json={'content': 'Alt 2'})
        # Confirm swipes exist
        with shared.get_db() as conn:
            assert conn.execute(
                'SELECT COUNT(*) FROM message_swipes WHERE message_id=?', (msg['id'],)
            ).fetchone()[0] >= 2

        r = client.delete(f'/api/messages/{msg["id"]}')
        assert r.status_code == 200
        # Swipes should cascade
        with shared.get_db() as conn:
            rows = conn.execute(
                'SELECT COUNT(*) FROM message_swipes WHERE message_id=?', (msg['id'],)
            ).fetchone()[0]
        assert rows == 0

    def test_delete_message_404(self, client):
        r = client.delete('/api/messages/99999')
        assert r.status_code == 404

    def test_update_message_404(self, client):
        r = client.put('/api/messages/99999', json={'content': 'x', 'swipe_index': 0})
        assert r.status_code == 404

    def test_update_message_requires_content(self, client, sample_chat):
        msg = client.post(f'/api/chats/{sample_chat["id"]}/messages', json={
            'role': 'user', 'content': 'orig',
        }).get_json()
        r = client.put(f'/api/messages/{msg["id"]}', json={'content': '   ', 'swipe_index': 0})
        assert r.status_code == 400

    def test_add_message_validates_role(self, client, sample_chat):
        r = client.post(f'/api/chats/{sample_chat["id"]}/messages', json={
            'role': 'wizard', 'content': 'hi',
        })
        assert r.status_code == 400

    def test_add_message_requires_content(self, client, sample_chat):
        r = client.post(f'/api/chats/{sample_chat["id"]}/messages', json={
            'role': 'user', 'content': '',
        })
        assert r.status_code == 400

    def test_add_message_to_unknown_chat_404(self, client):
        r = client.post('/api/chats/99999/messages', json={
            'role': 'user', 'content': 'hi',
        })
        assert r.status_code == 404


class TestFork:
    def test_fork_copies_messages_and_swipes(self, client, sample_chat):
        chat_id = sample_chat['id']
        client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'user', 'content': 'Hello',
        }).get_json()
        m2 = client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'character', 'content': 'Hi there!',
        }).get_json()
        client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'user', 'content': 'How are you?',
        }).get_json()
        client.post(f'/api/messages/{m2["id"]}/swipes', json={'content': 'Hey!'})

        r = client.post(f'/api/chats/{chat_id}/fork?message_id={m2["id"]}')
        assert r.status_code == 201
        new_chat = r.get_json()
        assert new_chat['character_id'] == sample_chat['character_id']
        assert new_chat['active_lorebook_embedded'] == sample_chat['active_lorebook_embedded']
        assert isinstance(new_chat['active_lorebook_embedded'], bool)

        msgs = client.get(f'/api/chats/{new_chat["id"]}/messages').get_json()
        assert len(msgs) == 2
        assert msgs[0]['content'] == 'Hello'
        assert msgs[1]['content'] == 'Hey!'
        assert len(msgs[1]['swipes']) == 2
        assert msgs[1]['swipe_index'] == 1

    def test_fork_keeps_the_edited_mark(self, client, sample_chat):
        chat_id = sample_chat['id']
        msg = client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'character', 'content': 'As generated',
        }).get_json()
        client.put(f'/api/messages/{msg["id"]}', json={
            'content': 'As rewritten', 'swipe_index': 0,
        })

        forked = client.post(f'/api/chats/{chat_id}/fork?message_id={msg["id"]}').get_json()

        copied = client.get(f'/api/chats/{forked["id"]}/messages').get_json()[0]
        assert copied['swipes'][0]['edited_at'] is not None

    def _chat_with_two_replies(self, client, chat_id):
        """Message ids of a reply and a later reply in *chat_id*."""
        replies = []
        for text in ('First reply', 'Second reply'):
            client.post(f'/api/chats/{chat_id}/messages', json={'role': 'user', 'content': 'Go on'})
            replies.append(client.post(f'/api/chats/{chat_id}/messages', json={
                'role': 'character', 'content': text,
            }).get_json()['id'])
        return replies

    def _copy_of(self, client, chat_id, content):
        listed = client.get(f'/api/chats/{chat_id}/messages').get_json()
        return next(m['id'] for m in listed if m['content'] == content)

    def test_fork_remembers_where_it_was_cut(self, client, sample_chat):
        chat_id = sample_chat['id']
        first, _ = self._chat_with_two_replies(client, chat_id)

        fork = client.post(f'/api/chats/{chat_id}/fork?message_id={first}').get_json()

        assert fork['parent_chat_id'] == chat_id
        assert fork['parent_msg_id'] == first
        assert fork['fork_msg_id'] == self._copy_of(client, fork['id'], 'First reply')
        assert fork['fork_msg_id'] != first
        original = client.get(f'/api/characters/{sample_chat["character_id"]}/chats').get_json()[0]
        assert original['parent_chat_id'] is None
        assert original['fork_msg_id'] is None

    def test_forking_at_the_fork_point_makes_a_sibling(self, client, sample_chat):
        chat_id = sample_chat['id']
        first, _ = self._chat_with_two_replies(client, chat_id)
        fork = client.post(f'/api/chats/{chat_id}/fork?message_id={first}').get_json()

        again = client.post(
            f'/api/chats/{fork["id"]}/fork?message_id={fork["fork_msg_id"]}'
        ).get_json()

        assert again['parent_chat_id'] == chat_id
        assert again['parent_msg_id'] == first
        assert again['fork_msg_id'] == self._copy_of(client, again['id'], 'First reply')

    def test_forking_further_on_hangs_the_fork_on_this_chat(self, client, sample_chat):
        chat_id = sample_chat['id']
        first, _ = self._chat_with_two_replies(client, chat_id)
        fork = client.post(f'/api/chats/{chat_id}/fork?message_id={first}').get_json()
        later = client.post(f'/api/chats/{fork["id"]}/messages', json={
            'role': 'character', 'content': 'Only in the fork',
        }).get_json()['id']

        deeper = client.post(f'/api/chats/{fork["id"]}/fork?message_id={later}').get_json()

        assert deeper['parent_chat_id'] == fork['id']
        assert deeper['parent_msg_id'] == later

    def test_forking_at_the_fork_point_of_an_orphan_hangs_on_it(self, client, sample_chat):
        chat_id = sample_chat['id']
        first, _ = self._chat_with_two_replies(client, chat_id)
        fork = client.post(f'/api/chats/{chat_id}/fork?message_id={first}').get_json()
        client.delete(f'/api/chats/{chat_id}')

        again = client.post(
            f'/api/chats/{fork["id"]}/fork?message_id={fork["fork_msg_id"]}'
        ).get_json()

        assert again['parent_chat_id'] == fork['id']
        assert again['parent_msg_id'] == fork['fork_msg_id']

    def test_fork_carries_per_chat_settings(self, client, sample_chat):
        """A fork continues the same conversation, so its settings come with it.

        The Author's Note is the one that bit: user-written text the docs point at
        for anything that must always be remembered, silently dropped by the fork.
        """
        chat_id = sample_chat['id']
        client.put(f'/api/chats/{chat_id}', json={
            'author_note': 'ALWAYS: the ship is named Kestrel.',
        })
        msg = client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'user', 'content': 'Hello',
        }).get_json()

        forked = client.post(
            f'/api/chats/{chat_id}/fork?message_id={msg["id"]}'
        ).get_json()

        listed = client.get(
            f'/api/characters/{sample_chat["character_id"]}/chats'
        ).get_json()
        new_chat = next(c for c in listed if c['id'] == forked['id'])
        assert new_chat['author_note'] == 'ALWAYS: the ship is named Kestrel.'
        # Summary state deliberately does not carry: the copies have new message
        # ids, so an unremapped watermark would retire the wrong history.
        assert not new_chat['summary_enabled']
        assert new_chat['summary_up_to_msg_id'] is None

    def test_fork_on_last_message(self, client, sample_chat):
        chat_id = sample_chat['id']
        client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'user', 'content': 'A',
        }).get_json()
        m2 = client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'character', 'content': 'B',
        }).get_json()

        r = client.post(f'/api/chats/{chat_id}/fork?message_id={m2["id"]}')
        assert r.status_code == 201
        new_chat = r.get_json()
        msgs = client.get(f'/api/chats/{new_chat["id"]}/messages').get_json()
        assert len(msgs) == 2

    def test_fork_keeps_auto_summary_memory(self, client, sample_chat):
        """Forking must not turn memory off and drop older history from the fork."""
        chat_id = sample_chat['id']
        ids = [client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'user' if i % 2 == 0 else 'character', 'content': f'm{i}',
        }).get_json()['id'] for i in range(8)]
        client.put(f'/api/chats/{chat_id}', json={'summary_enabled': True})
        with shared.get_db() as conn:
            conn.execute(
                'UPDATE chats SET summary_json=?, summary_up_to_msg_id=? WHERE id=?',
                (json.dumps({'lines': [
                    {'text': 'Early.', 'start_msg_id': ids[0], 'end_msg_id': ids[2]},
                    {'text': 'Later.', 'start_msg_id': ids[3], 'end_msg_id': ids[5]},
                ]}), ids[5], chat_id),
            )

        whole = client.post(f'/api/chats/{chat_id}/fork?message_id={ids[7]}').get_json()
        copies = [m['id'] for m in client.get(f'/api/chats/{whole["id"]}/messages').get_json()]
        assert whole['summary_enabled'] is True
        assert [l['text'] for l in whole['summary']['lines']] == ['Early.', 'Later.']
        assert whole['summary']['lines'][1]['end_msg_id'] == copies[5]
        assert whole['summary_up_to_msg_id'] == copies[5]

        # Forked from inside the summarized range: only what happened before it.
        early = client.post(f'/api/chats/{chat_id}/fork?message_id={ids[3]}').get_json()
        copies = [m['id'] for m in client.get(f'/api/chats/{early["id"]}/messages').get_json()]
        assert [l['text'] for l in early['summary']['lines']] == ['Early.']
        assert early['summary_up_to_msg_id'] == copies[2]

    def test_fork_is_named_like_a_new_chat(self, client, sample_chat):
        chat_id = sample_chat['id']
        msg = client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'user', 'content': 'A',
        }).get_json()
        created = client.post(
            f'/api/characters/{sample_chat["character_id"]}/chats', json={}
        ).get_json()
        forked = client.post(f'/api/chats/{chat_id}/fork?message_id={msg["id"]}').get_json()

        stamp = r'\d{4}-\d{2}-\d{2}:\d{2}-\d{2}-\d{2}'
        assert re.fullmatch(stamp, created['name'])
        assert re.fullmatch(stamp, forked['name'])

    def test_fork_requires_message_id(self, client, sample_chat):
        r = client.post(f'/api/chats/{sample_chat["id"]}/fork')
        assert r.status_code == 400

    def test_fork_unknown_chat_404(self, client):
        r = client.post('/api/chats/99999/fork?message_id=1')
        assert r.status_code == 404

    def test_fork_unknown_message_404(self, client, sample_chat):
        r = client.post(f'/api/chats/{sample_chat["id"]}/fork?message_id=99999')
        assert r.status_code == 404

    def test_fork_message_from_wrong_chat_404(self, client, sample_character):
        chat_a = client.post(f'/api/characters/{sample_character["id"]}/chats', json={'name': 'A'}).get_json()
        chat_b = client.post(f'/api/characters/{sample_character["id"]}/chats', json={'name': 'B'}).get_json()
        msg_in_b = client.post(f'/api/chats/{chat_b["id"]}/messages', json={
            'role': 'user', 'content': 'in B',
        }).get_json()

        r = client.post(f'/api/chats/{chat_a["id"]}/fork?message_id={msg_in_b["id"]}')
        assert r.status_code == 404


class TestChatCascade:
    def test_delete_chat_cascades_to_messages_and_swipes(self, client, sample_chat):
        chat_id = sample_chat['id']
        msg = client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'user', 'content': 'a',
        }).get_json()
        client.post(f'/api/messages/{msg["id"]}/swipes', json={'content': 'b'})

        client.delete(f'/api/chats/{chat_id}')

        with shared.get_db() as conn:
            msgs = conn.execute(
                'SELECT COUNT(*) FROM messages WHERE chat_id=?', (chat_id,)
            ).fetchone()[0]
            swipes = conn.execute(
                'SELECT COUNT(*) FROM message_swipes WHERE message_id=?', (msg['id'],)
            ).fetchone()[0]
        assert msgs == 0
        assert swipes == 0

    def test_delete_character_cascades_to_chats(self, client, sample_character):
        # Create a chat for the character
        chat = client.post(
            f'/api/characters/{sample_character["id"]}/chats', json={'name': 'C'}
        ).get_json()
        client.delete(f'/api/characters/{sample_character["id"]}')

        with shared.get_db() as conn:
            rows = conn.execute(
                'SELECT COUNT(*) FROM chats WHERE id=?', (chat['id'],)
            ).fetchone()[0]
        assert rows == 0

    def test_delete_chat_404(self, client):
        r = client.delete('/api/chats/99999')
        assert r.status_code == 404


# ── Static-file routes ─────────────────────────────────────────────────────

class TestStaticRoutes:
    def test_character_avatar_route_serves_file(self, client, sample_character):
        r = client.get(f'/characters/{sample_character["filename"]}')
        assert r.status_code == 200
        # Bytes start with the PNG signature
        assert r.data[:8] == b'\x89PNG\r\n\x1a\n'

    def test_character_avatar_404_for_missing_file(self, client):
        r = client.get('/characters/does-not-exist.png')
        assert r.status_code == 404

    def test_persona_avatar_route_serves_file(self, client, sample_persona):
        client.post(
            f'/api/personas/{sample_persona["id"]}/avatar',
            data={'avatar': (BytesIO(make_minimal_png()), 'p.png', 'image/png')},
            content_type='multipart/form-data',
        )
        files = os.listdir(shared.PERSONAS_DIR)
        assert len(files) == 1
        r = client.get(f'/personas/{files[0]}')
        assert r.status_code == 200
        assert r.data[:8] == b'\x89PNG\r\n\x1a\n'

    def test_persona_avatar_404(self, client):
        r = client.get('/personas/missing.png')
        assert r.status_code == 404

    def test_themes_list_endpoint_returns_list(self, client):
        r = client.get('/api/themes')
        assert r.status_code == 200
        body = r.get_json()
        assert isinstance(body, list)
        # The built-in themes dir always has at least one theme
        assert len(body) > 0

    def test_user_theme_overrides_builtin(self, client):
        """A theme CSS file in user THEMES_DIR should be served for /themes/<name>."""
        path = os.path.join(shared.THEMES_DIR, 'my-custom.css')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(':root { --probe: 1; }')
        r = client.get('/themes/my-custom.css')
        assert r.status_code == 200
        assert b'--probe' in r.data


# ── Global JSON error handler ──────────────────────────────────────────────

class TestErrorHandler:
    def test_404_returns_json(self, client):
        r = client.get('/api/this-route-does-not-exist')
        assert r.status_code == 404
        # Response shape: {"error": "..."} via the global handler
        body = r.get_json()
        assert body is not None
        assert 'error' in body

    def test_unhandled_exception_returns_500_json(self, client, monkeypatch):
        """Force a route to raise; the global handler should return JSON."""
        def boom():
            raise RuntimeError('intentional test crash')

        monkeypatch.setattr(settings_module, 'get_settings', boom)
        r = client.get('/api/settings')
        assert r.status_code == 500
        body = r.get_json()
        assert body is not None
        assert 'error' in body
        # The raw exception text must NOT leak into the response
        assert 'intentional test crash' not in str(body)


class TestSettingsWhitelist:
    def test_unknown_key_is_ignored(self, client):
        r = client.put('/api/settings', json={'evil_injection': 'hacked'})
        assert r.status_code == 200
        s = client.get('/api/settings').get_json()
        assert 'evil_injection' not in s


class TestChatRename:
    def test_rename_chat(self, client, sample_chat):
        r = client.put(f'/api/chats/{sample_chat["id"]}', json={'name': 'Renamed Chat'})
        assert r.status_code == 200
        assert r.get_json()['name'] == 'Renamed Chat'
        r2 = client.get(f'/api/characters/{sample_chat["character_id"]}/chats')
        chat = next(c for c in r2.get_json() if c['id'] == sample_chat['id'])
        assert chat['name'] == 'Renamed Chat'

    def test_rename_empty_name_keeps_existing(self, client, sample_chat):
        r = client.put(f'/api/chats/{sample_chat["id"]}', json={'name': ''})
        assert r.status_code == 200
        assert r.get_json()['name'] == sample_chat['name']


class TestGetSingleCharacter:
    def test_get_character_by_id(self, client, sample_character):
        r = client.get(f'/api/characters/{sample_character["id"]}')
        assert r.status_code == 200
        data = r.get_json()
        assert data['id'] == sample_character['id']
        assert data['name'] == 'TestChar'
        assert data['description'] == 'A brave test character.'

    def test_get_character_404(self, client):
        r = client.get('/api/characters/99999')
        assert r.status_code == 404
        assert r.get_json()['error'] == 'Character not found'


class TestListChatsForCharacter:
    def test_list_chats(self, client, sample_character, sample_chat):
        r = client.get(f'/api/characters/{sample_character["id"]}/chats')
        assert r.status_code == 200
        chats = r.get_json()
        assert len(chats) >= 1
        assert any(c['id'] == sample_chat['id'] for c in chats)

    def test_list_chats_unknown_character_404(self, client):
        r = client.get('/api/characters/99999/chats')
        assert r.status_code == 404


class TestNewChatGreeting:
    def _character(self, client, **fields):
        r = client.post('/api/characters', data={'data': json.dumps({'name': 'Greeter', **fields})},
                        content_type='multipart/form-data')
        return r.get_json()['id']

    def test_a_new_chat_opens_with_the_greeting_and_its_alternates_as_swipes(self, client):
        char_id = self._character(client, first_mes='Hello', alternate_greetings=['Hi', '  ', 'Hey'])
        chat = client.post(f'/api/characters/{char_id}/chats', json={}).get_json()
        [greeting] = client.get(f'/api/chats/{chat["id"]}/messages').get_json()
        assert (greeting['role'], greeting['content']) == ('character', 'Hello')
        assert [s['content'] for s in greeting['swipes']] == ['Hello', 'Hi', 'Hey']
        assert greeting['swipe_index'] == 0

    def test_a_card_without_a_greeting_starts_an_empty_chat(self, client):
        char_id = self._character(client, first_mes='   ', alternate_greetings=['Hi'])
        chat = client.post(f'/api/characters/{char_id}/chats', json={}).get_json()
        assert client.get(f'/api/chats/{chat["id"]}/messages').get_json() == []


class TestChatOpened:
    def test_records_when_opened_without_touching_updated_at(self, client, sample_chat):
        r = client.post(f'/api/chats/{sample_chat["id"]}/opened')
        assert r.status_code == 200
        assert r.get_json()['opened_at']
        chat = client.get(f'/api/characters/{sample_chat["character_id"]}/chats').get_json()[0]
        assert chat['opened_at'] == r.get_json()['opened_at']
        assert chat['updated_at'] == sample_chat['updated_at']

    def test_unknown_chat_404(self, client):
        assert client.post('/api/chats/99999/opened').status_code == 404


class TestCharacterBasicFieldUpdate:
    def test_update_multiple_fields(self, client, sample_character):
        r = client.put(f'/api/characters/{sample_character["id"]}', json={
            'name': 'Updated',
            'description': 'New description',
            'personality': 'Revised personality',
            'scenario': 'New scenario',
            'first_mes': 'New first message',
        })
        assert r.status_code == 200
        char = client.get(f'/api/characters/{sample_character["id"]}').get_json()
        assert char['name'] == 'Updated'
        assert char['description'] == 'New description'
        assert char['personality'] == 'Revised personality'
        assert char['scenario'] == 'New scenario'
        assert char['first_mes'] == 'New first message'


class TestThemePrecedence:
    def test_user_theme_shadows_builtin(self, client, monkeypatch):
        builtin_dir = os.path.join(os.path.dirname(__file__), '..', 'static', 'themes')
        if not os.path.isdir(builtin_dir):
            return
        builtin_files = [f for f in os.listdir(builtin_dir) if f.endswith('.css') and not f.startswith('.')]
        if not builtin_files:
            return
        shadow_name = builtin_files[0]
        user_content = '/* user override */ :root { --shadow-test: 1; }'
        path = os.path.join(shared.THEMES_DIR, shadow_name)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(user_content)
        r = client.get(f'/themes/{shadow_name}')
        assert r.status_code == 200
        assert b'shadow-test' in r.data

    def test_builtin_fallback_when_no_user_theme(self, client):
        builtin_dir = shared.BUILTIN_THEMES_DIR
        if not os.path.isdir(builtin_dir):
            return
        builtin_files = [f for f in os.listdir(builtin_dir) if f.endswith('.css') and not f.startswith('.')]
        if not builtin_files:
            return
        r = client.get(f'/themes/{builtin_files[0]}')
        assert r.status_code == 200


class TestThemeCaching:
    """The theme sheet blocks the first paint, so the page names it by a
    version the browser may keep for good — without ever showing an edited
    theme as it used to be."""

    @staticmethod
    def page_versions(client):
        page = client.get('/').get_data(as_text=True)
        return json.loads(re.search(r'var version = (\{.*?\})\[name\]', page).group(1))

    @staticmethod
    def kept(response):
        return 'immutable' in response.headers.get('Cache-Control', '')

    def test_the_page_names_every_theme_by_a_version_that_can_be_kept(self, client):
        versions = self.page_versions(client)
        assert sorted(versions) == client.get('/api/themes').get_json()
        for name, version in versions.items():
            r = client.get(f'/themes/{name}.css?v={version}')
            assert r.status_code == 200 and self.kept(r), name
        # The default sheet in the page's own markup carries its version too.
        page = client.get('/').get_data(as_text=True)
        assert f'href="/themes/nanook.css?v={versions["nanook"]}"' in page

    def test_only_the_current_version_is_kept(self, client):
        assert not self.kept(client.get('/themes/nanook.css'))
        assert not self.kept(client.get('/themes/nanook.css?v='))
        stale = client.get('/themes/nanook.css?v=000000000000')
        assert stale.status_code == 200 and not self.kept(stale)

    def test_an_edited_theme_gets_a_new_address(self, client):
        path = os.path.join(shared.THEMES_DIR, 'mine.css')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(':root { --probe: 1; }')
        before = self.page_versions(client)['mine']
        assert self.kept(client.get(f'/themes/mine.css?v={before}'))

        with open(path, 'w', encoding='utf-8') as f:
            f.write(':root { --probe: 2; }')
        after = self.page_versions(client)['mine']
        assert after != before
        assert self.kept(client.get(f'/themes/mine.css?v={after}'))
        # A page still open from before the edit asks by the old version: it
        # gets the file as it is now, and nothing that pins it.
        old = client.get(f'/themes/mine.css?v={before}')
        assert b'--probe: 2' in old.data and not self.kept(old)

    def test_a_user_theme_shadowing_a_builtin_is_versioned_as_the_user_file(self, client):
        builtin = self.page_versions(client)['nanook']
        with open(os.path.join(shared.THEMES_DIR, 'nanook.css'), 'w', encoding='utf-8') as f:
            f.write('/* mine */')
        shadowed = self.page_versions(client)['nanook']
        assert shadowed != builtin
        r = client.get(f'/themes/nanook.css?v={shadowed}')
        assert r.data == b'/* mine */' and self.kept(r)
        assert not self.kept(client.get(f'/themes/nanook.css?v={builtin}'))


class TestChatAuthorNote:
    def test_new_chat_has_empty_author_note(self, client, sample_chat):
        assert sample_chat['author_note'] == ''

    def test_update_persists_author_note(self, client, sample_chat):
        r = client.put(f'/api/chats/{sample_chat["id"]}', json={
            'author_note': "remember: it's raining",
        })
        assert r.status_code == 200
        assert r.get_json()['author_note'] == "remember: it's raining"

        # Reflected in the chat list, too
        listed = client.get(
            f'/api/characters/{sample_chat["character_id"]}/chats'
        ).get_json()
        match = next(c for c in listed if c['id'] == sample_chat['id'])
        assert match['author_note'] == "remember: it's raining"

    def test_author_note_survives_unrelated_update(self, client, sample_chat):
        client.put(f'/api/chats/{sample_chat["id"]}', json={
            'author_note': 'keep me',
        })
        # A later update that omits author_note must not clobber it.
        lb = client.post('/api/lorebooks', json={'name': 'LB'}).get_json()
        r = client.put(f'/api/chats/{sample_chat["id"]}', json={
            'active_lorebook_id': lb['id'],
        })
        body = r.get_json()
        assert body['author_note'] == 'keep me'
        assert body['active_lorebook_id'] == lb['id']

    def test_author_note_can_be_cleared(self, client, sample_chat):
        client.put(f'/api/chats/{sample_chat["id"]}', json={'author_note': 'x'})
        r = client.put(f'/api/chats/{sample_chat["id"]}', json={'author_note': ''})
        assert r.get_json()['author_note'] == ''


class TestCrossSiteWrites:
    """Only Nanook's own page may change anything; other sites are refused."""

    def persona_count(self, client):
        return len(client.get('/api/personas').get_json())

    def test_write_from_another_site_is_refused(self, client):
        before = self.persona_count(client)
        r = client.post('/api/personas', json={'name': 'Planted'},
                        headers={'Sec-Fetch-Site': 'cross-site'})
        assert r.status_code == 403
        assert self.persona_count(client) == before

    def test_same_site_is_not_same_origin(self, client):
        # Another port on the same host is "same-site", and just as foreign.
        r = client.post('/api/personas', json={'name': 'Planted'},
                        headers={'Sec-Fetch-Site': 'same-site'})
        assert r.status_code == 403

    def test_restore_upload_from_another_site_never_reaches_the_route(self, client):
        # Garbage would be a 400 from the route itself; 403 means it never ran.
        r = client.post('/api/backup/restore',
                        data={'file': (BytesIO(b'not a zip'), 'backup.zip')},
                        content_type='multipart/form-data',
                        headers={'Sec-Fetch-Site': 'cross-site'})
        assert r.status_code == 403

    def test_own_page_can_write(self, client):
        r = client.post('/api/personas', json={'name': 'Mine'},
                        headers={'Sec-Fetch-Site': 'same-origin'})
        assert r.status_code == 201

    def test_older_browser_falls_back_to_origin(self, client):
        foreign = client.post('/api/personas', json={'name': 'Planted'},
                              headers={'Origin': 'http://evil.example'})
        assert foreign.status_code == 403
        own = client.post('/api/personas', json={'name': 'Mine'},
                          headers={'Origin': 'http://localhost'})
        assert own.status_code == 201

    def test_reads_and_non_browser_clients_are_unaffected(self, client):
        assert client.get('/api/personas',
                          headers={'Sec-Fetch-Site': 'cross-site'}).status_code == 200
        # No Sec-Fetch-Site and no Origin: curl, scripts, the test client.
        assert client.post('/api/personas', json={'name': 'Scripted'}).status_code == 201


class TestBuildAssets:
    def test_page_names_its_scripts_under_the_build(self, client):
        page = client.get('/').get_data(as_text=True)
        build = shared.BUILD_INFO.display
        assert f'/assets/{build}/js/main.js' in page
        assert f'/assets/{build}/css/style.css' in page
        assert '/static/js/' not in page

    def test_every_answer_names_the_build_the_page_can_compare_its_own_with(self, client):
        # An open page reloads itself when the two stop matching.
        build = shared.BUILD_INFO.display
        assert f'<html lang="en" data-build="{build}">' in client.get('/').get_data(as_text=True)
        assert client.get('/api/settings').headers['X-Nanook-Build'] == build

    def test_serves_the_static_file(self, client):
        r = client.get(f'/assets/{shared.BUILD_INFO.display}/js/main.js')
        assert r.status_code == 200
        assert r.data == client.get('/static/js/main.js').data

    def test_committed_build_is_kept_for_a_year(self, client, monkeypatch):
        # The URL changes with the build, so what it serves never does.
        monkeypatch.setattr(shared, 'BUILD_INFO', BuildInfo(COMMIT))
        r = client.get(f'/assets/{shared.BUILD_INFO.display}/js/main.js')
        assert r.headers['Cache-Control'] == 'private, max-age=31536000, immutable'

    @pytest.mark.parametrize('info', [BuildInfo(COMMIT, dirty=True), BuildInfo()])
    def test_dirty_or_unknown_build_is_revalidated(self, client, monkeypatch, info):
        # Its label stays the same across edits, so a kept file could be stale.
        monkeypatch.setattr(shared, 'BUILD_INFO', info)
        r = client.get(f'/assets/{info.display}/js/main.js')
        assert r.status_code == 200
        assert r.headers['Cache-Control'] == 'no-cache'

    def test_another_builds_url_is_revalidated(self, client, monkeypatch):
        monkeypatch.setattr(shared, 'BUILD_INFO', BuildInfo(COMMIT))
        r = client.get('/assets/fedcba987654/js/main.js')
        assert r.status_code == 200
        assert r.headers['Cache-Control'] == 'no-cache'


# ── Malformed request bodies ────────────────────────────────────────────────

# Every way a field can fail to be the text or number a route reads it as.
NOT_WHAT_WAS_ASKED_FOR = (5, 1.5, True, None, [1], {'a': 1}, 'x')
BODY_FIELDS = (
    'name', 'content', 'tagline', 'description', 'version', 'post_history_content',
    'role', 'persona_id', 'book', 'entries', 'author_note', 'model', 'messages',
    'api_endpoint', 'api_key', 'api_model', 'context_max_tokens', 'active_samplers',
    'active_lorebook_id', 'active_lorebook_embedded', 'summary_enabled',
    'swipe_index', 'up_to_msg_id', 'pinned', 'archived', 'tags', 'alternate_greetings',
)


def test_no_route_fails_on_a_malformed_json_body(client, sample_chat, sample_persona, monkeypatch):
    """A body a script got wrong is the caller's mistake, so it gets a 4xx.

    Swept over the url_map so a route added later is covered without a test of
    its own. Each route gets JSON that is not an object, then every field it
    might read holding every wrong type.
    """
    def unreachable(*args, **kwargs):
        raise llm_module.http_requests.ConnectionError('no upstream in tests')
    monkeypatch.setattr(llm_module.http_requests, 'post', unreachable)
    monkeypatch.setattr(llm_module.http_requests.Session, 'post', staticmethod(unreachable))
    monkeypatch.setattr(llm_module.http_requests, 'get', unreachable)

    # One of everything a path can name, each with id 1.
    assert client.post(f'/api/chats/{sample_chat["id"]}/messages',
                       json={'role': 'user', 'content': 'hi'}).status_code == 201
    assert client.post('/api/system-prompts', json={'name': 'Mine'}).status_code == 201
    with shared.get_db() as conn:
        # Connection 1 is there from the start, and a preset once it has a name.
        conn.execute("UPDATE connections SET name='Local' WHERE id=1")
    assert client.post('/api/lorebooks', json={'name': 'World'}).status_code == 201
    client.put('/api/settings', json={'api_endpoint': 'http://upstream.invalid/v1'})

    bodies = [[1], 'x', 5, None, {}]
    bodies += [{field: value} for field in BODY_FIELDS for value in NOT_WHAT_WAS_ASKED_FOR]
    failed = []
    for rule in client.application.url_map.iter_rules():
        # A summary run starts a worker thread that would outlive this test;
        # those routes check their own bodies in test_summaries.py.
        if '/summary/' in rule.rule or rule.rule in ('/login', '/logout'):
            continue
        path = re.sub(r'<[^>]+>', '1', rule.rule)
        for method in sorted(rule.methods & {'POST', 'PUT'}):
            for body in bodies:
                # 502 is a route saying the model server is unreachable.
                if client.open(path, method=method, json=body).status_code == 500:
                    failed.append(f'{method} {rule.rule} {json.dumps(body)}')
    assert failed == []


def test_a_theme_can_still_be_asked_for_by_its_cozy_name(client):
    """A user theme may import cozy.css, the default's name before v2.0.0."""
    assert client.get('/themes/cozy.css').data == client.get('/themes/nanook.css').data
    with open(os.path.join(shared.THEMES_DIR, 'cozy.css'), 'w', encoding='utf-8') as handle:
        handle.write('/* mine */')
    assert client.get('/themes/cozy.css').data == b'/* mine */'
