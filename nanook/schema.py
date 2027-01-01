"""Database schema: the tables of v1.0.0 and the migrations since.

``init_db()`` must stay idempotent. Every change to the database, a new column
included, is an entry appended to the MIGRATIONS tuple below with the next
version and a new name. A shipped entry must never be renumbered, renamed,
reordered or changed in what it does.
"""

import json
import logging
import os
import sqlite3

from nanook import shared
from nanook.shared import get_db

log = logging.getLogger('nanook')

# The version a new database is created at, and the oldest one this build
# opens: v1.0.0's. The steps that brought an older database up to it are gone,
# and LAST_UPGRADING_RELEASE is the last release that has them.
BASELINE_VERSION = 23
LAST_UPGRADING_RELEASE = 'v1.2.2'


# The tables of v1.0.0, which a new database starts from. It then runs every
# migration, as any other does, so all databases end up with the same tables.
# Never edit these, or what a shipped migration does: a later change is a
# migration of its own.
BASELINE_TABLES = (
    '''CREATE TABLE characters (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        filename   TEXT    NOT NULL UNIQUE,
        crc        TEXT    NOT NULL,
        missing    INTEGER DEFAULT 0,
        pinned_at  DATETIME DEFAULT NULL,
        archived   INTEGER NOT NULL DEFAULT 0,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )''',
    '''CREATE TABLE chats (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        character_id INTEGER NOT NULL,
        name         TEXT    NOT NULL,
        created_at   DATETIME DEFAULT CURRENT_TIMESTAMP,
        updated_at   DATETIME DEFAULT CURRENT_TIMESTAMP,
        active_lorebook_id INTEGER DEFAULT NULL,
        active_lorebook_embedded INTEGER NOT NULL DEFAULT 0,
        author_note TEXT NOT NULL DEFAULT '',
        summary_enabled INTEGER NOT NULL DEFAULT 0,
        summary_json TEXT NOT NULL DEFAULT '',
        summary_up_to_msg_id INTEGER DEFAULT NULL,
        summary_status TEXT NOT NULL DEFAULT 'idle',
        summary_status_detail TEXT NOT NULL DEFAULT '',
        persona_id INTEGER DEFAULT NULL,
        scene_persona_ids TEXT NOT NULL DEFAULT '[]',
        parent_chat_id INTEGER DEFAULT NULL,
        parent_msg_id INTEGER DEFAULT NULL,
        fork_msg_id INTEGER DEFAULT NULL,
        opened_at DATETIME DEFAULT NULL,
        FOREIGN KEY (character_id) REFERENCES characters(id) ON DELETE CASCADE
    )''',
    '''CREATE TABLE messages (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id    INTEGER NOT NULL,
        role       TEXT    NOT NULL CHECK(role IN ('user','character')),
        content    TEXT    NOT NULL,
        persona_id INTEGER DEFAULT NULL,
        persona_name TEXT DEFAULT NULL,
        selected_swipe_id INTEGER DEFAULT NULL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (chat_id) REFERENCES chats(id) ON DELETE CASCADE
    )''',
    '''CREATE TABLE message_swipes (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        message_id INTEGER NOT NULL,
        content    TEXT    NOT NULL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        edited_at  DATETIME DEFAULT NULL,
        output_tokens INTEGER DEFAULT NULL,
        FOREIGN KEY (message_id) REFERENCES messages(id) ON DELETE CASCADE
    )''',
    '''CREATE TABLE personas (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        name        TEXT    NOT NULL,
        tagline     TEXT    DEFAULT '',
        description TEXT    DEFAULT '',
        avatar_path TEXT    DEFAULT NULL,
        is_default  INTEGER DEFAULT 0,
        created_at  DATETIME DEFAULT CURRENT_TIMESTAMP,
        updated_at  DATETIME DEFAULT CURRENT_TIMESTAMP
    )''',
    '''CREATE TABLE settings (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )''',
    '''CREATE TABLE schema_migrations (
        version    INTEGER PRIMARY KEY,
        name       TEXT NOT NULL UNIQUE,
        applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
    )''',
    '''CREATE TABLE system_prompts (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        name       TEXT NOT NULL,
        content    TEXT NOT NULL DEFAULT '',
        post_history_content TEXT NOT NULL DEFAULT '',
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )''',
    '''CREATE TABLE api_presets (
        id                   INTEGER PRIMARY KEY AUTOINCREMENT,
        name                 TEXT NOT NULL UNIQUE,
        api_endpoint         TEXT NOT NULL DEFAULT '',
        api_key              TEXT NOT NULL DEFAULT '',
        api_model            TEXT NOT NULL DEFAULT '',
        context_max_tokens   TEXT NOT NULL DEFAULT '32768',
        settings_json        TEXT NOT NULL DEFAULT '{}',
        created_at           DATETIME DEFAULT CURRENT_TIMESTAMP
    )''',
    '''CREATE TABLE lorebooks (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        name        TEXT    NOT NULL,
        book        TEXT    NOT NULL DEFAULT '{}',
        created_at  DATETIME DEFAULT CURRENT_TIMESTAMP,
        updated_at  DATETIME DEFAULT CURRENT_TIMESTAMP
    )''',
)

