"""Tests for persona CRUD + avatar upload."""

import json
import os
import sqlite3
from io import BytesIO

import pytest

from cozy import shared
import cozy.routes.personas as personas_module
from cozy.png_utils import make_minimal_png


class TestPersonaList:
    def test_default_persona_is_seeded(self, client):
        r = client.get('/api/personas')
        assert r.status_code == 200
        personas = r.get_json()
        assert len(personas) >= 1
        default = next(p for p in personas if p['is_default'])
        assert default['name'] == 'User'
        assert default['tagline'] == 'Change me!'
        assert default['avatar_url'] is None


class TestPersonaCRUD:
    def test_create_minimum_fields(self, client):
        r = client.post('/api/personas', json={'name': 'Alex'})
        assert r.status_code == 201
        body = r.get_json()
        assert body['name'] == 'Alex'
        assert body['is_default'] == 0

    def test_create_requires_name(self, client):
        r = client.post('/api/personas', json={'tagline': 'no name'})
        assert r.status_code == 400

    def test_update_persona(self, client, sample_persona):
        r = client.put(f'/api/personas/{sample_persona["id"]}', json={
            'name': 'Renamed',
            'tagline': 'new tagline',
            'description': 'updated desc',
        })
        assert r.status_code == 200
        body = r.get_json()
        assert body['name'] == 'Renamed'
        assert body['tagline'] == 'new tagline'
        assert body['description'] == 'updated desc'

    def test_update_with_empty_string_clears_tagline_and_description(self, client):
        created = client.post('/api/personas', json={
            'name': 'Clearable', 'tagline': 'old tag', 'description': 'old desc',
        }).get_json()
        r = client.put(f'/api/personas/{created["id"]}', json={
            'tagline': '', 'description': '',
        })
        assert r.status_code == 200
        body = r.get_json()
        assert body['tagline'] == ''
        assert body['description'] == ''
        # Omitting the keys leaves existing values untouched
        r = client.put(f'/api/personas/{created["id"]}', json={'name': 'Clearable 2'})
        body = r.get_json()
        assert body['tagline'] == ''
        assert body['name'] == 'Clearable 2'

    def test_update_ignores_non_string_tagline_and_description(self, client, sample_persona):
        r = client.put(f'/api/personas/{sample_persona["id"]}', json={
            'tagline': ['not', 'text'], 'description': {'bad': 1},
        })
        assert r.status_code == 200
        body = r.get_json()
        assert body['tagline'] == ''
        assert body['description'] == ''

    def test_update_404(self, client):
        r = client.put('/api/personas/99999', json={'name': 'Ghost'})
        assert r.status_code == 404

    def test_delete_persona(self, client, sample_persona):
        r = client.delete(f'/api/personas/{sample_persona["id"]}')
        assert r.status_code == 200
        rows = client.get('/api/personas').get_json()
        assert all(p['id'] != sample_persona['id'] for p in rows)

    def test_cannot_delete_default_persona(self, client):
        personas = client.get('/api/personas').get_json()
        default = next(p for p in personas if p['is_default'])
        r = client.delete(f'/api/personas/{default["id"]}')
        assert r.status_code == 400

    def test_delete_404(self, client):
        r = client.delete('/api/personas/99999')
        assert r.status_code == 404


