import io
import json
import os
import shutil
import sqlite3
import tempfile
import zipfile

import app as app_module
from nanook import schema, shared
from nanook.png_utils import make_minimal_png
from nanook.routes.settings import BACKUP_MANIFEST
from nanook.schema import BASELINE_VERSION, before_update_path, database_version


def create_character(client, name):
    r = client.post('/api/characters', data={
        'data': json.dumps({'name': name}),
        'image': (io.BytesIO(make_minimal_png()), f'{name}.png', 'image/png'),
    }, content_type='multipart/form-data')
    assert r.status_code == 201, r.get_json()
    return r.get_json()


def download_backup(client):
    r = client.get('/api/backup')
    assert r.status_code == 200
    return zipfile.ZipFile(io.BytesIO(r.data))


def restore(client, data, filename='backup.zip'):
    return client.post(
        '/api/backup/restore',
        data={'file': (io.BytesIO(data), filename)},
        content_type='multipart/form-data',
    )


def make_backup_bytes(members, manifest=None):
    """Build an archive by hand, so a test can bend one part of a real one."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        if manifest is not None:
            archive.writestr(BACKUP_MANIFEST, json.dumps(manifest))
        for name, content in members.items():
            archive.writestr(name, content)
    return buffer.getvalue()


class TestBackupDownload:
    def test_backup_holds_manifest_database_and_data_files(self, client):
        create_character(client, 'Backed Up')
        with open(os.path.join(shared.THEMES_DIR, 'mine.css'), 'w', encoding='utf-8') as handle:
            handle.write('body { color: red; }')

        with download_backup(client) as archive:
            names = archive.namelist()
            manifest = json.loads(archive.read(BACKUP_MANIFEST))
            database = archive.read(os.path.basename(shared.DATABASE))

        assert manifest['app'] == 'nanook'
        assert manifest['schema_version'] == database_version()
        assert database.startswith(b'SQLite format 3')
        assert 'themes/mine.css' in names
        assert any(name.startswith('characters/') for name in names)

    def test_the_download_is_not_resumable(self, client):
        """Every request builds a different archive, so a client must not be
        invited to fetch it in pieces: Chrome splits a download of a few
        megabytes across parallel range requests, and stitching two archives
        together produces a zip that fails its own CRCs."""
        r = client.get('/api/backup')
        assert r.headers['Accept-Ranges'] == 'none'
        assert 'ETag' not in r.headers
        assert r.headers['Cache-Control'] == 'no-store'

        ranged = client.get('/api/backup', headers={'Range': 'bytes=0-99'})
        assert ranged.status_code == 200
        assert 'Content-Range' not in ranged.headers
        assert len(ranged.data) == int(ranged.headers['Content-Length'])

    def test_the_temporary_archive_does_not_outlive_the_response(self, client, monkeypatch):
        # HEAD never starts the stream. A disconnected GET may read just one chunk.
        temporary_file = tempfile.TemporaryFile
        for method in (client.get, client.head):
            archive = temporary_file()
            monkeypatch.setattr(tempfile, 'TemporaryFile', lambda: archive)
            with method('/api/backup') as response:
                assert response.status_code == 200
            assert archive.closed

    def test_thumbnail_cache_is_left_out(self, client):
        with open(os.path.join(shared.THUMBS_DIR, 'cached.webp'), 'wb') as handle:
            handle.write(b'not really a thumbnail')
        with download_backup(client) as archive:
            assert not [n for n in archive.namelist() if n.startswith('thumbs/')]


    def test_the_copy_from_before_the_last_migration_is_left_out(self, client):
        # An older database, and one that still holds the sign-in secret.
        copy_path = before_update_path()
        assert os.path.dirname(copy_path) == shared.DATA_DIR
        with open(copy_path, 'wb') as handle:
            handle.write(b'an older database')
        with download_backup(client) as archive:
            assert os.path.basename(copy_path) not in archive.namelist()
        storage = client.get('/api/storage-stats').get_json()
        assert storage['categories']['other']['files'] == 0


class TestBackupRestore:
    def test_restore_replaces_the_data_directory(self, client):
        create_character(client, 'In The Backup')
        backup = client.get('/api/backup').data

        # Everything below is created after the snapshot, so a restore must
        # take it all away again.
        create_character(client, 'Added Later')
        stray = os.path.join(shared.THEMES_DIR, 'later.css')
        with open(stray, 'w', encoding='utf-8') as handle:
            handle.write('body {}')

        r = restore(client, backup)
        assert r.status_code == 200

        names = [c['name'] for c in client.get('/api/characters').get_json()]
        assert names == ['In The Backup']
        assert not os.path.exists(stray)
        # The standard directories exist again even though nothing filled them.
        for directory in (shared.CHARACTERS_DIR, shared.PERSONAS_DIR,
                          shared.THEMES_DIR, shared.THUMBS_DIR):
            assert os.path.isdir(directory)

    def test_restore_rejects_a_newer_schema_version(self, client):
        body = make_backup_bytes(
            {os.path.basename(shared.DATABASE): b'SQLite format 3\x00'},
            manifest={'app': 'nanook', 'schema_version': database_version() + 1},
        )
        r = restore(client, body)
        assert r.status_code == 409
        assert 'newer version of Nanook' in r.get_json()['error']

    def test_restore_rejects_a_backup_from_before_the_baseline(self, client):
        create_character(client, 'Still Here')
        body = make_backup_bytes(
            {os.path.basename(shared.DATABASE): b'SQLite format 3\x00'},
            manifest={'app': 'nanook', 'schema_version': BASELINE_VERSION - 1},
        )
        r = restore(client, body)
        assert r.status_code == 409
        assert 'older version of Nanook' in r.get_json()['error']
        names = [c['name'] for c in client.get('/api/characters').get_json()]
        assert names == ['Still Here']

    def test_restore_rejects_files_that_are_not_backups(self, client):
        assert restore(client, b'this is not a zip').status_code == 400
        no_manifest = make_backup_bytes({'nanook_chat.db': b'SQLite format 3\x00'})
        assert restore(client, no_manifest).status_code == 400
        no_database = make_backup_bytes(
            {'themes/mine.css': b'body {}'},
            manifest={'app': 'nanook', 'schema_version': BASELINE_VERSION},
        )
        assert restore(client, no_database).status_code == 400

    def test_restore_refuses_paths_that_escape_the_data_directory(self, client):
        body = make_backup_bytes(
            {
                os.path.basename(shared.DATABASE): b'SQLite format 3\x00',
                '../escaped.txt': b'nope',
            },
            manifest={'app': 'nanook', 'schema_version': BASELINE_VERSION},
        )
        r = restore(client, body)
        assert r.status_code == 400
        assert not os.path.exists(os.path.join(os.path.dirname(shared.DATA_DIR), 'escaped.txt'))

    def test_restore_refuses_a_database_naming_files_outside_the_data_directory(self, client):
        """Every route joins these names onto its folder and reads, writes or
        deletes the result, so one that climbs out reached any file Nanook could:
        the card export sent it back and Delete removed it."""
        keeper = create_character(client, 'Still Here')
        persona = client.post('/api/personas', json={'name': 'Mine'}).get_json()
        outside = os.path.join(os.path.dirname(shared.DATA_DIR), 'outside.txt')
        with open(outside, 'w', encoding='utf-8') as handle:
            handle.write('not Nanook\'s to touch')
        backup = download_backup(client)
        climbing = os.path.relpath(outside, shared.CHARACTERS_DIR)
        poisons = [
            ("UPDATE characters SET filename = ? WHERE id = ?", (climbing, keeper['id'])),
            ("UPDATE characters SET filename = ? WHERE id = ?", (outside, keeper['id'])),
            ("UPDATE characters SET filename = ? WHERE id = ?", (os.path.join('sub', 'card.png'), keeper['id'])),
            ("UPDATE characters SET filename = ? WHERE id = ?", ('..', keeper['id'])),
            ("UPDATE characters SET filename = ? WHERE id = ?", (b'card.png', keeper['id'])),
            ("UPDATE personas SET avatar_path = ? WHERE id = ?", (climbing, persona['id'])),
            ("DROP TABLE personas", ()),
        ]
        for statement, values in poisons:
            members = {name: backup.read(name) for name in backup.namelist() if name != BACKUP_MANIFEST}
            with tempfile.TemporaryDirectory() as folder:
                poisoned = os.path.join(folder, 'poisoned.db')
                with open(poisoned, 'wb') as handle:
                    handle.write(members[os.path.basename(shared.DATABASE)])
                connection = sqlite3.connect(poisoned)
                connection.execute(statement, values)
                connection.commit()
                connection.close()
                with open(poisoned, 'rb') as handle:
                    members[os.path.basename(shared.DATABASE)] = handle.read()
            r = restore(client, make_backup_bytes(members, manifest=json.loads(backup.read(BACKUP_MANIFEST))))
            assert r.status_code == 400, (statement, values)
            # Nothing was swapped in, so the routes still act on Nanook's own files.
            export = client.get(f'/api/characters/{keeper["id"]}/export?fmt=png')
            assert export.data.startswith(b'\x89PNG'), (statement, values)
        assert client.delete(f'/api/characters/{keeper["id"]}').status_code == 200
        assert client.delete(f'/api/personas/{persona["id"]}').status_code == 200
        with open(outside, encoding='utf-8') as handle:
            assert handle.read() == 'not Nanook\'s to touch'
        # The same archive untouched still restores, so the check isn't refusing everything.
        members = {name: backup.read(name) for name in backup.namelist() if name != BACKUP_MANIFEST}
        assert restore(client, make_backup_bytes(members, manifest=json.loads(backup.read(BACKUP_MANIFEST)))).status_code == 200

    def test_an_unreadable_database_is_refused_before_anything_is_deleted(self, client):
        """The check that matters: a broken archive must not cost the user the
        data they already have."""
        create_character(client, 'Still Here')
        body = make_backup_bytes(
            {os.path.basename(shared.DATABASE): b'not a database at all'},
            manifest={'app': 'nanook', 'schema_version': BASELINE_VERSION},
        )
        r = restore(client, body)
        assert r.status_code == 400
        names = [c['name'] for c in client.get('/api/characters').get_json()]
        assert names == ['Still Here']

    def test_a_database_nanook_cannot_open_is_refused_before_anything_is_deleted(self, client):
        """An empty file opens in SQLite as a database with nothing in it, and
        so does any other app's. Either got past the check, the old data was
        deleted, and then init_db() refused what had replaced it."""
        create_character(client, 'Still Here')
        with tempfile.TemporaryDirectory() as folder:
            other = os.path.join(folder, 'other.db')
            connection = sqlite3.connect(other)
            connection.execute('CREATE TABLE notes (body TEXT)')
            connection.commit()
            connection.close()
            with open(other, 'rb') as f:
                another_apps = f.read()
        for database in (b'', another_apps):
            body = make_backup_bytes(
                {os.path.basename(shared.DATABASE): database},
                manifest={'app': 'nanook', 'schema_version': BASELINE_VERSION},
            )
            assert restore(client, body).status_code == 400
            names = [c['name'] for c in client.get('/api/characters').get_json()]
            assert names == ['Still Here']

    def test_a_backup_too_big_for_the_disk_is_refused_before_anything_is_moved(
            self, client, monkeypatch):
        """The old data stays until the backup is in place, so the backup has
        to fit in the free space alone."""
        create_character(client, 'Still Here')
        backup = client.get('/api/backup').data
        with zipfile.ZipFile(io.BytesIO(backup)) as archive:
            unpacked = sum(member.file_size for member in archive.infolist())
        real_usage = shutil.disk_usage

        def data_disk_free(free):
            return lambda path: real_usage(path)._replace(
                free=free if os.path.abspath(path) == os.path.abspath(shared.DATA_DIR)
                else real_usage(path).free)

        monkeypatch.setattr(shutil, 'disk_usage', data_disk_free(unpacked - 1))
        r = restore(client, backup)
        assert r.status_code == 507
        assert 'disk space' in r.get_json()['error']
        names = [c['name'] for c in client.get('/api/characters').get_json()]
        assert names == ['Still Here']

        monkeypatch.setattr(shutil, 'disk_usage', data_disk_free(unpacked))
        assert restore(client, backup).status_code == 200

    def test_a_restore_that_fails_partway_puts_the_old_data_back(self, client, monkeypatch):
        """The move into the data directory can fail after the checks pass (the
        disk fills, a file is held open). That used to leave whatever had
        landed and none of the old data."""
        create_character(client, 'In The Backup')
        backup = client.get('/api/backup').data
        create_character(client, 'Added Later')
        before = sorted(os.listdir(shared.DATA_DIR))
        real_move = shutil.move
        moved = []

        def fail_on_the_second_move(source, target):
            moved.append(target)
            if len(moved) == 2:
                raise OSError(28, 'No space left on device')
            return real_move(source, target)

        monkeypatch.setattr(shutil, 'move', fail_on_the_second_move)
        r = restore(client, backup)
        assert r.status_code == 500
        assert 'put back' in r.get_json()['error']
        assert len(moved) == 2
        assert sorted(os.listdir(shared.DATA_DIR)) == before
        names = sorted(c['name'] for c in client.get('/api/characters').get_json())
        assert names == ['Added Later', 'In The Backup']

        # Nothing of the failed attempt is in the way of the next one.
        monkeypatch.setattr(shutil, 'move', real_move)
        assert restore(client, backup).status_code == 200
        names = [c['name'] for c in client.get('/api/characters').get_json()]
        assert names == ['In The Backup']
        assert not [name for name in os.listdir(shared.DATA_DIR) if name.startswith('.restore-')]

    def test_a_restore_whose_migration_fails_puts_the_old_data_back(self, client, monkeypatch):
        """init_db() upgrades an older backup after it lands. It used to run
        after the old data had been deleted, so a migration that raised left
        the user with neither."""
        create_character(client, 'In The Backup')
        backup = client.get('/api/backup').data
        create_character(client, 'Added Later')
        before = sorted(os.listdir(shared.DATA_DIR))

        def broken_migration():
            raise sqlite3.OperationalError('no such column: imaginary')

        monkeypatch.setattr('nanook.routes.settings.init_db', broken_migration)
        r = restore(client, backup)
        assert r.status_code == 500
        assert 'put back' in r.get_json()['error']
        assert sorted(os.listdir(shared.DATA_DIR)) == before
        names = sorted(c['name'] for c in client.get('/api/characters').get_json())
        assert names == ['Added Later', 'In The Backup']

    def test_old_data_that_cannot_be_set_aside_is_put_back(self, client, monkeypatch):
        create_character(client, 'Still Here')
        backup = client.get('/api/backup').data
        before = sorted(os.listdir(shared.DATA_DIR))
        real_rename = os.rename
        renamed = []

        def fail_on_the_second_rename(source, target):
            renamed.append(source)
            if len(renamed) == 2:
                raise PermissionError(13, 'Permission denied')
            return real_rename(source, target)

        monkeypatch.setattr(os, 'rename', fail_on_the_second_rename)
        r = restore(client, backup)
        assert r.status_code == 500
        assert 'put back' in r.get_json()['error']
        assert sorted(os.listdir(shared.DATA_DIR)) == before
        names = [c['name'] for c in client.get('/api/characters').get_json()]
        assert names == ['Still Here']

    def test_a_backup_larger_than_the_upload_cap_is_accepted(self, client):
        """A backup is the whole library, so the app-wide upload cap — sized
        for one character card — must not apply to it."""
        cap = app_module.app.config['MAX_CONTENT_LENGTH']
        with zipfile.ZipFile(io.BytesIO(client.get('/api/backup').data)) as archive:
            members = {name: archive.read(name) for name in archive.namelist()}
        # Random bytes so the archive on the wire really is over the cap.
        members['characters/big.png'] = os.urandom(cap + 1024)
        oversized = make_backup_bytes(
            {k: v for k, v in members.items() if k != BACKUP_MANIFEST},
            manifest=json.loads(members[BACKUP_MANIFEST]),
        )
        assert len(oversized) > cap
        assert restore(client, oversized).status_code == 200

    def test_an_older_backup_is_migrated_and_reseeded(self, client, monkeypatch):
        """A restore runs init_db(), so a database taken at an older schema
        version comes back recorded at this build's version."""
        older = client.get('/api/backup').data
        newer_version = database_version() + 1
        monkeypatch.setattr(schema, 'MIGRATIONS', (
            *schema.MIGRATIONS, (newer_version, 'added_since_the_backup', lambda conn: None),
        ))

        assert restore(client, older).status_code == 200
        with shared.get_db() as conn:
            version = conn.execute(
                'SELECT MAX(version) AS version FROM schema_migrations'
            ).fetchone()['version']
        assert version == newer_version
        assert client.get('/api/system-prompts').get_json()

    def test_restore_rejects_boolean_schema_version(self, client):
        archive = make_backup_bytes(
            {'nanook_chat.db': b'not-read'},
            manifest={'app': 'nanook', 'schema_version': True},
        )
        assert restore(client, archive).status_code == 400


def test_a_backup_made_by_cozy_is_restored(client):
    """Before v2.0.0 the app was called Cozy, and so were the files in a backup."""
    create_character(client, 'From Cozy')
    archive = download_backup(client)
    manifest = {**json.loads(archive.read(BACKUP_MANIFEST)), 'app': 'cozy'}
    members = {name: archive.read(name) for name in archive.namelist() if name != BACKUP_MANIFEST}
    members['cozy_chat.db'] = members.pop(os.path.basename(shared.DATABASE))
    members['cozy-backup.json'] = json.dumps(manifest)
    create_character(client, 'Made Since')

    r = restore(client, make_backup_bytes(members))

    assert r.status_code == 200, r.get_json()
    assert [c['name'] for c in client.get('/api/characters').get_json()] == ['From Cozy']
    assert not os.path.exists(os.path.join(shared.DATA_DIR, 'cozy_chat.db'))