# Made after the migrations, which can rebuild the tables they are on. Every
# column that names a row of another table has one, so deleting that row does
# not read the whole table to find what pointed at it.
INDEXES = (
    'CREATE INDEX IF NOT EXISTS idx_chats_character_created ON chats(character_id, created_at, id)',
    'CREATE INDEX IF NOT EXISTS idx_chats_lorebook ON chats(active_lorebook_id)',
    'CREATE INDEX IF NOT EXISTS idx_chats_persona ON chats(persona_id)',
    'CREATE INDEX IF NOT EXISTS idx_messages_chat_id ON messages(chat_id, id)',
    'CREATE INDEX IF NOT EXISTS idx_message_swipes_message ON message_swipes(message_id, id)',
    # One swipe on show per message.
    'CREATE UNIQUE INDEX IF NOT EXISTS idx_selected_swipe ON message_swipes(message_id) WHERE selected = 1',
    # One default persona version.
    'CREATE UNIQUE INDEX IF NOT EXISTS idx_default_persona_version ON persona_versions(is_default) WHERE is_default = 1',
    'CREATE INDEX IF NOT EXISTS idx_scene_version ON chat_scene_versions(version_id)',
    'CREATE INDEX IF NOT EXISTS idx_reply_chat ON reply_generations(chat_id)',
    # The bundled prompts are seeded by name, so a name is a prompt's identity.
    'CREATE UNIQUE INDEX IF NOT EXISTS idx_system_prompt_name ON system_prompts(name)',
)