class TestPersonaAvatar:
    def test_upload_avatar_writes_file_and_sets_url(self, client, sample_persona):
        r = client.post(
            f'/api/personas/{sample_persona["id"]}/avatar',
            data={'avatar': (BytesIO(make_minimal_png()), 'a.png', 'image/png')},
            content_type='multipart/form-data',
        )
        assert r.status_code == 200
        body = r.get_json()
        assert body['avatar_url']
        assert body['avatar_url'].startswith('/personas/')
        # File exists in PERSONAS_DIR (URL has a ?v=updated_at cache key)
        filename = body['avatar_url'].rsplit('/', 1)[-1].split('?', 1)[0]
        assert os.path.exists(os.path.join(shared.PERSONAS_DIR, filename))

    def test_upload_replaces_old_avatar_file(self, client, sample_persona):
        client.post(
            f'/api/personas/{sample_persona["id"]}/avatar',
            data={'avatar': (BytesIO(make_minimal_png()), 'first.png', 'image/png')},
            content_type='multipart/form-data',
        )
        # Listing PERSONAS_DIR should yield exactly one file for this persona
        files_after_first = os.listdir(shared.PERSONAS_DIR)
        client.post(
            f'/api/personas/{sample_persona["id"]}/avatar',
            data={'avatar': (BytesIO(make_minimal_png()), 'second.jpg', 'image/jpeg')},
            content_type='multipart/form-data',
        )
        files_after_second = os.listdir(shared.PERSONAS_DIR)
        # The old .png goes once the new file has landed
        assert len(files_after_second) == 1
        assert files_after_second != files_after_first

    def test_a_failed_upload_keeps_the_old_avatar(self, client, sample_persona, monkeypatch):
        """The old picture used to be deleted before the new one was saved, so
        a full disk left the persona pointing at a file that was gone."""
        url = f'/api/personas/{sample_persona["id"]}/avatar'
        old = make_minimal_png()
        client.post(url, data={'avatar': (BytesIO(old), 'first.png', 'image/png')},
                    content_type='multipart/form-data')
        real_open = open

        def full_disk(path, mode='r', *args, **kwargs):
            if 'w' in mode:
                raise OSError(28, 'No space left on device')
            return real_open(path, mode, *args, **kwargs)

        monkeypatch.setattr(shared, 'open', full_disk, raising=False)
        for name in ('second.jpg', 'second.png'):      # a new name, then the same one
            r = client.post(url, data={'avatar': (BytesIO(b'new picture'), name, 'image/png')},
                            content_type='multipart/form-data')
            assert r.status_code == 500
        assert os.listdir(shared.PERSONAS_DIR) == [f'{sample_persona["id"]}.png']
        with real_open(os.path.join(shared.PERSONAS_DIR, f'{sample_persona["id"]}.png'), 'rb') as f:
            assert f.read() == old
        persona = next(p for p in client.get('/api/personas').get_json()
                       if p['id'] == sample_persona['id'])
        assert '.png' in persona['avatar_url']

    def test_upload_rejects_disallowed_format(self, client, sample_persona):
        r = client.post(
            f'/api/personas/{sample_persona["id"]}/avatar',
            data={'avatar': (BytesIO(b'data'), 'bad.exe', 'application/octet-stream')},
            content_type='multipart/form-data',
        )
        assert r.status_code == 400

    def test_upload_no_file_rejected(self, client, sample_persona):
        r = client.post(
            f'/api/personas/{sample_persona["id"]}/avatar',
            data={}, content_type='multipart/form-data',
        )
        assert r.status_code == 400

    def test_upload_404_for_unknown_persona(self, client):
        r = client.post(
            '/api/personas/99999/avatar',
            data={'avatar': (BytesIO(make_minimal_png()), 'a.png', 'image/png')},
            content_type='multipart/form-data',
        )
        assert r.status_code == 404

    def test_delete_persona_removes_avatar_file(self, client, sample_persona):
        # Upload an avatar
        client.post(
            f'/api/personas/{sample_persona["id"]}/avatar',
            data={'avatar': (BytesIO(make_minimal_png()), 'a.png', 'image/png')},
            content_type='multipart/form-data',
        )
        files_before = os.listdir(shared.PERSONAS_DIR)
        assert len(files_before) == 1

        client.delete(f'/api/personas/{sample_persona["id"]}')
        files_after = os.listdir(shared.PERSONAS_DIR)
        assert len(files_after) == 0

    def test_delete_succeeds_when_avatar_is_already_missing(self, client, sample_persona):
        uploaded = client.post(
            f'/api/personas/{sample_persona["id"]}/avatar',
            data={'avatar': (BytesIO(make_minimal_png()), 'a.png', 'image/png')},
            content_type='multipart/form-data',
        ).get_json()
        filename = uploaded['avatar_url'].rsplit('/', 1)[-1].split('?', 1)[0]
        os.remove(os.path.join(shared.PERSONAS_DIR, filename))

        r = client.delete(f'/api/personas/{sample_persona["id"]}')

        assert r.status_code == 200
        with shared.get_db() as conn:
            row = conn.execute(
                'SELECT id FROM personas WHERE id=?',
                (sample_persona['id'],),
            ).fetchone()
        assert row is None

    def test_delete_failure_preserves_database_row(self, client, sample_persona, monkeypatch):
        client.post(
            f'/api/personas/{sample_persona["id"]}/avatar',
            data={'avatar': (BytesIO(make_minimal_png()), 'a.png', 'image/png')},
            content_type='multipart/form-data',
        )

        def deny_remove(_path):
            raise PermissionError('read-only filesystem')

        monkeypatch.setattr(personas_module.os, 'remove', deny_remove)

        r = client.delete(f'/api/personas/{sample_persona["id"]}')

        assert r.status_code == 500
        with shared.get_db() as conn:
            row = conn.execute(
                'SELECT id FROM personas WHERE id=?',
                (sample_persona['id'],),
            ).fetchone()
        assert row is not None


