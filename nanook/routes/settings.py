"""Settings and system prompt routes."""

import json
import logging
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import threading
import zipfile
from contextlib import closing
from datetime import datetime, timezone

from flask import Blueprint, request, jsonify, Response

from nanook import shared
from nanook.defaults import (
    PROMPT_TYPES, VERSIONED_NAME_RE, plain_prompt, preset_name, seed_default_prompts, version_key,
)
from nanook.schema import BASELINE_VERSION, adopt_cozy_database, before_update_path, database_version, init_db
from nanook.shared import get_db, json_body, json_download, not_found, text_field

log = logging.getLogger('nanook')

settings_bp = Blueprint('settings', __name__)


def _file_stats(path):
    """Return one regular file's size/count, or zeroes if it vanished."""
    try:
        info = os.stat(path, follow_symlinks=False)
    except OSError:
        return {'bytes': 0, 'files': 0}
    if not stat.S_ISREG(info.st_mode):
        return {'bytes': 0, 'files': 0}
    return {'bytes': info.st_size, 'files': 1}


def _directory_stats(path, *, excluded_paths=()):
    """Recursively count regular files without following links."""
    excluded = {os.path.normcase(os.path.abspath(p)) for p in excluded_paths}
    totals = {'bytes': 0, 'files': 0}

    def scan(directory):
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    entry_path = os.path.normcase(os.path.abspath(entry.path))
                    if entry_path in excluded:
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            scan(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            info = entry.stat(follow_symlinks=False)
                            totals['bytes'] += info.st_size
                            totals['files'] += 1
                    except OSError:
                        # A cache entry or upload may disappear between scandir
                        # and stat. Storage figures are a point-in-time view, so
                        # skipping that file is more useful than failing it all.
                        continue
        except OSError:
            return

    scan(path)
    return totals


def _database_paths():
    return (
        shared.DATABASE,
        f'{shared.DATABASE}-wal',
        f'{shared.DATABASE}-shm',
        f'{shared.DATABASE}-journal',
    )


def collect_storage_stats():
    """Measure durable Nanook data separately from its thumbnail cache."""
    database_paths = _database_paths()
    database = {'bytes': 0, 'files': 0}
    for path in database_paths:
        measured = _file_stats(path)
        database['bytes'] += measured['bytes']
        database['files'] += measured['files']

    known_directories = (
        shared.CHARACTERS_DIR,
        shared.PERSONAS_DIR,
        shared.THEMES_DIR,
        shared.THUMBS_DIR,
    )
    # The copy from before the last migration is not the user's data twice over.
    excluded = (*known_directories, *database_paths, before_update_path())
    categories = {
        'database': database,
        'characters': _directory_stats(shared.CHARACTERS_DIR),
        'personas': _directory_stats(shared.PERSONAS_DIR),
        'themes': _directory_stats(shared.THEMES_DIR),
        'other': _directory_stats(shared.DATA_DIR, excluded_paths=excluded),
    }
    cache = _directory_stats(shared.THUMBS_DIR)
    return {
        'user_data_bytes': sum(item['bytes'] for item in categories.values()),
        'categories': categories,
        'cache': cache,
    }

# The rows of the settings table the page can write.
SETTINGS_KEYS = {
    'active_system_prompt',
    'show_context_token_meter',
    'use_character_prompts',
    # Auto Summaries — configuration (per-chat enablement lives on the chat row)
    'summary_cap_pct',
    'setup_pending',
}

# What the settings routes read and write on the connection in use instead:
# its own columns, and what its settings_json holds.
CONNECTION_COLUMNS = ('api_endpoint', 'api_key', 'api_model', 'context_max_tokens')
CONNECTION_EXTRAS = (
    'sampler_temperature', 'sampler_top_p', 'sampler_top_k',
    'sampler_min_p', 'sampler_max_tokens', 'sampler_repetition_penalty',
    'sampler_dynatemp_range', 'sampler_dynatemp_exponent',
    'sampler_top_n_sigma',
    'sampler_repeat_last_n',
    'sampler_presence_penalty', 'sampler_frequency_penalty',
    'sampler_dry_multiplier', 'sampler_dry_base',
    'sampler_dry_allowed_length', 'sampler_dry_penalty_last_n',
    'sampler_xtc_probability', 'sampler_xtc_threshold',
    'sampler_seed',
    'active_samplers',
    'extra_request_params',
)
# The summarizer's connection has these, sent as summary_api_endpoint and so on.
SUMMARY_COLUMNS = ('api_endpoint', 'api_key', 'api_model')

# Settings keys holding secrets: masked on read, and skipped on write when the
# masked placeholder is echoed back (so the real value isn't clobbered).
SECRET_KEYS = ('api_key', 'summary_api_key')


def mask_secret(value, field='api_key'):
    if value:
        return {
            f'{field}_masked': value[:3] + '…' + value[-4:] if len(value) > 8 else '•••••',
            f'{field}_set': True,
        }
    return {f'{field}_masked': '', f'{field}_set': False}


def is_masked_secret(value):
    value = '' if value is None else str(value).strip()
    # Empty is an explicit clear. Only the UI's masked placeholder is ignored.
    return bool(value) and (value.startswith('••') or '…' in value)


def _connection_in_use(conn, role='active'):
    """The connection row that chats use, or with ``'summary'`` the summarizer's."""
    return conn.execute(
        f'SELECT c.* FROM app_state a JOIN connections c ON c.id = a.{role}_connection_id'
    ).fetchone()


def get_settings():
    """Every setting by name, those of the connections in use among them."""
    with get_db() as conn:
        s = {r['key']: r['value'] for r in conn.execute('SELECT key, value FROM settings')}
        active = _connection_in_use(conn)
        summary = _connection_in_use(conn, 'summary')
    s.update(json.loads(active['settings_json']))
    s.update({key: active[key] for key in CONNECTION_COLUMNS})
    s.update({f'summary_{key}': summary[key] for key in SUMMARY_COLUMNS})
    s['active_connection_id'] = active['id']
    return s


def _setting_value(value):
    return '' if value is None else str(value).strip()


def upsert_setting(conn, key, value):
    conn.execute(
        'INSERT INTO settings (key, value) VALUES (?, ?) '
        'ON CONFLICT(key) DO UPDATE SET value=excluded.value',
        (key, value)
    )


@settings_bp.route('/api/settings', methods=['GET'])
def read_settings():
    s = get_settings()
    # Never send full secret values to the frontend — mask them and strip the raw key.
    for key in SECRET_KEYS:
        s.update(mask_secret(s.get(key, ''), key))
        s.pop(key, None)
    # Half of the sign-in cookie's signing key (nanook/auth.py); the page has no use for it.
    s.pop('secret_key', None)
    return jsonify(s)


@settings_bp.route('/api/storage-stats', methods=['GET'])
def storage_stats():
    return jsonify(collect_storage_stats())


def _switched_elsewhere(conn, data):
    """The 409 for a page that shows another connection than the one in use, or None.

    Another device can switch while a page is open, and what that page saves
    would land on a connection it does not show.
    """
    shown = data.get('active_connection_id')
    if shown is not None and shown != _connection_in_use(conn)['id']:
        return jsonify({'error': 'The API connection was switched on another device. Reload Nanook to see it.'}), 409


def _update_connection(conn, row, fields):
    """Save the *fields* of one connection, all in the one row that holds them."""
    extras = json.loads(row['settings_json'])
    extras.update({key: fields[key] for key in CONNECTION_EXTRAS if key in fields})
    values = [fields.get(key, row[key]) for key in CONNECTION_COLUMNS]
    conn.execute('UPDATE connections SET api_endpoint=?, api_key=?, api_model=?, '
                 'context_max_tokens=?, settings_json=? WHERE id=?',
                 (*values, json.dumps(extras), row['id']))


@settings_bp.route('/api/settings', methods=['PUT'])
def write_settings():
    # An explicit empty string clears a value. A secret's own mask sent back is
    # skipped, so the stored key isn't clobbered by it.
    data = json_body()
    fields = {key: _setting_value(value) for key, value in data.items()
              if not (key in SECRET_KEYS and is_masked_secret(value))}
    with get_db() as conn:
        # The write lock comes first: a connection is read, changed and written back.
        conn.execute('BEGIN IMMEDIATE')
        refused = _switched_elsewhere(conn, data)
        if refused:
            return refused
        for key in SETTINGS_KEYS & fields.keys():
            upsert_setting(conn, key, fields[key])
        _update_connection(conn, _connection_in_use(conn), fields)
        _update_connection(conn, _connection_in_use(conn, 'summary'),
                           {key: fields[f'summary_{key}'] for key in SUMMARY_COLUMNS if f'summary_{key}' in fields})
    return read_settings()


# ── System prompts CRUD ────────────────────────────────────────────────────

def _prompt_order(prompt):
    """Group a prompt's editions together, newest first.

    Sorted here rather than in SQL, where "NanoBear v2.10" would rank below
    "NanoBear v2.2".
    """
    match = VERSIONED_NAME_RE.match(prompt['name'])
    major, minor = version_key(prompt['name'])
    return ((match.group(1) if match else prompt['name']).lower(), -major, -minor)


@settings_bp.route('/api/system-prompts', methods=['GET'])
def list_system_prompts():
    with get_db() as conn:
        rows = conn.execute('SELECT * FROM system_prompts').fetchall()
        return jsonify(sorted((dict(r) for r in rows), key=_prompt_order))


# What a prompt holds besides its name, and what each is when a new prompt
# leaves it out.
NEW_PROMPT = {
    'content': '',
    'post_history_content': '',
    'type': 'roleplay',
}


def _prompt_fields(data, fallback):
    """Read a prompt's fields out of a request body or an imported file.

    A field ``data`` leaves out takes its value from ``fallback``: the defaults
    for a new prompt, the stored row for an edit. Returns ``(fields, invalid)``,
    where ``invalid`` is None, or the 400 response for a field that is not a
    string or a type that does not exist.
    """
    fields = {}
    for key in NEW_PROMPT:
        fields[key] = data.get(key, fallback[key])
        if not isinstance(fields[key], str):
            return None, (jsonify({'error': f'"{key}" must be a string'}), 400)
    if fields['type'] not in PROMPT_TYPES:
        return None, (jsonify({'error': '"type" must be "roleplay" or "story"'}), 400)
    return fields, None


def _insert_prompt(conn, name, fields):
    """Store a new prompt and return its row as a dict."""
    cur = conn.execute(
        'INSERT INTO system_prompts (name, content, post_history_content, type) VALUES (?, ?, ?, ?)',
        (name, fields['content'], fields['post_history_content'], fields['type'])
    )
    return dict(conn.execute(
        'SELECT * FROM system_prompts WHERE id = ?', (cur.lastrowid,)
    ).fetchone())


@settings_bp.route('/api/system-prompts', methods=['POST'])
def create_system_prompt():
    data = json_body()
    name = text_field(data, 'name')
    if not name:
        return jsonify({'error': 'name is required'}), 400
    fields, invalid = _prompt_fields(data, NEW_PROMPT)
    if invalid:
        return invalid
    fields['content'] = fields['content'].strip()
    with get_db() as conn:
        if conn.execute('SELECT 1 FROM system_prompts WHERE name = ?', (name,)).fetchone():
            return jsonify({'error': f'A prompt named "{name}" already exists'}), 409
        return jsonify(_insert_prompt(conn, name, fields)), 201


@settings_bp.route('/api/system-prompts/<int:prompt_id>', methods=['PUT'])
def update_system_prompt(prompt_id):
    data = json_body()
    with get_db() as conn:
        row = conn.execute('SELECT * FROM system_prompts WHERE id = ?', (prompt_id,)).fetchone()
        if not row:
            return not_found('System prompt')
        name = text_field(data, 'name') or row['name']
        fields, invalid = _prompt_fields(data, row)
        if invalid:
            return invalid
        if conn.execute(
            'SELECT 1 FROM system_prompts WHERE name = ? AND id != ?', (name, prompt_id)
        ).fetchone():
            return jsonify({'error': f'A prompt named "{name}" already exists'}), 409
        conn.execute(
            'UPDATE system_prompts SET name = ?, content = ?, post_history_content = ?, type = ?, '
            'updated_at = CURRENT_TIMESTAMP WHERE id = ?',
            (name, fields['content'], fields['post_history_content'], fields['type'], prompt_id)
        )
        updated = conn.execute('SELECT * FROM system_prompts WHERE id = ?', (prompt_id,)).fetchone()
        return jsonify(dict(updated))


@settings_bp.route('/api/system-prompts/<int:prompt_id>', methods=['DELETE'])
def delete_system_prompt(prompt_id):
    with get_db() as conn:
        if conn.execute('DELETE FROM system_prompts WHERE id = ?', (prompt_id,)).rowcount == 0:
            return not_found('System prompt')
        return jsonify({'success': True})


# ── System prompt import / export ─────────────────────────────────────────


@settings_bp.route('/api/system-prompts/import', methods=['POST'])
def import_system_prompt():
    """Create a paired prompt from an uploaded JSON file.

    Expects multipart upload with a ``file`` field whose contents parse as
    ``{"content": str, "post_history_content": str, "type": "roleplay" | "story"}``,
    roleplay for a file from before there were types. A file
    exported before the fixed layout holds two templates, and comes in as their
    plain text (plain_prompt() in nanook/defaults.py).

    The filename is the preset's name, version included ("NanoBear v3.1.json"),
    as for the bundled presets, and a name inside the file is not read. So a
    newer edition of one already installed sits beside it, while a name already
    taken is refused with 409.
    """
    if not request.files or 'file' not in request.files:
        return jsonify({'error': 'No file uploaded'}), 400
    try:
        payload = json.loads(request.files['file'].read().decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        return jsonify({'error': f'Invalid JSON: {e}'}), 400
    if not isinstance(payload, dict):
        return jsonify({'error': 'Expected a JSON object'}), 400

    fields, invalid = _prompt_fields(payload, NEW_PROMPT)
    if invalid:
        return invalid
    name = preset_name(request.files['file'].filename)
    if not name:
        return jsonify({'error': 'The file has no name'}), 400
    fields['content'], fields['post_history_content'] = plain_prompt(
        fields['content'], fields['post_history_content'])

    with get_db() as conn:
        if conn.execute('SELECT 1 FROM system_prompts WHERE name = ?', (name,)).fetchone():
            return jsonify({'error': f'A prompt named "{name}" already exists'}), 409
        prompt = _insert_prompt(conn, name, fields)
        log.info('Imported the prompt %s', name)
        return jsonify(prompt), 201


@settings_bp.route('/api/system-prompts/<int:prompt_id>/export', methods=['GET'])
def export_system_prompt(prompt_id):
    """Download a paired prompt as a {content, post_history_content, type} JSON file."""
    with get_db() as conn:
        row = conn.execute(
            'SELECT name, content, post_history_content, type FROM system_prompts WHERE id = ?',
            (prompt_id,)
        ).fetchone()
        if not row:
            return not_found('System prompt')

    body = {
        'content': row['content'],
        'post_history_content': row['post_history_content'],
        'type': row['type'],
    }
    # Import names the preset by this filename, so it keeps all of the name but
    # the characters a file can't be called by. safe_download_name() would drop
    # the version's dot.
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', '', row['name']).strip() or 'prompt'
    return json_download(body, f'{stem}.json')


# ── API presets ───────────────────────────────────────────────────────────
# A preset is a connection with a name. What it holds is changed through
# /api/settings while it is the one in use.

def _use_connection(conn, connection_id):
    """Make a connection the one in use, and drop the one it replaces if that
    was never saved as a preset."""
    replaced = _connection_in_use(conn)
    conn.execute('UPDATE app_state SET active_connection_id = ?', (connection_id,))
    if connection_id != replaced['id'] and replaced['name'] is None:
        conn.execute('DELETE FROM connections WHERE id = ?', (replaced['id'],))


@settings_bp.route('/api/presets', methods=['GET'])
def list_presets():
    with get_db() as conn:
        rows = conn.execute('SELECT id, name FROM connections WHERE name IS NOT NULL '
                            'ORDER BY created_at, id').fetchall()
        return jsonify([dict(r) for r in rows])


@settings_bp.route('/api/presets', methods=['POST'])
def create_preset():
    """Save the connection in use under a new name, and use that one from here on."""
    data = json_body()
    name = text_field(data, 'name')
    if not name:
        return jsonify({'error': 'name is required'}), 400
    with get_db() as conn:
        conn.execute('BEGIN IMMEDIATE')
        refused = _switched_elsewhere(conn, data)
        if refused:
            return refused
        if conn.execute('SELECT 1 FROM connections WHERE name = ?', (name,)).fetchone():
            return jsonify({'error': f'A preset named "{name}" already exists'}), 409
        columns = ', '.join((*CONNECTION_COLUMNS, 'settings_json'))
        preset_id = conn.execute(
            f'INSERT INTO connections (name, {columns}) SELECT ?, {columns} FROM connections WHERE id = ?',
            (name, _connection_in_use(conn)['id'])
        ).lastrowid
        _use_connection(conn, preset_id)
        return jsonify({'id': preset_id, 'name': name}), 201


@settings_bp.route('/api/presets/<int:preset_id>', methods=['PUT'])
def rename_preset(preset_id):
    name = text_field(json_body(), 'name')
    if not name:
        return jsonify({'error': 'name is required'}), 400
    with get_db() as conn:
        if conn.execute(
            'SELECT 1 FROM connections WHERE name = ? AND id != ?', (name, preset_id)
        ).fetchone():
            return jsonify({'error': f'A preset named "{name}" already exists'}), 409
        if conn.execute('UPDATE connections SET name = ? WHERE id = ? AND name IS NOT NULL',
                        (name, preset_id)).rowcount == 0:
            return not_found('Preset')
        return jsonify({'id': preset_id, 'name': name})


@settings_bp.route('/api/presets/<int:preset_id>', methods=['DELETE'])
def delete_preset(preset_id):
    """Delete a preset. The one in use only loses its name, so chats keep working."""
    with get_db() as conn:
        conn.execute('BEGIN IMMEDIATE')
        if preset_id == _connection_in_use(conn)['id']:
            sql = 'UPDATE connections SET name = NULL WHERE id = ? AND name IS NOT NULL'
        else:
            sql = 'DELETE FROM connections WHERE id = ? AND name IS NOT NULL'
        if conn.execute(sql, (preset_id,)).rowcount == 0:
            return not_found('Preset')
        return jsonify({'success': True})


@settings_bp.route('/api/presets/<int:preset_id>/activate', methods=['POST'])
def activate_preset(preset_id):
    with get_db() as conn:
        conn.execute('BEGIN IMMEDIATE')
        if not conn.execute('SELECT 1 FROM connections WHERE id = ? AND name IS NOT NULL',
                            (preset_id,)).fetchone():
            return not_found('Preset')
        _use_connection(conn, preset_id)
    return read_settings()


# ── Backup and restore ─────────────────────────────────────────────────────
#
# A backup is a zip of the data directory plus a manifest naming the schema
# version it was taken at. The thumbnail cache is left out — it is rebuilt on
# demand — and the database travels as a snapshot taken through SQLite's backup
# API, so a write in flight cannot tear it and the -wal/-shm sidecars have
# nothing left to say.
#
# Restoring is destructive by design: the data directory is emptied and the
# archive takes its place. init_db() then runs, so a backup from an older build
# is migrated up exactly as a normal start would migrate it. One from before
# the baseline is refused, as a start on its database would be.

BACKUP_MANIFEST = 'nanook-backup.json'
# In a backup from before v2.0.0, when the app was called Cozy.
COZY_BACKUP_MANIFEST = 'cozy-backup.json'

# A backup is an archive of the user's own data directory, so it dwarfs the
# app-wide upload cap, which is sized for one character card. Flask falls back
# to that cap when a per-request limit is None, so this has to be a number
# rather than "no limit": large enough that no real library meets it.
RESTORE_MAX_BYTES = 64 * 1024 ** 3

# One restore at a time. Two of them interleaved have one setting the data
# directory's contents aside while the other is moving files into it, so each
# takes away part of what the other restored.
_RESTORE_LOCK = threading.Lock()


def _database_snapshot(path):
    """Copy the live database to *path* through SQLite's backup API, less the
    sign-in secret, and return the snapshot's schema version.

    That secret stays with this install (nanook/auth.py): a backup holding it,
    plus one sign-in cookie, would let the password be guessed offline.
    Deleting the row is not enough. The backup API copies pages whole, so the
    copy also holds every place the row used to sit before the table around it
    grew, and VACUUM rebuilds the file from the rows that are left.
    """
    with get_db() as conn:
        with closing(sqlite3.connect(path)) as destination:
            conn.backup(destination)
            destination.execute("DELETE FROM settings WHERE key = 'secret_key'")
            destination.commit()
            destination.execute('VACUUM')
            row = destination.execute('SELECT MAX(version) FROM schema_migrations').fetchone()
            return row[0] or 0


def _backup_payload_files():
    """Yield (path, archive name) for every data file that travels.

    The database and its sidecars are covered by the snapshot and the thumbnail
    cache is rebuildable, so both are skipped here. So is the copy from before
    the last migration: it is an older database, with the sign-in secret in it.
    """
    skipped = {
        os.path.normcase(os.path.abspath(p))
        for p in (shared.THUMBS_DIR, *_database_paths(), before_update_path())
    }
    for directory, dirnames, filenames in os.walk(shared.DATA_DIR):
        dirnames[:] = [
            name for name in dirnames
            if os.path.normcase(os.path.abspath(os.path.join(directory, name))) not in skipped
        ]
        for filename in filenames:
            full = os.path.join(directory, filename)
            if os.path.normcase(os.path.abspath(full)) in skipped:
                continue
            yield full, os.path.relpath(full, shared.DATA_DIR).replace(os.sep, '/')


def _write_backup(archive_file):
    with tempfile.TemporaryDirectory() as workspace:
        snapshot = os.path.join(workspace, 'nanook_chat.db')
        schema_version = _database_snapshot(snapshot)
        manifest = {
            'app': 'nanook',
            'schema_version': schema_version,
            'build': shared.BUILD_INFO.display,
            'created_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        }
        with zipfile.ZipFile(archive_file, 'w', zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(BACKUP_MANIFEST, json.dumps(manifest, indent=2))
            archive.write(snapshot, os.path.basename(shared.DATABASE))
            for full, arcname in _backup_payload_files():
                archive.write(full, arcname)


@settings_bp.route('/api/backup', methods=['GET'])
def download_backup():
    """Download the whole data directory as a restorable zip.

    Streamed from a temp copy that this response owns and deletes when it ends,
    and deliberately **not** resumable. Every request builds a fresh archive, so
    a client that fetches byte ranges — Chrome splits a download of a few
    megabytes across parallel range requests — would stitch together pieces of
    several different archives and save a corrupt zip. Advertising no ranges
    keeps it to one stream of one archive.
    """
    archive = tempfile.TemporaryFile()
    try:
        _write_backup(archive)
        size = archive.tell()
        archive.seek(0)
        log.info('Made a backup of %.1f MB', size / 1e6)
    except Exception:
        archive.close()
        raise

    # HEAD sends no body, so cleanup must also work without a first read.
    stream = iter(lambda: archive.read(256 * 1024), b'')
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    response = Response(stream, mimetype='application/zip', headers={
        'Content-Length': str(size),
        'Content-Disposition': f'attachment; filename="nanook-backup-{stamp}.zip"',
        'Accept-Ranges': 'none',
        'Cache-Control': 'no-store',
    })
    response.call_on_close(archive.close)
    return response


def _usable_database(path):
    """True when *path* is a database this build opens.

    Checked while the archive is still staged, because the alternative is
    finding out after the data directory has already been emptied. SQLite has
    to read it, and its own ledger has to put it where the manifest did: an
    empty file opens as a database with nothing in it, and init_db() refuses
    one below the baseline, which it used to do after the old data was gone.
    """
    try:
        with closing(sqlite3.connect(path)) as connection:
            version = connection.execute('SELECT MAX(version) FROM schema_migrations').fetchone()[0]
    except sqlite3.Error:
        return False
    return version is not None and BASELINE_VERSION <= version <= database_version()


def _name_outside_its_folder(path):
    """The first file the database at *path* names outside its own folder, or
    None.

    The routes join `characters.filename` and `personas.avatar_path` onto their
    folders and read, write or delete whatever that names, and a restore is the
    one way in for a name Nanook did not make itself. A row naming
    '../../.ssh/id_ed25519' had the card export send that file back, an avatar
    upload overwrite it and Delete remove it.
    """
    with closing(sqlite3.connect(path)) as connection:
        names = connection.execute(
            'SELECT filename FROM characters UNION ALL '
            "SELECT avatar_path FROM personas WHERE avatar_path IS NOT NULL AND avatar_path != ''"
        ).fetchall()
    return next((name for (name,) in names if not isinstance(name, str)
                 or name in ('', '.', '..') or name != os.path.basename(name)), None)


def _stage_backup(archive, staged):
    """Extract *archive* into *staged*, refusing any member that escapes it."""
    root = os.path.abspath(staged)
    for member in archive.infolist():
        if member.is_dir() or member.filename in (BACKUP_MANIFEST, COZY_BACKUP_MANIFEST):
            continue
        target = os.path.abspath(os.path.join(root, member.filename))
        if not target.startswith(root + os.sep):
            raise ValueError(f'unsafe path {member.filename!r}')
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with archive.open(member) as source, open(target, 'wb') as out:
            shutil.copyfileobj(source, out)


def _room_to_restore(archive, workspace):
    """Whether *archive* fits unpacked, both where it is staged and where it lands.

    The old data stays until the backup is in place (_replace_data_dir()), so
    the room it takes up does not count. The sizes come from the archive's own
    index, and zipfile never writes more for a member than its index says.
    """
    unpacked = sum(member.file_size for member in archive.infolist())
    return unpacked <= min(shutil.disk_usage(workspace).free,
                           shutil.disk_usage(shared.DATA_DIR).free)


def _replace_data_dir(staged, finish):
    """Put the staged backup where the data directory's contents were.

    The old contents are only set aside, in a folder inside the data directory
    so that each is one rename away, and deleted once the whole backup has
    landed and *finish* (the migration the backup needs) has run on it. A move
    that fails partway used to leave whatever had landed and nothing of the old
    data, and a migration that failed found the old data already deleted. Now
    what landed is removed, the old contents are renamed back, and the error is
    returned for the route to report.
    """
    aside = tempfile.mkdtemp(prefix='.restore-', dir=shared.DATA_DIR)
    landed = []
    in_place = False
    try:
        for name in os.listdir(shared.DATA_DIR):
            if name != os.path.basename(aside):
                os.rename(os.path.join(shared.DATA_DIR, name), os.path.join(aside, name))
        for name in os.listdir(staged):
            landed.append(os.path.join(shared.DATA_DIR, name))
            shutil.move(os.path.join(staged, name), landed[-1])
        in_place = True
        for directory in (shared.CHARACTERS_DIR, shared.PERSONAS_DIR,
                          shared.THEMES_DIR, shared.THUMBS_DIR):
            os.makedirs(directory, exist_ok=True)
        finish()
    except Exception as error:
        if in_place:
            # Everything here now came from the backup or from *finish*.
            landed = [os.path.join(shared.DATA_DIR, name) for name in os.listdir(shared.DATA_DIR)
                      if name != os.path.basename(aside)]
        for path in landed:
            if os.path.isdir(path):
                shutil.rmtree(path, ignore_errors=True)
            else:
                try:
                    os.remove(path)
                except OSError:
                    pass
        for name in os.listdir(aside):
            os.rename(os.path.join(aside, name), os.path.join(shared.DATA_DIR, name))
        os.rmdir(aside)
        return error
    shutil.rmtree(aside, ignore_errors=True)


@settings_bp.route('/api/backup/restore', methods=['POST'])
def restore_backup():
    """Replace the data directory with the contents of an uploaded backup."""
    # A backup is as large as the library it came from, so the app-wide upload
    # cap — sized for a character card — does not apply to Nanook's own archive.
    request.max_content_length = RESTORE_MAX_BYTES
    upload = request.files.get('file')
    if not upload:
        return jsonify({'error': 'No file uploaded'}), 400
    known_version = database_version()
    with _RESTORE_LOCK, tempfile.TemporaryDirectory() as workspace:
        staged = os.path.join(workspace, 'data')
        os.makedirs(staged)
        try:
            with zipfile.ZipFile(upload.stream) as archive:
                names = archive.namelist()
                from_cozy = BACKUP_MANIFEST not in names and COZY_BACKUP_MANIFEST in names
                manifest = json.loads(archive.read(COZY_BACKUP_MANIFEST if from_cozy else BACKUP_MANIFEST))
                if not isinstance(manifest, dict) or manifest.get('app') != ('cozy' if from_cozy else 'nanook'):
                    raise ValueError('no Nanook manifest')
                version = manifest.get('schema_version')
                if isinstance(version, bool) or not isinstance(version, int):
                    raise ValueError('manifest names no schema version')
                if ('cozy_chat.db' if from_cozy else os.path.basename(shared.DATABASE)) not in names:
                    raise ValueError('no database in the archive')
                if version > known_version:
                    return jsonify({'error':
                        'This backup was made by a newer version of Nanook '
                        f'(database version {version}, this build understands '
                        f'{known_version}). Update Nanook, then restore it.'}), 409
                if version < BASELINE_VERSION:
                    return jsonify({'error':
                        'This backup was made by an older version of Nanook '
                        f'(database version {version}, this build opens '
                        f'{BASELINE_VERSION} and later). Nothing was changed.'}), 409
                if not _room_to_restore(archive, workspace):
                    return jsonify({'error':
                        'There is not enough free disk space to unpack this '
                        'backup. Nothing was changed.'}), 507
                _stage_backup(archive, staged)
            adopt_cozy_database(staged)
            staged_database = os.path.join(staged, os.path.basename(shared.DATABASE))
            if not _usable_database(staged_database):
                raise ValueError('the database in it is not one this Nanook can open')
            outside = _name_outside_its_folder(staged_database)
            if outside is not None:
                raise ValueError(f'its database names a file outside the data folder, {outside!r}')
            # A backup carries no sign-in secret (_database_snapshot()). Put this
            # install's in before it lands, or the next start would make a new
            # one and sign every device out (nanook/auth.py).
            with get_db() as conn:
                secret = conn.execute("SELECT value FROM settings WHERE key='secret_key'").fetchone()
            if secret:
                with closing(sqlite3.connect(staged_database)) as staged_conn:
                    upsert_setting(staged_conn, 'secret_key', secret['value'])
                    staged_conn.commit()
        except (zipfile.BadZipFile, KeyError, ValueError, UnicodeDecodeError, sqlite3.Error) as e:
            return jsonify({'error': f'That file is not a Nanook backup ({e}).'}), 400

        def finish():
            # An older backup arrives at whatever schema it was taken at, so
            # upgrade it and restore any bundled prompt it predates, the way a
            # start would. Both run before the old data is deleted.
            init_db()
            seed_default_prompts()

        failure = _replace_data_dir(staged, finish)
        if failure:
            log.error('Restore failed and was undone: %s', failure)
            return jsonify({'error':
                f'The restore failed partway ({failure}). Your data was put '
                'back as it was.'}), 500
    log.info('Restored a backup made at database version %d', version)
    return jsonify({'success': True, 'schema_version': version})