def _split_persona_versions(conn):
    """Keep speaker ids stable for chats, messages and browser preferences."""
    old_columns = {row['name'] for row in conn.execute('PRAGMA table_info(personas)')}
    if 'family_id' in old_columns:
        # Treating a pre-release backup as a release would split its families.
        raise RuntimeError('This dev database needs Nanook at commit b5e451a to upgrade its persona versions first.')
    conn.execute('ALTER TABLE personas RENAME TO legacy_personas')

    conn.execute('''CREATE TABLE personas (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        name        TEXT NOT NULL,
        avatar_path TEXT DEFAULT NULL,
        created_at  DATETIME DEFAULT CURRENT_TIMESTAMP,
        updated_at  DATETIME DEFAULT CURRENT_TIMESTAMP
    )''')
    conn.execute('''CREATE TABLE persona_versions (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        persona_id   INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
        version_name TEXT NOT NULL DEFAULT '' COLLATE NOCASE,
        tagline      TEXT DEFAULT '',
        description  TEXT DEFAULT '',
        is_default   INTEGER NOT NULL DEFAULT 0 CHECK (is_default IN (0, 1)),
        created_at   DATETIME DEFAULT CURRENT_TIMESTAMP,
        updated_at   DATETIME DEFAULT CURRENT_TIMESTAMP,
        UNIQUE (persona_id, version_name)
    )''')
    conn.execute('CREATE UNIQUE INDEX idx_default_persona_version ON persona_versions(is_default) WHERE is_default=1')
    conn.execute('''CREATE TABLE chat_scene_versions (
        chat_id    INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
        version_id INTEGER NOT NULL REFERENCES persona_versions(id) ON DELETE CASCADE,
        position   INTEGER NOT NULL,
        PRIMARY KEY (chat_id, version_id)
    )''')
    # The API has always called the speaker id "id" and the shared identity "family_id".
    conn.execute('''CREATE VIEW persona_profiles AS
        SELECT v.id, v.persona_id AS family_id, p.name, p.avatar_path,
               v.version_name, v.tagline, v.description, v.is_default, v.created_at,
               MAX(p.updated_at, v.updated_at) AS updated_at
        FROM persona_versions v JOIN personas p ON p.id=v.persona_id''')

    # The release has exactly one speaker per persona.
    conn.execute("""INSERT INTO personas (id, name, avatar_path, created_at, updated_at)
        SELECT id, name, avatar_path, created_at, updated_at FROM legacy_personas""")
    conn.execute("""INSERT INTO persona_versions
        (id, persona_id, tagline, description, is_default, created_at, updated_at)
        SELECT id, id, tagline, description, COALESCE(is_default, 0), created_at, updated_at
        FROM legacy_personas""")

    # A deleted speaker may have had the highest id. Reusing it would silently
    # attribute old messages to the next persona created.
    sequence = conn.execute("SELECT seq FROM sqlite_sequence WHERE name='legacy_personas'").fetchone()
    if sequence:
        for table in ('personas', 'persona_versions'):
            conn.execute('DELETE FROM sqlite_sequence WHERE name=?', (table,))
            conn.execute('INSERT INTO sqlite_sequence (name, seq) VALUES (?,?)', (table, sequence['seq']))
    conn.execute('DROP TABLE legacy_personas')

    # Keep the public chat field name, but require a live version for the speaker.
    conn.execute('ALTER TABLE chats RENAME COLUMN persona_id TO old_speaker')
    conn.execute('ALTER TABLE chats ADD COLUMN persona_id INTEGER DEFAULT NULL REFERENCES persona_versions(id) ON DELETE SET NULL')
    conn.execute('UPDATE chats SET persona_id=old_speaker WHERE old_speaker IN (SELECT id FROM persona_versions)')
    conn.execute('ALTER TABLE chats DROP COLUMN old_speaker')

    # The old JSON scene list can still name versions since deleted.
    live = {row['id'] for row in conn.execute('SELECT id FROM persona_versions')}
    for chat in conn.execute("SELECT id, scene_persona_ids FROM chats WHERE scene_persona_ids != '[]'"):
        scene = dict.fromkeys(json.loads(chat['scene_persona_ids']))
        conn.executemany('INSERT INTO chat_scene_versions (chat_id, version_id, position) VALUES (?,?,?)',
                         [(chat['id'], v, i) for i, v in enumerate(scene) if v in live])
    conn.execute('ALTER TABLE chats DROP COLUMN scene_persona_ids')


def _track_replies(conn):
    conn.execute('''CREATE TABLE reply_generations (
        id        TEXT PRIMARY KEY NOT NULL,
        chat_id   INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
        sent_id   INTEGER,
        swipe_of  INTEGER,
        saved_id  INTEGER,
        status    TEXT NOT NULL DEFAULT 'running',
        notified  INTEGER NOT NULL DEFAULT 0
    )''')
    conn.execute('CREATE INDEX idx_reply_chat ON reply_generations(chat_id)')


def _rebuild(conn, table, create_sql):
    """Give a table the definition ``create_sql``, keeping its rows and ids.

    The definition is written out in the migration that wants it, never shared
    with a later one: a column missing from it is dropped with what it holds.

    SQLite cannot add a constraint to a table it has, so the table is renamed
    away, made again under its name, and the columns both have copied across.
    The tables that point at it keep pointing at the name, and so at the new
    table: legacy_alter_table stops the rename from rewriting their REFERENCES,
    and init_db() has foreign keys off, so dropping the old table deletes
    nothing anywhere else. Its indexes go with it and init_db() makes them again.
    """
    def columns(name):
        return [row['name'] for row in conn.execute(f'PRAGMA table_info({name})')]

    conn.execute('PRAGMA legacy_alter_table=ON')
    conn.execute(f'ALTER TABLE {table} RENAME TO old_{table}')
    conn.execute(create_sql)
    kept = ', '.join(name for name in columns(table) if name in columns(f'old_{table}'))
    conn.execute(f'INSERT INTO {table} ({kept}) SELECT {kept} FROM old_{table} ORDER BY rowid')
    # Ids are never reused, so the new table carries on counting where the old one was.
    conn.execute('DELETE FROM sqlite_sequence WHERE name=?', (table,))
    conn.execute('UPDATE sqlite_sequence SET name=? WHERE name=?', (table, f'old_{table}'))
    conn.execute(f'DROP TABLE old_{table}')
    conn.execute('PRAGMA legacy_alter_table=OFF')