class TestChatPersona:
    """`chats.persona_id` — the persona follows the conversation, not the browser."""

    def _chat(self, client, character_id, chat_id):
        rows = client.get(f'/api/characters/{character_id}/chats').get_json()
        return next(c for c in rows if c['id'] == chat_id)

    def test_new_chat_has_no_persona(self, client, sample_character, sample_chat):
        assert self._chat(client, sample_character['id'], sample_chat['id'])['persona_id'] is None

    def test_first_open_remembers_the_speaker_without_counting_as_a_chat_edit(
        self, client, sample_chat, sample_persona
    ):
        chat_id = sample_chat['id']
        version = client.post('/api/personas', json={
            'version_of': sample_persona['id'], 'version_name': 'Guard',
        }).get_json()
        other = client.post('/api/personas', json={'name': 'Sam'}).get_json()
        client.put(f'/api/chats/{chat_id}', json={
            'scene_persona_ids': [sample_persona['id'], other['id']],
        })
        with shared.get_db() as conn:
            conn.execute("UPDATE chats SET updated_at='2020-01-01 00:00:00' WHERE id=?", (chat_id,))

        # A stale id is ignored. Once a valid version is saved, a late
        # open can't replace it or take the other persona out of the scene.
        for speaker in (99999, version['id'], other['id']):
            response = client.post(f'/api/chats/{chat_id}/opened', json={'persona_id': speaker})
            assert response.status_code == 200
        chat = self._chat(client, sample_chat['character_id'], chat_id)
        assert chat['persona_id'] == version['id']
        assert chat['scene_persona_ids'] == [other['id']]
        assert chat['updated_at'] == '2020-01-01 00:00:00'

    def test_user_message_records_persona_on_chat(
        self, client, sample_character, sample_chat, sample_persona
    ):
        r = client.post(f'/api/chats/{sample_chat["id"]}/messages', json={
            'role': 'user', 'content': 'Hello', 'persona_id': sample_persona['id'],
        })
        assert r.status_code == 201
        chat = self._chat(client, sample_character['id'], sample_chat['id'])
        assert chat['persona_id'] == sample_persona['id']

    def test_character_reply_leaves_chat_persona_alone(
        self, client, sample_character, sample_chat, sample_persona
    ):
        client.post(f'/api/chats/{sample_chat["id"]}/messages', json={
            'role': 'user', 'content': 'Hello', 'persona_id': sample_persona['id'],
        })
        client.post(f'/api/chats/{sample_chat["id"]}/messages', json={
            'role': 'character', 'content': 'Hi there',
        })
        chat = self._chat(client, sample_character['id'], sample_chat['id'])
        assert chat['persona_id'] == sample_persona['id']

    def test_update_chat_sets_and_clears_persona(
        self, client, sample_character, sample_chat, sample_persona
    ):
        r = client.put(f'/api/chats/{sample_chat["id"]}', json={
            'persona_id': sample_persona['id'],
        })
        assert r.status_code == 200
        assert r.get_json()['persona_id'] == sample_persona['id']

        r = client.put(f'/api/chats/{sample_chat["id"]}', json={'persona_id': None})
        assert r.status_code == 200
        assert r.get_json()['persona_id'] is None

    def test_update_chat_leaves_persona_alone_when_omitted(
        self, client, sample_chat, sample_persona
    ):
        client.put(f'/api/chats/{sample_chat["id"]}', json={'persona_id': sample_persona['id']})
        r = client.put(f'/api/chats/{sample_chat["id"]}', json={'name': 'Renamed'})
        assert r.get_json()['persona_id'] == sample_persona['id']

    def test_update_chat_rejects_unknown_persona(self, client, sample_chat):
        r = client.put(f'/api/chats/{sample_chat["id"]}', json={'persona_id': 99999})
        assert r.status_code == 404

    def test_update_chat_rejects_non_integer_persona(self, client, sample_chat):
        r = client.put(f'/api/chats/{sample_chat["id"]}', json={'persona_id': 'me'})
        assert r.status_code == 400

    def test_fork_carries_persona_to_the_new_chat(
        self, client, sample_character, sample_chat, sample_persona
    ):
        msg = client.post(f'/api/chats/{sample_chat["id"]}/messages', json={
            'role': 'user', 'content': 'Hello', 'persona_id': sample_persona['id'],
        }).get_json()
        r = client.post(f'/api/chats/{sample_chat["id"]}/fork?message_id={msg["id"]}')
        assert r.status_code == 201
        forked = self._chat(client, sample_character['id'], r.get_json()['id'])
        assert forked['persona_id'] == sample_persona['id']


