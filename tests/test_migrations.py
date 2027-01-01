"""Database initialization and migration-ledger tests."""

import os
import sqlite3
import subprocess
import sys

import pytest

from nanook import shared
from nanook import schema
from nanook.routes.settings import get_settings


def _migration_rows():
    with shared.get_db() as conn:
        return [
            dict(row)
            for row in conn.execute(
                'SELECT version, name, applied_at '
                'FROM schema_migrations ORDER BY version'
            ).fetchall()
        ]


def _back_to_version_27(conn):
    """Undo migrations 28 and 29: the presets table 28 renamed, with none of its rows."""
    conn.executescript("""
        ALTER TABLE system_prompts DROP COLUMN type;
        DROP TABLE app_state;
        DROP TABLE connections;
        CREATE TABLE api_presets (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE,
            api_endpoint TEXT NOT NULL DEFAULT '', api_key TEXT NOT NULL DEFAULT '',
            api_model TEXT NOT NULL DEFAULT '', context_max_tokens TEXT NOT NULL DEFAULT '32768',
            settings_json TEXT NOT NULL DEFAULT '{}', created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TRIGGER forget_deleted_preset AFTER DELETE ON api_presets BEGIN
            UPDATE settings SET value = '' WHERE key = 'active_api_preset' AND value = CAST(old.id AS TEXT);
        END;
        DELETE FROM schema_migrations WHERE version IN (28, 29);
    """)


def _database_from(version, chat, monkeypatch):
    """Put the database a build at ``version`` made in place of the test's own,
    holding the same character and chat."""
    with shared.get_db() as conn:
        character = tuple(conn.execute('SELECT id, filename, crc FROM characters').fetchone())
    os.remove(shared.DATABASE)
    with shared.get_db() as conn, monkeypatch.context() as patch:
        for table in schema.BASELINE_TABLES:
            conn.execute(table)
        conn.execute("INSERT INTO schema_migrations (version, name) VALUES (?, 'baseline')", (schema.BASELINE_VERSION,))
        conn.execute('INSERT INTO characters (id, filename, crc) VALUES (?, ?, ?)', character)
        conn.execute("INSERT INTO chats (id, character_id, name, author_note) VALUES (?, ?, 'Old', 'Keep me')",
                     (chat['id'], character[0]))
        patch.setattr(schema, 'MIGRATIONS', [m for m in schema.MIGRATIONS if m[0] <= version])
        conn.commit()
        conn.execute('PRAGMA foreign_keys=OFF')
        schema._run_migrations(conn)