def _text_only_in_swipes(conn):
    """Keep a message's text in its swipes alone, the one on show marked
    ``selected``, where the message used to carry a copy of that text and the
    swipe's id."""
    # A message with no swipe of its own gets its text as its first.
    conn.execute('''INSERT INTO message_swipes (message_id, content)
        SELECT id, content FROM messages m
        WHERE NOT EXISTS (SELECT 1 FROM message_swipes s WHERE s.message_id = m.id)''')
    _rebuild(conn, 'message_swipes', '''CREATE TABLE message_swipes (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            message_id    INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
            content       TEXT    NOT NULL,
            selected      INTEGER NOT NULL DEFAULT 0 CHECK (selected IN (0, 1)),
            created_at    DATETIME DEFAULT CURRENT_TIMESTAMP,
            edited_at     DATETIME DEFAULT NULL,
            output_tokens INTEGER DEFAULT NULL
        )''')
    conn.execute('''UPDATE message_swipes SET selected = 1 WHERE id IN (
        SELECT s.id FROM messages m
        JOIN message_swipes s ON s.id = m.selected_swipe_id AND s.message_id = m.id)''')
    # No recorded selection meant the first.
    conn.execute('''UPDATE message_swipes SET selected = 1 WHERE id IN (
        SELECT MIN(id) FROM message_swipes GROUP BY message_id HAVING MAX(selected) = 0)''')
    _rebuild(conn, 'messages', '''CREATE TABLE messages (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id      INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
            role         TEXT    NOT NULL CHECK (role IN ('user', 'character')),
            persona_id   INTEGER DEFAULT NULL,
            persona_name TEXT    DEFAULT NULL,
            created_at   DATETIME DEFAULT CURRENT_TIMESTAMP
        )''')
    # For everything that reads a chat without its swipes.
    conn.execute('''CREATE VIEW IF NOT EXISTS message_texts AS
        SELECT m.id, m.chat_id, m.role, s.content, m.persona_id, m.persona_name, m.created_at
        FROM messages m JOIN message_swipes s ON s.message_id = m.id AND s.selected = 1''')


def _enforce_links(conn):
    """Let SQLite keep the links and rules the routes used to keep by hand:
    a chat's lorebook, the active prompt, and which values a column takes."""
    # Rows the new rules would refuse, which older builds could leave.
    conn.execute('UPDATE characters SET missing = COALESCE(missing, 0) != 0, archived = archived != 0')
    conn.execute('''UPDATE chats SET active_lorebook_id = NULL WHERE active_lorebook_embedded != 0
                    OR active_lorebook_id NOT IN (SELECT id FROM lorebooks)''')
    conn.execute("UPDATE persona_versions SET tagline = COALESCE(tagline, ''), description = COALESCE(description, '')")
    conn.execute('''UPDATE system_prompts SET name = name || ' (' || id || ')'
                    WHERE id NOT IN (SELECT MIN(id) FROM system_prompts GROUP BY name)''')

    _rebuild(conn, 'characters', '''CREATE TABLE characters (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            filename   TEXT     NOT NULL UNIQUE,
            crc        TEXT     NOT NULL,
            missing    INTEGER  NOT NULL DEFAULT 0 CHECK (missing IN (0, 1)),
            pinned_at  DATETIME DEFAULT NULL,
            archived   INTEGER  NOT NULL DEFAULT 0 CHECK (archived IN (0, 1)),
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )''')
    _rebuild(conn, 'persona_versions', '''CREATE TABLE persona_versions (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            persona_id   INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
            version_name TEXT    NOT NULL DEFAULT '' COLLATE NOCASE,
            tagline      TEXT    NOT NULL DEFAULT '',
            description  TEXT    NOT NULL DEFAULT '',
            is_default   INTEGER NOT NULL DEFAULT 0 CHECK (is_default IN (0, 1)),
            created_at   DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at   DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (persona_id, version_name)
        )''')
    _rebuild(conn, 'chats', '''CREATE TABLE chats (
            id                       INTEGER PRIMARY KEY AUTOINCREMENT,
            character_id             INTEGER NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
            name                     TEXT    NOT NULL,
            created_at               DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at               DATETIME DEFAULT CURRENT_TIMESTAMP,
            active_lorebook_id       INTEGER DEFAULT NULL REFERENCES lorebooks(id) ON DELETE SET NULL,
            active_lorebook_embedded INTEGER NOT NULL DEFAULT 0 CHECK (active_lorebook_embedded IN (0, 1)),
            author_note              TEXT    NOT NULL DEFAULT '',
            summary_enabled          INTEGER NOT NULL DEFAULT 0 CHECK (summary_enabled IN (0, 1)),
            summary_json             TEXT    NOT NULL DEFAULT '',
            summary_up_to_msg_id     INTEGER DEFAULT NULL,
            summary_status           TEXT    NOT NULL DEFAULT 'idle'
                                     CHECK (summary_status IN ('idle', 'running', 'error')),
            summary_status_detail    TEXT    NOT NULL DEFAULT '',
            persona_id               INTEGER DEFAULT NULL REFERENCES persona_versions(id) ON DELETE SET NULL,
            parent_chat_id           INTEGER DEFAULT NULL,
            parent_msg_id            INTEGER DEFAULT NULL,
            fork_msg_id              INTEGER DEFAULT NULL,
            opened_at                DATETIME DEFAULT NULL,
            -- The card's own lorebook and a standalone one are never both in use.
            CHECK (active_lorebook_id IS NULL OR active_lorebook_embedded = 0)
        )''')
    _rebuild(conn, 'reply_generations', '''CREATE TABLE reply_generations (
            id       TEXT    PRIMARY KEY NOT NULL,
            chat_id  INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
            sent_id  INTEGER DEFAULT NULL,
            swipe_of INTEGER DEFAULT NULL,
            saved_id INTEGER DEFAULT NULL,
            status   TEXT    NOT NULL DEFAULT 'running'
                     CHECK (status IN ('running', 'completed', 'empty', 'stopped', 'failed', 'interrupted')),
            notified INTEGER NOT NULL DEFAULT 0 CHECK (notified IN (0, 1))
        )''')

    # A setting cannot hold a foreign key, so this does what ON DELETE SET NULL would.
    conn.execute('''CREATE TRIGGER IF NOT EXISTS forget_deleted_prompt AFTER DELETE ON system_prompts
        BEGIN
            UPDATE settings SET value = '' WHERE key = 'active_system_prompt' AND value = CAST(old.id AS TEXT);
        END''')