class TestChatScene:
    """The API returns ordered scene memberships as scene_persona_ids."""

    def _put(self, client, chat_id, scene):
        return client.put(f'/api/chats/{chat_id}', json={'scene_persona_ids': scene})

    def _listed(self, client, character_id, chat_id):
        rows = client.get(f'/api/characters/{character_id}/chats').get_json()
        return next(c for c in rows if c['id'] == chat_id)['scene_persona_ids']

    def test_a_new_chat_has_nobody_else_in_it(self, client, sample_character, sample_chat):
        assert sample_chat['scene_persona_ids'] == []
        assert self._listed(client, sample_character['id'], sample_chat['id']) == []

    def test_update_stores_the_list_without_repeats_or_strangers(
        self, client, sample_character, sample_chat, sample_persona
    ):
        other = client.post('/api/personas', json={'name': 'Sam'}).get_json()
        r = self._put(client, sample_chat['id'], [other['id'], sample_persona['id'], other['id'], 99999])
        assert r.status_code == 200
        assert r.get_json()['scene_persona_ids'] == [other['id'], sample_persona['id']]
        assert self._listed(client, sample_character['id'], sample_chat['id']) == [other['id'], sample_persona['id']]

    def test_stale_scene_ids_are_ignored_with_a_speaker_selected(self, client, sample_chat, sample_persona):
        guest = client.post('/api/personas', json={'name': 'Sam'}).get_json()
        saved = client.put(f'/api/chats/{sample_chat["id"]}', json={
            'persona_id': sample_persona['id'],
            'scene_persona_ids': [99999, guest['id'], sample_persona['id']],
        })
        assert saved.status_code == 200
        assert saved.get_json()['scene_persona_ids'] == [guest['id']]

    def test_a_persona_is_in_the_scene_only_once_even_when_switching_versions(
        self, client, sample_chat, sample_persona
    ):
        version = client.post('/api/personas', json={
            'version_of': sample_persona['id'], 'version_name': 'Guard'
        }).get_json()
        chat = sample_chat['id']
        for change in ('switch', 'speak'):
            client.put(f'/api/chats/{chat}', json={'persona_id': None})
            saved = self._put(client, chat, [version['id'], sample_persona['id']]).get_json()
            assert saved['scene_persona_ids'] == [version['id']]
            if change == 'switch':
                client.put(f'/api/chats/{chat}', json={'persona_id': sample_persona['id']})
            else:
                client.post(f'/api/chats/{chat}/messages', json={
                    'role': 'user', 'content': 'Hello', 'persona_id': sample_persona['id'],
                })
            assert self._listed(client, sample_chat['character_id'], chat) == []

    def test_update_rejects_anything_but_a_list_of_ids(self, client, sample_chat):
        for bad in ['1,2', [1, 'Sam'], [True], {'id': 1}]:
            assert self._put(client, sample_chat['id'], bad).status_code == 400, bad

    def test_fork_carries_the_scene_to_the_new_chat(self, client, sample_chat, sample_persona):
        self._put(client, sample_chat['id'], [sample_persona['id']])
        msg = client.post(f'/api/chats/{sample_chat["id"]}/messages', json={
            'role': 'user', 'content': 'Hello',
        }).get_json()
        forked = client.post(f'/api/chats/{sample_chat["id"]}/fork?message_id={msg["id"]}').get_json()
        assert forked['scene_persona_ids'] == [sample_persona['id']]