class TestSchemaMigrationLedger:
    def test_a_new_database_starts_at_the_baseline(self, tmp_path, monkeypatch):
        fresh_db = tmp_path / 'fresh.db'
        monkeypatch.setattr(shared, 'DATABASE', str(fresh_db))

        schema.init_db()

        with shared.get_db() as conn:
            columns = {
                row['name']
                for row in conn.execute('PRAGMA table_info(schema_migrations)')
            }
        assert columns == {'version', 'name', 'applied_at'}
        assert [(row['version'], row['name']) for row in _migration_rows()] == [
            (schema.BASELINE_VERSION, 'baseline'),
            *[(version, name) for version, name, _ in schema.MIGRATIONS],
        ]

    @pytest.mark.parametrize('ledger', [
        'DROP TABLE schema_migrations',
        'DELETE FROM schema_migrations',
        # Every row moved down so the newest sits just below the baseline.
        'UPDATE schema_migrations SET version=version-'
        f'{schema.database_version() - schema.BASELINE_VERSION + 1}',
    ])
    def test_a_database_from_before_the_baseline_is_refused_untouched(self, ledger):
        with shared.get_db() as conn:
            conn.execute(ledger)
            conn.execute("INSERT INTO settings (key, value) VALUES ('older_probe', 'keep me')")

        with pytest.raises(RuntimeError, match=schema.LAST_UPGRADING_RELEASE):
            schema.init_db()

        with shared.get_db() as conn:
            probe = conn.execute("SELECT value FROM settings WHERE key='older_probe'").fetchone()
            tables = {row['name'] for row in conn.execute("SELECT name FROM sqlite_master")}
        assert probe['value'] == 'keep me'
        assert ('schema_migrations' in tables) == (not ledger.startswith('DROP'))
        assert not os.path.exists(schema.before_update_path())

    def test_a_migration_numbered_at_or_below_the_baseline_fails(self, monkeypatch):
        monkeypatch.setattr(
            schema, 'MIGRATIONS', ((schema.BASELINE_VERSION, 'too_low', lambda conn: None),))
        with pytest.raises(RuntimeError, match='above the baseline'):
            schema.init_db()

    def test_init_db_does_not_reapply_recorded_migrations(self, monkeypatch):
        def add_probe(conn):
            conn.execute(
                'INSERT INTO settings (key, value) VALUES (?, ?)',
                ('migration_probe', 'ran'),
            )

        probe_version = schema.database_version() + 1
        monkeypatch.setattr(
            schema,
            'MIGRATIONS',
            (*schema.MIGRATIONS, (probe_version, 'add_migration_probe', add_probe)),
        )

        schema.init_db()
        before = _migration_rows()
        schema.init_db()
        schema.init_db()

        assert _migration_rows() == before
        assert before[-1]['version'] == probe_version
        assert before[-1]['name'] == 'add_migration_probe'

    def test_a_database_is_copied_as_it_was_before_a_start_migrates_it(self, monkeypatch):
        copy_path = schema.before_update_path()

        def versions(path):
            conn = sqlite3.connect(path)
            try:
                return [row[0] for row in conn.execute('SELECT version FROM schema_migrations ORDER BY version')]
            finally:
                conn.close()

        # Nothing pending, nothing copied.
        schema.init_db()
        assert not os.path.exists(copy_path)

        def add_probe(conn):
            conn.execute("INSERT INTO settings (key, value) VALUES ('migration_probe', 'ran')")

        last = schema.database_version()
        monkeypatch.setattr(schema, 'MIGRATIONS', (*schema.MIGRATIONS, (last + 1, 'add_probe', add_probe)))
        schema.init_db()

        assert versions(copy_path)[-1] == last
        assert versions(shared.DATABASE)[-1] == last + 1
        # A whole database of its own, with no sidecars left beside it.
        assert not [name for name in os.listdir(os.path.dirname(copy_path))
                    if name.startswith(os.path.basename(copy_path) + '-')]

        # One copy: the next migrating start replaces it, and no other start touches it.
        schema.init_db()
        assert versions(copy_path)[-1] == last
        monkeypatch.setattr(schema, 'MIGRATIONS', (*schema.MIGRATIONS, (last + 2, 'add_another', lambda conn: None)))
        schema.init_db()
        assert versions(copy_path)[-1] == last + 1

    def test_failed_migration_rolls_back_work_and_ledger(self, monkeypatch):
        def fail_after_write(conn):
            conn.execute(
                'INSERT INTO settings (key, value) VALUES (?, ?)',
                ('failed_migration_probe', 'rollback me'),
            )
            raise RuntimeError('migration failed')

        before = _migration_rows()
        probe_version = schema.database_version() + 1
        monkeypatch.setattr(
            schema,
            'MIGRATIONS',
            (*schema.MIGRATIONS, (probe_version, 'failing_migration', fail_after_write)),
        )

        with pytest.raises(RuntimeError, match='migration failed'):
            schema.init_db()

        with shared.get_db() as conn:
            probe = conn.execute(
                'SELECT value FROM settings WHERE key=?',
                ('failed_migration_probe',),
            ).fetchone()
        assert probe is None
        assert _migration_rows() == before

    def test_reusing_a_version_with_a_different_name_fails(self, monkeypatch):
        original_migrations = schema.MIGRATIONS
        probe_version = schema.database_version() + 1
        monkeypatch.setattr(
            schema,
            'MIGRATIONS',
            (*original_migrations, (probe_version, 'original_name', lambda conn: None)),
        )
        schema.init_db()
        before = _migration_rows()

        monkeypatch.setattr(
            schema,
            'MIGRATIONS',
            (*original_migrations, (probe_version, 'replacement_name', lambda conn: None)),
        )
        with pytest.raises(RuntimeError, match='already recorded'):
            schema.init_db()

        assert _migration_rows() == before

    def test_init_db_runs_twice_safely(self):
        """Running init_db repeatedly on an existing DB should be a no-op."""
        schema.init_db()
        schema.init_db()

        with shared.get_db() as conn:
            cols = {row['name'] for row in conn.execute('PRAGMA table_info(chats)')}
            assert 'active_lorebook_id' in cols
            assert 'active_lorebook_embedded' in cols
            assert 'lorebook_notice_dismissed' not in cols
            tables = {
                row['name']
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            assert {'lorebooks', 'schema_migrations'} <= tables


def test_migration_24_preserves_existing_speaker_ids_and_history(client, sample_chat, monkeypatch):
    _database_from(23, sample_chat, monkeypatch)
    with shared.get_db() as conn:
        conn.executescript("""
            INSERT INTO personas (id, name, is_default) VALUES (1, 'User', 1);
            INSERT INTO personas (id, name, tagline, description, avatar_path)
                VALUES (7, 'Luna', 'Wolf', 'At the gates.', 'luna.png');
            INSERT INTO personas (id, name) VALUES (99, 'Gone');
            DELETE FROM personas WHERE id=99;
            UPDATE chats SET persona_id=7, scene_persona_ids='[1,99]';
        """)
        conn.execute("INSERT INTO messages (chat_id, role, content, persona_id) VALUES (?, 'user', 'Hi', 7)",
                     (sample_chat['id'],))
    schema.init_db()
    schema.init_db()
    with sqlite3.connect(schema.before_update_path()) as before:
        assert before.execute('SELECT MAX(version) FROM schema_migrations').fetchone()[0] == 23
        assert before.execute('SELECT description FROM personas WHERE id=7').fetchone()[0] == 'At the gates.'
    profiles = client.get('/api/personas').get_json()
    luna = next(p for p in profiles if p['id'] == 7)
    assert luna['family_id'] == 7
    assert (luna['tagline'], luna['description'], luna['avatar_path']) == ('Wolf', 'At the gates.', 'luna.png')
    assert luna['version_name'] == ''
    chats = client.get(f'/api/characters/{sample_chat["character_id"]}/chats').get_json()
    assert (chats[0]['persona_id'], chats[0]['scene_persona_ids']) == (7, [1])
    assert client.get(f'/api/chats/{sample_chat["id"]}/messages').get_json()[0]['persona_name'] == 'Luna'
    with shared.get_db() as conn:
        assert conn.execute('SELECT COUNT(*) FROM personas').fetchone()[0] == 2
        assert not conn.execute('PRAGMA foreign_key_check').fetchall()
    assert client.post('/api/personas', json={'name': 'Fresh'}).get_json()['id'] > 99


def test_migration_24_refuses_to_split_pre_release_families():
    with shared.get_db() as conn:
        conn.execute('CREATE TEMP TABLE personas (id INTEGER, family_id INTEGER, version_name TEXT)')
        conn.execute("INSERT INTO personas VALUES (7, 7, 'Guard'), (8, 7, 'Student')")
        with pytest.raises(RuntimeError, match='b5e451a'):
            schema._split_persona_versions(conn)
        assert [r['version_name'] for r in conn.execute(
            'SELECT version_name FROM personas WHERE family_id=7 ORDER BY id'
        )] == ['Guard', 'Student']


def test_migration_25_keeps_existing_history_and_backs_up_version_24(client, sample_chat, monkeypatch):
    url = f'/api/chats/{sample_chat["id"]}/messages'
    _database_from(24, sample_chat, monkeypatch)
    with shared.get_db() as conn:
        conn.execute("INSERT INTO messages (chat_id, role, content) VALUES (?, 'user', 'A turn from version 24')",
                     (sample_chat['id'],))
    schema.init_db()
    schema.init_db()
    assert [m['content'] for m in client.get(url).get_json()] == ['A turn from version 24']
    with sqlite3.connect(schema.before_update_path()) as backup:
        assert backup.execute('SELECT MAX(version) FROM schema_migrations').fetchone()[0] == 24
    with shared.get_db() as conn:
        assert conn.execute('SELECT COUNT(*) FROM reply_generations').fetchone()[0] == 0
        assert not conn.execute('PRAGMA foreign_key_check').fetchall()


def test_migration_26_keeps_each_message_showing_the_swipe_it_showed(client, sample_chat):
    chat = sample_chat['id']
    with shared.get_db() as conn:
        _back_to_version_27(conn)
        conn.executescript("""
            DROP VIEW message_texts;
            DROP TABLE message_swipes;
            DROP TABLE messages;
            DELETE FROM schema_migrations WHERE version>=26;
            CREATE TABLE messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                role TEXT NOT NULL, content TEXT NOT NULL, persona_id INTEGER DEFAULT NULL,
                persona_name TEXT DEFAULT NULL, selected_swipe_id INTEGER DEFAULT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE message_swipes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
                content TEXT NOT NULL, created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                edited_at DATETIME DEFAULT NULL, output_tokens INTEGER DEFAULT NULL
            );
        """)
        conn.executemany('INSERT INTO messages (id, chat_id, role, content, selected_swipe_id) VALUES (?,?,?,?,?)', [
            (1, chat, 'user', 'Never swiped', None),       # first swipe, by NULL
            (2, chat, 'character', 'Second take', 22),     # second swipe
            (3, chat, 'character', 'From before swipes', None),  # no swipe at all
            (4, chat, 'character', 'Pointed elsewhere', 21),     # another message's swipe
            (5, chat, 'user', 'Deleted', None),
        ])
        conn.executemany('INSERT INTO message_swipes (id, message_id, content) VALUES (?,?,?)', [
            (11, 1, 'Never swiped'), (21, 2, 'First take'), (22, 2, 'Second take'),
            (41, 4, 'Pointed elsewhere'), (42, 4, 'Other'), (51, 5, 'Deleted'),
        ])
        conn.execute('DELETE FROM messages WHERE id=5')
    schema.init_db()

    messages = client.get(f'/api/chats/{chat}/messages').get_json()
    assert [m['content'] for m in messages] == ['Never swiped', 'Second take', 'From before swipes', 'Pointed elsewhere']
    assert messages[1]['swipe_index'] == 1 and messages[3]['swipe_index'] == 0
    with shared.get_db() as conn:
        assert not {'content', 'selected_swipe_id'} & {r['name'] for r in conn.execute('PRAGMA table_info(messages)')}
        assert not conn.execute('PRAGMA foreign_key_check').fetchall()
        # A second swipe on show is refused, and the deleted message's id stays used.
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute('UPDATE message_swipes SET selected=1 WHERE id=21')
    assert client.post(f'/api/chats/{chat}/messages', json={'role': 'user', 'content': 'New'}).get_json()['id'] == 6
    client.delete(f'/api/chats/{chat}')
    with shared.get_db() as conn:
        assert conn.execute('SELECT COUNT(*) FROM message_swipes').fetchone()[0] == 0


def test_migration_27_repairs_what_its_rules_refuse_and_then_enforces_them(client, sample_chat):
    chat = sample_chat['id']
    with shared.get_db() as conn:
        # Back to version 26: the same tables without the rules this migration adds.
        conn.execute('PRAGMA foreign_keys=OFF')
        conn.execute('DROP TRIGGER forget_deleted_prompt')
        conn.execute('DROP INDEX idx_system_prompt_name')
        schema._rebuild(conn, 'characters', '''CREATE TABLE characters (
            id INTEGER PRIMARY KEY AUTOINCREMENT, filename TEXT NOT NULL UNIQUE, crc TEXT NOT NULL,
            missing INTEGER DEFAULT 0, pinned_at DATETIME DEFAULT NULL,
            archived INTEGER NOT NULL DEFAULT 0, created_at DATETIME DEFAULT CURRENT_TIMESTAMP)''')
        schema._rebuild(conn, 'persona_versions', '''CREATE TABLE persona_versions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            persona_id INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
            version_name TEXT NOT NULL DEFAULT '' COLLATE NOCASE, tagline TEXT DEFAULT '',
            description TEXT DEFAULT '', is_default INTEGER NOT NULL DEFAULT 0 CHECK (is_default IN (0, 1)),
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (persona_id, version_name))''')
        schema._rebuild(conn, 'chats', '''CREATE TABLE chats (
            id INTEGER PRIMARY KEY AUTOINCREMENT, character_id INTEGER NOT NULL, name TEXT NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            active_lorebook_id INTEGER DEFAULT NULL, active_lorebook_embedded INTEGER NOT NULL DEFAULT 0,
            author_note TEXT NOT NULL DEFAULT '', summary_enabled INTEGER NOT NULL DEFAULT 0,
            summary_json TEXT NOT NULL DEFAULT '', summary_up_to_msg_id INTEGER DEFAULT NULL,
            summary_status TEXT NOT NULL DEFAULT 'idle', summary_status_detail TEXT NOT NULL DEFAULT '',
            persona_id INTEGER DEFAULT NULL REFERENCES persona_versions(id) ON DELETE SET NULL,
            parent_chat_id INTEGER DEFAULT NULL, parent_msg_id INTEGER DEFAULT NULL,
            fork_msg_id INTEGER DEFAULT NULL, opened_at DATETIME DEFAULT NULL,
            FOREIGN KEY (character_id) REFERENCES characters(id) ON DELETE CASCADE)''')
        conn.execute('DELETE FROM schema_migrations WHERE version=27')
        # What an older build could leave behind.
        conn.execute('UPDATE characters SET missing=NULL')
        conn.execute("UPDATE persona_versions SET tagline=NULL")
        conn.execute("INSERT INTO lorebooks (id, name) VALUES (5, 'World')")
        conn.execute('UPDATE chats SET active_lorebook_id=99 WHERE id=?', (chat,))
        both = conn.execute("INSERT INTO chats (character_id, name, active_lorebook_id, active_lorebook_embedded) "
                            "VALUES (?, 'Both', 5, 1)", (sample_chat['character_id'],)).lastrowid
        conn.executemany("INSERT INTO system_prompts (id, name) VALUES (?, 'Twice')", [(500,), (501,)])
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('active_system_prompt', '501')")
    schema.init_db()

    chats = {c['id']: c for c in client.get(f'/api/characters/{sample_chat["character_id"]}/chats').get_json()}
    assert chats[chat]['active_lorebook_id'] is None
    assert (chats[both]['active_lorebook_id'], chats[both]['active_lorebook_embedded']) == (None, True)
    assert all(p['tagline'] == '' for p in client.get('/api/personas').get_json())
    names = {p['id']: p['name'] for p in client.get('/api/system-prompts').get_json()}
    assert (names[500], names[501]) == ('Twice', 'Twice (501)')
    client.delete('/api/system-prompts/501')
    assert client.get('/api/settings').get_json()['active_system_prompt'] == ''

    with shared.get_db() as conn:
        assert conn.execute('SELECT missing FROM characters').fetchone()[0] == 0
        for refused in ('UPDATE chats SET active_lorebook_id=5, active_lorebook_embedded=1',
                        "UPDATE chats SET summary_status='paused'",
                        'UPDATE characters SET archived=2',
                        'UPDATE chats SET active_lorebook_id=99',
                        "INSERT INTO system_prompts (name) VALUES ('Twice')"):
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(refused)
        conn.execute('UPDATE chats SET active_lorebook_id=5 WHERE id=?', (chat,))
        conn.execute('DELETE FROM lorebooks WHERE id=5')
        assert conn.execute('SELECT active_lorebook_id FROM chats WHERE id=?', (chat,)).fetchone()[0] is None


def _version_27_connections(active):
    """A version 27 database with three presets, whose settings hold the copy in use."""
    with shared.get_db() as conn:
        _back_to_version_27(conn)
        conn.executemany(
            'INSERT INTO api_presets (id, name, api_endpoint, api_key, api_model, context_max_tokens, settings_json) '
            'VALUES (?, ?, ?, ?, ?, ?, ?)', [
                (4, 'Local', 'http://local/v1', 'sk-local', 'old-model', '8192',
                 '{"sampler_temperature": "0.4", "sampler_seed": 7, "retired_setting": "x"}'),
                (6, 'From before samplers', 'http://early/v1', '', 'early-model', '4096', '{}'),
                (8, 'Unreadable', 'http://broken/v1', '', '', '4096', 'not json'),
                (9, 'Deleted', '', '', '', '', '{}'),
            ])
        conn.execute('DELETE FROM api_presets WHERE id=9')
        conn.executemany('INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)', [
            ('active_api_preset', active), ('api_endpoint', 'http://local/v1'), ('api_key', 'sk-local'),
            ('api_model', 'new-model'), ('context_max_tokens', '16384'), ('sampler_temperature', '0.9'),
            ('active_samplers', 'temperature'), ('extra_request_params', ''),
            ('summary_api_endpoint', 'http://summary/v1'), ('summary_api_key', 'sk-summary'),
            ('summary_api_model', 'small-model'), ('summary_cap_pct', '20'),
        ])
    schema.init_db()
    schema.init_db()


def test_migration_28_keeps_the_copy_in_use_where_the_two_differ(client):
    _version_27_connections(active='4')
    s = get_settings()
    assert s['active_connection_id'] == 4
    assert (s['api_endpoint'], s['api_key'], s['api_model']) == ('http://local/v1', 'sk-local', 'new-model')
    assert (s['context_max_tokens'], s['sampler_temperature'], s['active_samplers']) == ('16384', '0.9', 'temperature')
    assert s['sampler_seed'] == '7'
    assert 'retired_setting' not in s
    assert (s['summary_api_endpoint'], s['summary_api_key'], s['summary_api_model']) == (
        'http://summary/v1', 'sk-summary', 'small-model')
    assert s['summary_cap_pct'] == '20'

    assert [p['id'] for p in client.get('/api/presets').get_json()] == [4, 6, 8]
    # A preset with no samplers of its own leaves them as they were.
    client.post('/api/presets/6/activate')
    s = get_settings()
    assert (s['api_model'], s['context_max_tokens'], s['sampler_temperature']) == ('early-model', '4096', '0.9')
    client.post('/api/presets/8/activate')
    assert get_settings()['sampler_temperature'] == '0.9'
    # The id of the preset deleted before the update stays used.
    assert client.post('/api/presets', json={'name': 'New'}).get_json()['id'] > 9

    with shared.get_db() as conn:
        left = {row['key'] for row in conn.execute('SELECT key FROM settings')}
        names = {row['name'] for row in conn.execute('SELECT name FROM sqlite_master')}
        assert not conn.execute('PRAGMA foreign_key_check').fetchall()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute('DELETE FROM connections WHERE id=(SELECT active_connection_id FROM app_state)')
    assert not [key for key in left if key.startswith(('api_', 'sampler_', 'summary_api_'))]
    assert not {'active_api_preset', 'context_max_tokens', 'active_samplers', 'extra_request_params'} & left
    assert not {'api_presets', 'forget_deleted_preset'} & names


@pytest.mark.parametrize('active', ['', '9'])
def test_migration_28_keeps_a_connection_that_is_no_preset(client, active):
    _version_27_connections(active=active)
    s = get_settings()
    presets = client.get('/api/presets').get_json()
    assert s['active_connection_id'] not in [p['id'] for p in presets]
    assert (s['api_model'], s['api_key'], s['sampler_temperature']) == ('new-model', 'sk-local', '0.9')
    client.post('/api/presets/4/activate')
    s = get_settings()
    assert (s['api_model'], s['context_max_tokens'], s['sampler_temperature']) == ('old-model', '8192', '0.4')


def test_migration_29_makes_nanobear_story_a_story_preset_and_no_other(client):
    with shared.get_db() as conn:
        conn.execute('DELETE FROM system_prompts')
        conn.execute('ALTER TABLE system_prompts DROP COLUMN type')
        conn.execute('DELETE FROM schema_migrations WHERE version=29')
        conn.executemany("INSERT INTO system_prompts (name, content) VALUES (?, 'kept')", [
            (name,) for name in ('NanoBear v4.0', 'NanoBear Story v4.0', 'NanoBear Story', 'NanoBear Storyteller', 'Mine')])

    schema.init_db()

    with shared.get_db() as conn:
        types = {row['name']: row['type'] for row in conn.execute("SELECT * FROM system_prompts WHERE content='kept'")}
    assert {name for name, kind in types.items() if kind == 'story'} == {'NanoBear Story v4.0', 'NanoBear Story'}
    assert len(types) == 5


@pytest.mark.parametrize('version', range(schema.BASELINE_VERSION, schema.database_version() + 1))
def test_a_later_rename_keeps_what_an_older_database_holds(version, sample_chat, monkeypatch, tmp_path):
    """Each migration builds its tables as they were then. When they shared one
    definition with new databases, renaming a column in it emptied that column
    in any database upgraded from before the tables were rebuilt."""
    _database_from(version, sample_chat, monkeypatch)
    monkeypatch.setattr(schema, 'MIGRATIONS', (
        *schema.MIGRATIONS,
        (schema.database_version() + 1, 'rename_author_note',
         lambda conn: conn.execute('ALTER TABLE chats RENAME COLUMN author_note TO note'))))
    schema.init_db()

    def tables():
        with shared.get_db() as conn:
            return {row['name']: row['sql'] for row in conn.execute('SELECT name, sql FROM sqlite_master')}
    with shared.get_db() as conn:
        assert conn.execute('SELECT note FROM chats').fetchone()['note'] == 'Keep me'
    upgraded = tables()
    monkeypatch.setattr(shared, 'DATABASE', str(tmp_path / 'new.db'))
    schema.init_db()
    assert upgraded == tables()


def test_a_cozy_database_is_kept_under_the_new_name(tmp_path, monkeypatch):
    """Before v2.0.0 the database was cozy_chat.db. Its -wal goes along, since it
    can hold changes the database file does not."""
    monkeypatch.setattr(shared, 'DATABASE', str(tmp_path / 'nanook_chat.db'))
    for ending in ('.db', '.db-wal', '.before-update.db'):
        (tmp_path / f'cozy_chat{ending}').write_text(ending)

    schema.adopt_cozy_database(str(tmp_path))

    for ending in ('.db', '.db-wal', '.before-update.db'):
        assert (tmp_path / f'nanook_chat{ending}').read_text() == ending
        assert not (tmp_path / f'cozy_chat{ending}').exists()

    # A database already there is never replaced.
    (tmp_path / 'cozy_chat.db').write_text('older')
    schema.adopt_cozy_database(str(tmp_path))
    assert (tmp_path / 'nanook_chat.db').read_text() == '.db'


def test_an_old_cozy_variable_stops_the_start():
    """An unread COZY_PASSWORD would leave the app open to everyone."""
    def start(**variables):
        return subprocess.run([sys.executable, '-c', 'import nanook.shared'], cwd=shared.BASE_DIR,
                              env={**os.environ, **variables}, capture_output=True, text=True)

    refused = start(COZY_PASSWORD='secret')
    assert refused.returncode and 'COZY_PASSWORD is now called NANOOK_PASSWORD' in refused.stderr
    # docker/compose.yml passes the old name on empty when it isn't set.
    assert start(COZY_PASSWORD='').returncode == 0
    assert start(COZY_PASSWORD='secret', NANOOK_PASSWORD='secret').returncode == 0