def _one_copy_per_connection(conn):
    """Move the connection in use out of ``settings`` and into the preset it was
    also saved in, or a row of its own without one, and name it in ``app_state``.

    Saving wrote the two copies in two requests, so they could differ. The one
    in ``settings`` is what Nanook was using and showing, so it wins.
    """
    live = {row['key']: row['value'] for row in conn.execute('SELECT key, value FROM settings')}
    columns = ('api_endpoint', 'api_key', 'api_model', 'context_max_tokens')

    def extras_in(values):
        return {key: '' if value is None else str(value) for key, value in values.items()
                if key.startswith('sampler_') or key in ('active_samplers', 'extra_request_params')}
    extras = extras_in(live)

    conn.execute('DROP TRIGGER IF EXISTS forget_deleted_preset')
    conn.execute('ALTER TABLE api_presets RENAME TO connections')
    # A connection is everything on the API page. One with a name is a preset.
    # The one in use has none until it is saved as a preset, and the
    # summarizer's own never has one.
    _rebuild(conn, 'connections', '''CREATE TABLE connections (
            id                 INTEGER PRIMARY KEY AUTOINCREMENT,
            name               TEXT DEFAULT NULL UNIQUE,
            api_endpoint       TEXT NOT NULL DEFAULT '',
            api_key            TEXT NOT NULL DEFAULT '',
            api_model          TEXT NOT NULL DEFAULT '',
            context_max_tokens TEXT NOT NULL DEFAULT '32768',
            settings_json      TEXT NOT NULL DEFAULT '{}',
            created_at         DATETIME DEFAULT CURRENT_TIMESTAMP
        )''')
    # One row, naming the connections in use, which therefore can't be deleted.
    conn.execute('''CREATE TABLE app_state (
            id                    INTEGER PRIMARY KEY CHECK (id = 1),
            active_connection_id  INTEGER NOT NULL REFERENCES connections(id),
            summary_connection_id INTEGER NOT NULL REFERENCES connections(id)
        )''')

    # A preset from before presets kept the samplers left them as they were
    # when it was picked, so it takes the ones in use now.
    for row in conn.execute('SELECT id, settings_json FROM connections').fetchall():
        try:
            saved = extras_in(json.loads(row['settings_json']))
        except (ValueError, AttributeError):
            saved = {}  # Not a JSON object, which picking the preset ignored too.
        conn.execute('UPDATE connections SET settings_json=? WHERE id=?',
                     (json.dumps({**extras, **saved}), row['id']))

    active = conn.execute('SELECT id, settings_json FROM connections WHERE CAST(id AS TEXT)=?',
                          (live.get('active_api_preset'),)).fetchone()
    active_id = active['id'] if active else conn.execute('INSERT INTO connections DEFAULT VALUES').lastrowid
    saved = json.loads(active['settings_json']) if active else {}
    conn.execute('UPDATE connections SET settings_json=? WHERE id=?', (json.dumps({**saved, **extras}), active_id))
    summary_id = conn.execute('INSERT INTO connections DEFAULT VALUES').lastrowid
    for connection_id, prefix in ((active_id, ''), (summary_id, 'summary_')):
        for column in columns:
            if prefix + column in live:
                conn.execute(f'UPDATE connections SET {column}=? WHERE id=?', (live[prefix + column], connection_id))
    conn.execute('INSERT INTO app_state VALUES (1, ?, ?)', (active_id, summary_id))

    moved = [*extras, *columns, *(f'summary_{column}' for column in columns), 'active_api_preset']
    conn.executemany('DELETE FROM settings WHERE key=?', [(key,) for key in moved])