class TestDeletedPersonaName:
    """A message holds its persona's id, so the name has to outlive the row."""

    def _send(self, client, chat_id, persona_id):
        r = client.post(f'/api/chats/{chat_id}/messages', json={
            'role': 'user', 'content': 'Hello', 'persona_id': persona_id,
        })
        assert r.status_code == 201
        return r.get_json()

    def test_messages_keep_the_name_of_a_deleted_persona(
        self, client, sample_chat, sample_persona
    ):
        self._send(client, sample_chat['id'], sample_persona['id'])
        assert client.delete(f'/api/personas/{sample_persona["id"]}').status_code == 200

        listed = client.get(f'/api/chats/{sample_chat["id"]}/messages').get_json()
        assert listed[0]['persona_name'] == 'TestUser'
        assert listed[0]['persona_id'] == sample_persona['id']

    def test_a_live_persona_still_shows_its_current_name(
        self, client, sample_chat, sample_persona
    ):
        self._send(client, sample_chat['id'], sample_persona['id'])
        client.put(f'/api/personas/{sample_persona["id"]}', json={'name': 'Renamed'})

        listed = client.get(f'/api/chats/{sample_chat["id"]}/messages').get_json()
        assert listed[0]['persona_name'] == 'Renamed'

    def test_an_export_names_the_deleted_persona(self, client, sample_chat, sample_persona):
        self._send(client, sample_chat['id'], sample_persona['id'])
        client.delete(f'/api/personas/{sample_persona["id"]}')

        lines = [
            json.loads(line) for line in
            client.get(f'/api/chats/{sample_chat["id"]}/export').get_data(as_text=True).splitlines()
        ]
        assert lines[0]['user_name'] == 'TestUser'
        assert lines[1]['name'] == 'TestUser'

    def test_a_fork_made_afterwards_keeps_the_name(self, client, sample_chat, sample_persona):
        msg = self._send(client, sample_chat['id'], sample_persona['id'])
        client.delete(f'/api/personas/{sample_persona["id"]}')

        fork = client.post(f'/api/chats/{sample_chat["id"]}/fork?message_id={msg["id"]}').get_json()
        listed = client.get(f'/api/chats/{fork["id"]}/messages').get_json()
        assert listed[0]['persona_name'] == 'TestUser'