def _prompt_types(conn):
    """Say of each prompt whether it is for roleplay, as all were laid out
    until now, or for a story, as the bundled NanoBear Story is."""
    conn.execute('''ALTER TABLE system_prompts ADD COLUMN
        type TEXT NOT NULL DEFAULT 'roleplay' CHECK (type IN ('roleplay', 'story'))''')
    conn.execute("""UPDATE system_prompts SET type = 'story'
                    WHERE name = 'NanoBear Story' OR name LIKE 'NanoBear Story v%'""")


# (version, name, function taking the connection), numbered from the baseline up.
MIGRATIONS = (
    (24, 'split_persona_versions', _split_persona_versions),
    (25, 'track_replies', _track_replies),
    (26, 'text_only_in_swipes', _text_only_in_swipes),
    (27, 'enforce_links', _enforce_links),
    (28, 'one_copy_per_connection', _one_copy_per_connection),
    (29, 'prompt_types', _prompt_types),
)


def database_version():
    """The database version this build works at."""
    return MIGRATIONS[-1][0] if MIGRATIONS else BASELINE_VERSION


def _run_migrations(conn):
    """Run pending migrations in version order within the caller's transaction,
    and return the names of those that ran."""
    applied = []
    previous_version = BASELINE_VERSION
    for version, name, migrate in MIGRATIONS:
        if version <= previous_version:
            raise RuntimeError(
                'Schema migrations must have unique, increasing versions above the baseline')
        previous_version = version

        row = conn.execute(
            'SELECT name FROM schema_migrations WHERE version=?',
            (version,),
        ).fetchone()
        if row:
            if row['name'] != name:
                raise RuntimeError(
                    f'Schema migration version {version} is already recorded as '
                    f'{row["name"]!r}, not {name!r}'
                )
            continue

        migrate(conn)
        conn.execute(
            'INSERT INTO schema_migrations (version, name) VALUES (?, ?)',
            (version, name),
        )
        applied.append(name)
    return applied


def before_update_path():
    """Where the copy of the database from before its last migration is kept."""
    return f'{os.path.splitext(shared.DATABASE)[0]}.before-update.db'


def _version_on_disk():
    """The version of the database on disk: the highest in its ledger, 0 without one."""
    with get_db() as conn:
        try:
            return conn.execute('SELECT MAX(version) FROM schema_migrations').fetchone()[0] or 0
        except sqlite3.OperationalError:
            return 0  # From before the ledger.


def _copy_before_migrating(version):
    """Copy the database beside itself when this start is about to migrate it.

    A migration rewrites rows where they are and nothing migrates back down, so
    an update that goes wrong, or one the user wants to undo, had no way back
    unless they had made a backup first. One copy is kept, as the database was
    when the build before this one last ran, and the next migrating start
    replaces it.
    """
    with get_db() as conn:
        copy = sqlite3.connect(before_update_path())
        try:
            conn.backup(copy)
        finally:
            copy.close()
    log.info('Kept the database as it was at version %d: %s', version, before_update_path())