class TestPersonaVersions:
    """The API exposes a version id, with family_id naming its shared persona."""

    def _version(self, client, of, **fields):
        r = client.post('/api/personas', json={
            'version_of': of['id'], 'version_name': 'Fantasy', **fields,
        })
        assert r.status_code == 201
        return r.get_json()

    def _get(self, client, persona_id):
        return next(p for p in client.get('/api/personas').get_json() if p['id'] == persona_id)

    def _upload(self, client, persona_id, name='a.png'):
        return client.post(
            f'/api/personas/{persona_id}/avatar',
            data={'avatar': (BytesIO(make_minimal_png()), name, 'image/png')},
            content_type='multipart/form-data',
        ).get_json()

    def test_a_persona_alone_is_its_own_family(self, client, sample_persona):
        assert sample_persona['family_id'] == sample_persona['id']
        assert sample_persona['version_name'] == ''

    def test_a_version_joins_the_family_and_names_the_original(self, client, sample_persona):
        version = self._version(client, sample_persona, tagline='Knight', description='In armour.')
        assert version['family_id'] == sample_persona['id']
        assert version['version_name'] == 'Fantasy'
        assert (version['tagline'], version['description']) == ('Knight', 'In armour.')
        assert self._get(client, sample_persona['id'])['version_name'] == sample_persona['tagline']

    def test_only_an_unnamed_persona_without_a_tagline_falls_back_to_original(self, client):
        luna = client.post('/api/personas', json={'name': 'Luna'}).get_json()
        assert client.post('/api/personas', json={
            'version_of': luna['id'], 'version_name': 'original',
        }).status_code == 409
        self._version(client, luna)
        assert self._get(client, luna['id'])['version_name'] == 'Original'

    def test_more_versions_leave_a_user_edited_label_alone(self, client, sample_persona):
        self._version(client, sample_persona)
        client.put(f'/api/personas/{sample_persona["id"]}', json={'version_name': 'Captain'})
        self._version(client, sample_persona, version_name='Guard')
        original = self._get(client, sample_persona['id'])
        assert original['version_name'] == 'Captain'
        assert original['tagline'] == sample_persona['tagline']

    def test_a_version_of_a_version_joins_the_same_family(self, client, sample_persona):
        first = self._version(client, sample_persona)
        second = self._version(client, first, version_name='Sci-fi')
        assert second['family_id'] == sample_persona['id']
        # Only an original that had no name of its own is given one.
        assert self._get(client, first['id'])['version_name'] == 'Fantasy'

    def test_the_default_personas_version_hands_the_default_on(self, client):
        default = next(p for p in client.get('/api/personas').get_json() if p['is_default'])
        fantasy = self._version(client, default)
        scifi = self._version(client, default, version_name='Sci-fi')
        assert client.delete(f'/api/personas/{default["id"]}').status_code == 200
        assert self._get(client, fantasy['id'])['is_default'] == 1
        assert self._get(client, scifi['id'])['is_default'] == 0
        # The last version of it is the default persona, which stays.
        client.delete(f'/api/personas/{scifi["id"]}')
        assert client.delete(f'/api/personas/{fantasy["id"]}').status_code == 400

    def test_a_deleted_versions_chats_speak_as_another_version(self, client, sample_persona, sample_chat):
        fantasy = self._version(client, sample_persona)
        client.put(f'/api/chats/{sample_chat["id"]}', json={'persona_id': fantasy['id']})
        client.delete(f'/api/personas/{fantasy["id"]}')
        chats = client.get(f'/api/characters/{sample_chat["character_id"]}/chats').get_json()
        assert chats[0]['persona_id'] == sample_persona['id']

    def test_a_version_of_what_is_no_persona_id_is_not_found(self, client, sample_persona):
        for no_id in ('abc', [sample_persona['id']], True, str(sample_persona['id']), 10 ** 30):
            r = client.post('/api/personas', json={'name': 'TestUser', 'version_of': no_id, 'version_name': 'Fantasy'})
            assert r.status_code == 404

    def test_a_version_needs_a_name_and_a_persona_that_exists(self, client, sample_persona):
        r = client.post('/api/personas', json={'name': 'TestUser', 'version_of': sample_persona['id']})
        assert r.status_code == 400
        r = client.post('/api/personas', json={'name': 'X', 'version_of': 99999, 'version_name': 'A'})
        assert r.status_code == 404
        assert self._get(client, sample_persona['id'])['version_name'] == ''

    def test_version_writes_cannot_rename_the_persona(self, client, sample_persona):
        version = self._version(client, sample_persona, name='Stale', tagline='Knight')
        assert version['name'] == sample_persona['name']
        edited = client.put(f'/api/personas/{version["id"]}', json={
            'name': 'Wrong', 'version_name': 'High fantasy', 'description': 'A royal guard.',
        }).get_json()
        assert edited['name'] == sample_persona['name']
        assert edited['version_name'] == 'High fantasy'
        assert edited['description'] == 'A royal guard.'
        assert edited['tagline'] == 'Knight'
        original = self._get(client, sample_persona['id'])
        assert original['name'] == sample_persona['name']
        assert original['description'] == sample_persona['description']
        assert original['version_name'] == sample_persona['tagline']

    def test_editing_shared_name_preserves_version_labels(self, client, sample_persona):
        version = self._version(client, sample_persona)
        other = client.post('/api/personas', json={'name': 'Bystander'}).get_json()
        client.put(f'/api/personas/{version["id"]}', json={'name': 'Renamed'})
        assert self._get(client, sample_persona['id'])['name'] == 'Renamed'
        assert self._get(client, version['id'])['name'] == 'Renamed'
        assert self._get(client, version['id'])['version_name'] == 'Fantasy'
        assert self._get(client, sample_persona['id'])['version_name'] == sample_persona['tagline']
        assert self._get(client, other['id'])['name'] == 'Bystander'

    def test_an_empty_version_name_keeps_the_old_one(self, client, sample_persona):
        version = self._version(client, sample_persona)
        client.put(f'/api/personas/{version["id"]}', json={'version_name': '  '})
        assert self._get(client, version['id'])['version_name'] == 'Fantasy'

    def test_versions_share_one_picture(self, client, sample_persona):
        self._upload(client, sample_persona['id'])
        version = self._version(client, sample_persona)
        assert version['avatar_url'].split('?')[0] == f'/personas/{sample_persona["id"]}.png'
        # A new picture given to any version is every version's.
        self._upload(client, version['id'], 'b.jpg')
        assert os.listdir(shared.PERSONAS_DIR) == [f'{sample_persona["id"]}.jpg']
        assert self._get(client, sample_persona['id'])['avatar_url'].split('?')[0].endswith('.jpg')

    def test_deleting_a_version_keeps_the_picture_the_others_show(self, client, sample_persona):
        self._upload(client, sample_persona['id'])
        version = self._version(client, sample_persona)
        # Even the original can go: the rest are still one family.
        client.delete(f'/api/personas/{sample_persona["id"]}')
        assert len(os.listdir(shared.PERSONAS_DIR)) == 1
        third = self._version(client, version, version_name='Sci-fi')
        assert third['family_id'] == version['family_id'] == sample_persona['id']
        client.delete(f'/api/personas/{version["id"]}')
        client.delete(f'/api/personas/{third["id"]}')
        assert os.listdir(shared.PERSONAS_DIR) == []

    def test_foreign_keys_cascade_even_without_the_route(self, client, sample_persona, sample_chat):
        version = self._version(client, sample_persona)
        client.put(f'/api/chats/{sample_chat["id"]}', json={'persona_id': version['id']})
        with shared.get_db() as conn:
            assert conn.execute('SELECT COUNT(*) FROM personas').fetchone()[0] == 2
            assert conn.execute('SELECT COUNT(*) FROM persona_versions').fetchone()[0] == 3
            conn.execute('DELETE FROM personas WHERE id=?', (version['family_id'],))
            assert conn.execute('SELECT COUNT(*) FROM persona_versions').fetchone()[0] == 1
            assert conn.execute('SELECT persona_id FROM chats').fetchone()[0] is None
            assert not conn.execute('PRAGMA foreign_key_check').fetchall()
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute('INSERT INTO persona_versions (persona_id) VALUES (99999)')

    def test_labels_are_unique_within_the_persona(self, client, sample_persona):
        def add(label):
            return client.post('/api/personas', json={'version_of': sample_persona['id'], 'version_name': label})
        assert add(' adventurer ').status_code == 409
        assert self._get(client, sample_persona['id'])['version_name'] == ''
        fantasy = self._version(client, sample_persona)
        assert add(' fantasy ').status_code == 409
        assert client.put(f'/api/personas/{fantasy["id"]}', json={'version_name': 'Adventurer'}).status_code == 409
        assert self._get(client, fantasy['id'])['version_name'] == 'Fantasy'
        other = client.post('/api/personas', json={'name': 'Sam'}).get_json()
        assert self._version(client, other)['version_name'] == 'Fantasy'
        with shared.get_db() as conn, pytest.raises(sqlite3.IntegrityError):
            conn.execute('INSERT INTO persona_versions (persona_id, version_name) VALUES (?,?)',
                         (fantasy['family_id'], 'FANTASY'))

    def test_deleting_a_persona_clears_every_version_but_keeps_chat_history(
        self, client, sample_persona, sample_chat
    ):
        self._version(client, sample_persona)
        # The parent id and first speaker id may now be different.
        luna = client.post('/api/personas', json={'name': 'Luna'}).get_json()
        guard = self._version(client, luna)
        self._upload(client, guard['id'])
        chat = f'/api/chats/{sample_chat["id"]}'
        for speaker in (luna, guard):
            client.post(chat + '/messages', json={'role': 'user', 'content': 'Hi', 'persona_id': speaker['id']})
        other_chat = client.post(f'/api/characters/{sample_chat["character_id"]}/chats', json={}).get_json()
        client.put(f'/api/chats/{other_chat["id"]}', json={'scene_persona_ids': [guard['id'], sample_persona['id']]})
        url = f'/api/persona-families/{luna["family_id"]}'
        assert client.delete(url).status_code == 200
        assert client.delete(url).status_code == 404
        assert os.listdir(shared.PERSONAS_DIR) == []
        assert all(p['family_id'] != luna['family_id'] for p in client.get('/api/personas').get_json())
        messages = client.get(chat + '/messages').get_json()
        assert [(m['persona_id'], m['persona_name']) for m in messages] == [(luna['id'], 'Luna'), (guard['id'], 'Luna')]
        chats = client.get(f'/api/characters/{sample_chat["character_id"]}/chats').get_json()
        assert chats[0]['persona_id'] is None
        assert chats[1]['scene_persona_ids'] == [sample_persona['id']]
        assert client.post(chat + '/messages', json={
            'role': 'user', 'content': 'From a stale tab', 'persona_id': guard['id'],
        }).status_code == 404

    def test_default_family_cannot_be_deleted_even_with_versions(self, client):
        default = client.get('/api/personas').get_json()[0]
        self._version(client, default)
        assert client.delete(f'/api/persona-families/{default["family_id"]}').status_code == 400
        assert len(client.get('/api/personas').get_json()) == 2

    def test_a_failed_family_delete_rolls_back_versions_and_chats(
        self, client, sample_persona, sample_chat, monkeypatch
    ):
        version = self._version(client, sample_persona)
        self._upload(client, version['id'])
        client.put(f'/api/chats/{sample_chat["id"]}', json={'persona_id': version['id']})

        def deny_remove(_path):
            raise PermissionError('read-only filesystem')

        monkeypatch.setattr(personas_module.os, 'remove', deny_remove)
        assert client.delete(f'/api/persona-families/{version["family_id"]}').status_code == 500
        with shared.get_db() as conn:
            assert conn.execute('SELECT persona_id FROM chats').fetchone()[0] == version['id']
            assert conn.execute('SELECT COUNT(*) FROM persona_versions WHERE persona_id=?',
                                (version['family_id'],)).fetchone()[0] == 2