def adopt_cozy_database(folder):
    """Give a database from before v2.0.0, when the app was called Cozy, its new name.

    The database goes last, so a start that stops partway finds it under the old
    name and finishes the job: its -wal can hold changes it does not.
    """
    renamed = os.path.join(folder, os.path.splitext(os.path.basename(shared.DATABASE))[0])
    if os.path.exists(f'{renamed}.db'):
        return
    for ending in ('.before-update.db', '.db-shm', '.db-wal', '.db'):
        old = os.path.join(folder, f'cozy_chat{ending}')
        if os.path.exists(old):
            os.replace(old, renamed + ending)


def init_db():
    adopt_cozy_database(shared.DATA_DIR)
    # Whether this call is creating the database for the first time. Only a
    # brand-new install gets the bundled character cards; upgrading an existing
    # install must not drop a character into a library the user already curates.
    fresh_install = not os.path.exists(shared.DATABASE)
    if not fresh_install:
        version = _version_on_disk()
        if version < BASELINE_VERSION:
            raise RuntimeError(
                f'{shared.DATABASE} is at database version {version}. This Nanook opens '
                f'version {BASELINE_VERSION} and later, and no longer upgrades an older '
                f'one. Start Nanook at release {LAST_UPGRADING_RELEASE} once to upgrade it, '
                'then update again.'
            )
        if version < database_version():
            _copy_before_migrating(version)

    with get_db() as conn:
        # journal_mode lives in the database header, so setting it once here
        # covers every later connection. synchronous does not: it is
        # per-connection, so this line governs init_db's own writes only —
        # get_db() leaves request connections at SQLite's default of FULL.
        conn.execute('PRAGMA journal_mode=WAL')
        conn.execute('PRAGMA synchronous=NORMAL')

        # A migration that rebuilds a table drops the old one, and with foreign
        # keys on that deletes every row pointing at it. So, as SQLite's own
        # procedure for this has it, they are off for the startup transaction
        # and checked before it commits.
        conn.execute('PRAGMA foreign_keys=OFF')
        # One transaction, so concurrent startup processes cannot both observe a
        # pending migration.
        conn.execute('BEGIN IMMEDIATE')

        if not conn.execute('SELECT 1 FROM sqlite_master').fetchone():
            for table in BASELINE_TABLES:
                conn.execute(table)
            conn.execute("INSERT INTO schema_migrations (version, name) VALUES (?, 'baseline')",
                         (BASELINE_VERSION,))

        # A server restart kills any in-flight summary thread; clear stale state so
        # a chat isn't stuck showing "running" forever. Partial progress is safe:
        # the worker persists summary_json + watermark after each batch.
        conn.execute(
            "UPDATE chats SET summary_status='idle', summary_status_detail='' "
            "WHERE summary_status='running'"
        )

        applied = _run_migrations(conn)
        if applied and conn.execute('PRAGMA foreign_key_check').fetchone():
            raise RuntimeError('The database update left a link to a row that does not exist, '
                               'so it was not saved. Nothing was changed.')
        # After the migrations, since a rebuilt table comes back without its indexes.
        for index in INDEXES:
            conn.execute(index)
        # The model connection belonged to the previous process.
        conn.execute("UPDATE reply_generations SET status='interrupted' WHERE status='running'")
        if fresh_install:
            log.info('Created the database at %s', shared.DATABASE)
        elif applied:
            log.info('Migrated the database to version %d: %s',
                     database_version(), ', '.join(applied))

        # Default settings seeded once when absent. `default_characters_seeded`
        # ('0' on fresh installs, '1' on upgrades) is never reset so deleted
        # bundled characters stay deleted; `setup_pending` ('1' on fresh
        # installs) opens the first-run setup until finished or skipped.
        conn.executemany(
            'INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO NOTHING',
            (
                ('show_context_token_meter', '0'),
                ('use_character_prompts', '0'),
                ('summary_cap_pct', '10'),
                ('default_characters_seeded', '0' if fresh_install else '1'),
                ('setup_pending', '1' if fresh_install else '0'),
            ),
        )

        # Seed a default persona if the table is empty
        if conn.execute('SELECT COUNT(*) FROM personas').fetchone()[0] == 0:
            persona_id = conn.execute("INSERT INTO personas (name) VALUES ('User')").lastrowid
            conn.execute("INSERT INTO persona_versions (persona_id, tagline, is_default) VALUES (?, 'Change me!', 1)",
                         (persona_id,))

        # Bundled prompts have no flag of their own — seed_default_prompts()
        # restores whatever is missing on every start.
