"""Character routes — file-based character card storage with PNG embedding."""

import json
import logging
import os
from urllib.parse import quote

from flask import Blueprint, request, jsonify, Response
from werkzeug.utils import secure_filename

from cozy import shared
from cozy.card_store import (
    CARD_DATA_DEFAULTS, bytes_crc, card_data_fields, ensure_png, file_crc_cached, get_character_card,
    has_placeholder_image, normalize_to_v2, normalize_character_book, read_character_card, read_character_card_cached,
    write_character_card,
)
from cozy.shared import avatar_upload, get_db, json_body, json_download, not_found, write_file_atomic
from cozy.png_utils import make_minimal_png, parse_card, write_png_chara, extract_png_chara

log = logging.getLogger('cozy')

characters_bp = Blueprint('characters', __name__)

ALLOWED_UPDATE_KEYS = set(CARD_DATA_DEFAULTS)
UNREADABLE_IMAGE = 'That file is not an image Cozy can read'


def _unique_filename(name):
    """Return a non-colliding PNG filename in shared.CHARACTERS_DIR based on *name*."""
    # Cut short, since a file name holds 255 bytes: a longer name could not be
    # written at all, and the character was refused with a server error.
    base = (secure_filename(name) or 'character')[:100]
    if base.lower().endswith('.png'):
        base = base[:-4]
    candidate = f"{base}.png"
    counter = 2
    while os.path.exists(os.path.join(shared.CHARACTERS_DIR, candidate)):
        candidate = f"{base}_{counter}.png"
        counter += 1
    return candidate


def _char_to_dict(row, card_data=None):
    """Merge a DB character row with parsed card data into an API response dict."""
    missing = bool(row['missing'])
    d = {
        'id': row['id'],
        'filename': row['filename'],
        'missing': missing,
        'pinned': row['pinned_at'] is not None,
        'pinned_at': row['pinned_at'],
        'archived': bool(row['archived']),
        'created_at': row['created_at'],
    }
    if missing:
        d['name'] = row['filename'].rsplit('.', 1)[0]
        d['avatar_url'] = None
        return d

    # A card with no picture of its own reports none, so the UI draws initials
    # rather than scaling up the placeholder's single pixel.
    path = os.path.join(shared.CHARACTERS_DIR, row['filename'])
    d['avatar_url'] = (
        None if has_placeholder_image(path)
        else f"/characters/{quote(row['filename'])}?v={row['crc']}"
    )
    d.update(card_data_fields(card_data or {}))
    if not d.get('name'):
        d['name'] = row['filename'].rsplit('.', 1)[0]
    return d


def _char_dict(row):
    """Return a character row merged with its cached card data as a dict."""
    if row['missing']:
        return _char_to_dict(row)
    # Cached reader: this path only serializes the card, never mutates it.
    card = read_character_card_cached(os.path.join(shared.CHARACTERS_DIR, row['filename']))
    return _char_to_dict(row, card)


def _char_json(row):
    return jsonify(_char_dict(row))


def _save_new_character(name, png_bytes, card_data):
    """Write a new character PNG, index it in the DB, and return a 201 response."""
    filename = _unique_filename(name)
    write_file_atomic(os.path.join(shared.CHARACTERS_DIR, filename), png_bytes)
    crc = bytes_crc(png_bytes)
    with get_db() as conn:
        cur = conn.execute(
            'INSERT INTO characters (filename, crc) VALUES (?, ?)', (filename, crc)
        )
        row = conn.execute('SELECT * FROM characters WHERE id=?', (cur.lastrowid,)).fetchone()
        return jsonify(_char_to_dict(row, card_data)), 201


def _replace_character_file(conn, row, png_bytes, card_data):
    """Overwrite a character's PNG in place, update its CRC, and return JSON."""
    filepath = os.path.join(shared.CHARACTERS_DIR, row['filename'])
    write_file_atomic(filepath, png_bytes)
    conn.execute('UPDATE characters SET crc=? WHERE id=?', (bytes_crc(png_bytes), row['id']))
    updated = conn.execute('SELECT * FROM characters WHERE id=?', (row['id'],)).fetchone()
    return jsonify(_char_to_dict(updated, card_data))


def _sync_characters(conn):
    """Reconcile data/characters/ folder with the DB index."""
    # Scan disk. scandir gives is_file() straight from the directory read, and
    # file_crc_cached does the one stat it needs, so an unchanged library costs
    # a stat per card here instead of a full read of every file.
    disk_files = {}
    with os.scandir(shared.CHARACTERS_DIR) as entries:
        for entry in entries:
            name = entry.name
            if not name.lower().endswith('.png') or name.startswith('.'):
                continue
            if not entry.is_file():
                continue
            crc = file_crc_cached(entry.path)
            if crc is not None:      # vanished between listing and stat
                disk_files[name] = crc

    # Fetch DB records
    db_rows = conn.execute('SELECT * FROM characters').fetchall()
    db_by_crc = {}
    for r in db_rows:
        db_by_crc.setdefault(r['crc'], r)
    db_by_filename = {r['filename']: r for r in db_rows}
    matched_ids = set()

    # Pass 1: a file whose exact name is already indexed keeps that row. This
    # has to finish before any CRC matching starts — byte-identical cards share
    # a CRC, so a copy processed first would otherwise claim the original's row
    # and rename it, dropping the original from the listing entirely.
    unclaimed = []
    for filename, crc in disk_files.items():
        row = db_by_filename.get(filename)
        if row is None:
            unclaimed.append((filename, crc))
            continue
        matched_ids.add(row['id'])
        if row['crc'] != crc or row['missing']:
            conn.execute('UPDATE characters SET crc=?, missing=0 WHERE id=?',
                         (crc, row['id']))

    # Pass 2: whatever is left is either a rename or genuinely new. Only an
    # unclaimed row can be moved, so a filename is never assigned to two rows.
    for filename, crc in unclaimed:
        row = db_by_crc.get(crc)
        if row is not None and row['id'] not in matched_ids:
            matched_ids.add(row['id'])
            conn.execute('UPDATE characters SET filename=?, missing=0 WHERE id=?',
                         (filename, row['id']))
            continue

        cur = conn.execute(
            'INSERT INTO characters (filename, crc) VALUES (?, ?)',
            (filename, crc)
        )
        matched_ids.add(cur.lastrowid)

    for row in db_rows:
        if row['id'] not in matched_ids and not row['missing']:
            conn.execute('UPDATE characters SET missing=1 WHERE id=?', (row['id'],))


# ── Character routes (file-based storage) ──────────────────────────────────

@characters_bp.route('/api/characters', methods=['GET'])
def list_characters():
    with get_db() as conn:
        _sync_characters(conn)
        rows = conn.execute(
            'SELECT * FROM characters ORDER BY created_at ASC'
        ).fetchall()
        # When each character was last written to, for the sidebar's Recent.
        # Your own messages only: opening a character saves its greeting, and
        # looking at someone is not chatting with them. Each chat is walked
        # back from its newest message to your last one through the
        # (chat_id, id) index, which reads a row or two per chat; joining and
        # taking MAX(created_at) read every message in the database, on a
        # request the page waits for at every load.
        last_chat_at = dict(conn.execute(
            'SELECT c.character_id, MAX((SELECT created_at FROM messages '
            "WHERE chat_id = c.id AND role = 'user' ORDER BY id DESC LIMIT 1)) "
            'FROM chats c GROUP BY c.character_id'
        ).fetchall())
        # When each character's chats were last opened or written in, on any
        # device, so a fresh page picks up where you left off.
        last_used_at = dict(conn.execute(
            "SELECT character_id, MAX(MAX(COALESCE(opened_at, '')), MAX(updated_at)) "
            'FROM chats GROUP BY character_id'
        ).fetchall())
        result = []
        for row in rows:
            item = _char_dict(row)
            item['last_chat_at'] = last_chat_at.get(row['id'])
            item['last_used_at'] = last_used_at.get(row['id'])
            result.append(item)
        return jsonify(result)


@characters_bp.route('/api/characters', methods=['POST'])
def create_character():
    try:
        data = json.loads(request.form.get('data', '{}'))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return jsonify({'error': 'Invalid character data'}), 400
    if not isinstance(data, dict):
        return jsonify({'error': 'Invalid character data'}), 400
    if not isinstance(data.get('name'), str) or not data['name'].strip():
        return jsonify({'error': 'name is required'}), 400

    card = normalize_to_v2(data)
    # The card data lives inside the PNG, so a character created without a
    # picture still needs one: the placeholder JSON imports already use.
    image = request.files.get('image')
    try:
        png_bytes = ensure_png(image.read()) if image else make_minimal_png()
    except ValueError:
        return jsonify({'error': UNREADABLE_IMAGE}), 400
    png_bytes = write_png_chara(png_bytes, card)
    return _save_new_character(data['name'], png_bytes, card)


# -- Import (must be registered before /<int:char_id> routes) ----------------
def _card_from_upload(file):
    """Parse an uploaded .png/.json card. Returns (png_bytes, card, error).

    *png_bytes* is None for a JSON upload, which carries no image of its own —
    callers decide whether that means a blank PNG or keeping an existing one.
    *error* is a ready-to-return Flask response tuple, or None on success.
    """
    fname = (file.filename or '').lower()
    raw_bytes = file.read()

    if fname.endswith('.png'):
        card_data = extract_png_chara(raw_bytes)
        if not card_data:
            return None, None, (jsonify({'error': 'No character data found in this PNG'}), 400)
        return raw_bytes, card_data, None

    if fname.endswith('.json'):
        try:
            card_data = parse_card(raw_bytes.decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None, None, (jsonify({'error': 'Invalid JSON file'}), 400)

        # A V2 card keeps its fields under "data"; a V1 card is the fields
        # themselves, and has a name if it has nothing else.
        is_card = isinstance(card_data, dict) and (
            isinstance(card_data['data'], dict) if 'data' in card_data
            else 'name' in card_data or card_data.get('spec') == 'chara_card_v2'
        )
        if not is_card:
            return None, None, (jsonify({'error': 'File does not appear to be a valid Character Card (V1 or V2)'}), 400)
        return None, normalize_to_v2(card_data), None

    return None, None, (jsonify({'error': 'Unsupported file – use .json or .png'}), 400)


@characters_bp.route('/api/characters/import', methods=['POST'])
def import_character():
    if 'file' not in request.files:
        return jsonify({'error': 'No file provided'}), 400

    png_bytes, card_data, error = _card_from_upload(request.files['file'])
    if error:
        return error
    if png_bytes is None:
        png_bytes = write_png_chara(make_minimal_png(), card_data)

    name = card_data_fields(card_data)['name']
    log.info('Imported the character %s', name)
    return _save_new_character(name, png_bytes, card_data)


@characters_bp.route('/api/characters/<int:char_id>/import', methods=['POST'])
def import_over_character(char_id):
    """Replace an existing character's card with an uploaded one, in place.

    This is how a card gets updated to a newer version. The row keeps its id,
    so chats and pin state survive; the card data is replaced wholesale rather
    than merged, so a field the new version drops is actually gone. A JSON
    upload has no image, so the current one is kept and only the embedded card
    data is rewritten. The filename is left alone even when the name changes —
    nothing user-facing shows it.
    """
    if 'file' not in request.files:
        return jsonify({'error': 'No file provided'}), 400

    with get_db() as conn:
        row = conn.execute('SELECT * FROM characters WHERE id=?', (char_id,)).fetchone()
        if not row or row['missing']:
            return not_found('Character')

        png_bytes, card_data, error = _card_from_upload(request.files['file'])
        if error:
            return error

        filepath = os.path.join(shared.CHARACTERS_DIR, row['filename'])
        if png_bytes is None:
            with open(filepath, 'rb') as f:
                png_bytes = write_png_chara(f.read(), card_data)

        log.info('Imported a new card over the character %s', card_data_fields(card_data)['name'])
        return _replace_character_file(conn, row, png_bytes, card_data)


# -- Single character CRUD ---------------------------------------------------
@characters_bp.route('/api/characters/<int:char_id>', methods=['GET'])
def get_character(char_id):
    with get_db() as conn:
        row = conn.execute('SELECT * FROM characters WHERE id=?', (char_id,)).fetchone()
        if not row:
            return not_found('Character')
        return _char_json(row)


# Both take the state wanted rather than flip the one there, which another
# device may have changed since the page asking was loaded.
@characters_bp.route('/api/characters/<int:char_id>/pin', methods=['POST'])
def pin_character(char_id):
    pinned = json_body().get('pinned')
    if not isinstance(pinned, bool):
        return jsonify({'error': 'pinned must be true or false'}), 400
    with get_db() as conn:
        conn.execute(
            'UPDATE characters SET pinned_at=CASE WHEN ? THEN COALESCE(pinned_at, CURRENT_TIMESTAMP) END WHERE id=?',
            (pinned, char_id)
        )
        row = conn.execute('SELECT * FROM characters WHERE id=?', (char_id,)).fetchone()
        return _char_json(row) if row else not_found('Character')


@characters_bp.route('/api/characters/<int:char_id>/archive', methods=['POST'])
def archive_character(char_id):
    archived = json_body().get('archived')
    if not isinstance(archived, bool):
        return jsonify({'error': 'archived must be true or false'}), 400
    with get_db() as conn:
        # Archiving takes a character out of the pinned group for good;
        # unarchiving does not bring the pin back.
        conn.execute(
            'UPDATE characters SET archived=?, pinned_at=CASE WHEN ? THEN NULL ELSE pinned_at END WHERE id=?',
            (archived, archived, char_id)
        )
        row = conn.execute('SELECT * FROM characters WHERE id=?', (char_id,)).fetchone()
        return _char_json(row) if row else not_found('Character')


@characters_bp.route('/api/characters/<int:char_id>/export', methods=['GET'])
def export_character(char_id):
    """
    Export a character card.
    ?fmt=png  -> serve the PNG file directly (it already has card data embedded)
    ?fmt=json -> extract card JSON from the PNG and return it
    """
    with get_db() as conn:
        row, card_data = get_character_card(conn, char_id)
        if not row:
            return not_found('Character')

        filepath = os.path.join(shared.CHARACTERS_DIR, row['filename'])
        data = card_data.get('data', card_data) if card_data else {}
        safe = shared.safe_download_name(data.get('name'), 'character')

    fmt = request.args.get('fmt', 'json').lower()

    if fmt == 'png':
        with open(filepath, 'rb') as f:
            return Response(
                f.read(),
                mimetype='image/png',
                headers={'Content-Disposition': shared.attachment(f'{safe}.png')}
            )

    # Default: JSON
    if not card_data:
        card_data = normalize_to_v2({'name': safe})
    return json_download(card_data, f'{safe}.json')


@characters_bp.route('/api/characters/<int:char_id>', methods=['PUT'])
def update_character(char_id):
    data = json_body()
    with get_db() as conn:
        row = conn.execute('SELECT * FROM characters WHERE id=?', (char_id,)).fetchone()
        if not row or row['missing']:
            return not_found('Character')

        filepath = os.path.join(shared.CHARACTERS_DIR, row['filename'])
        existing_card = read_character_card(filepath) or {'data': {}}
        existing_data = existing_card.get('data', existing_card)

        for key in data:
            if key in ALLOWED_UPDATE_KEYS:
                existing_data[key] = (
                    normalize_character_book(data[key])
                    if key == 'character_book'
                    else data[key]
                )

        card = {
            'spec': 'chara_card_v2',
            'spec_version': '2.0',
            'data': existing_data,
        }

        crc = write_character_card(filepath, card)
        conn.execute('UPDATE characters SET crc=? WHERE id=?', (crc, char_id))
        row = conn.execute('SELECT * FROM characters WHERE id=?', (char_id,)).fetchone()
        return jsonify(_char_to_dict(row, card))


@characters_bp.route('/api/characters/<int:char_id>', methods=['DELETE'])
def delete_character(char_id):
    with get_db() as conn:
        row = conn.execute('SELECT * FROM characters WHERE id=?', (char_id,)).fetchone()
        if not row:
            return not_found('Character')

        filepath = os.path.join(shared.CHARACTERS_DIR, row['filename'])
        try:
            os.remove(filepath)
        except FileNotFoundError:
            pass

        conn.execute('DELETE FROM characters WHERE id=?', (char_id,))
        return jsonify({'success': True})


# -- Avatar upload -----------------------------------------------------------
@characters_bp.route('/api/characters/<int:char_id>/avatar', methods=['POST'])
def upload_avatar(char_id):
    with get_db() as conn:
        row = conn.execute('SELECT * FROM characters WHERE id=?', (char_id,)).fetchone()
        if not row or row['missing']:
            return not_found('Character')

        file, _ext, error = avatar_upload()
        if error:
            return error

        # Read card data from current file
        filepath = os.path.join(shared.CHARACTERS_DIR, row['filename'])
        card_data = read_character_card(filepath)
        if not card_data:
            card_data = normalize_to_v2({'name': row['filename'].rsplit('.', 1)[0]})

        # Convert new image to PNG and embed card data
        try:
            png_bytes = ensure_png(file.read())
        except ValueError:
            return jsonify({'error': UNREADABLE_IMAGE}), 400
        png_bytes = write_png_chara(png_bytes, card_data)
        return _replace_character_file(conn, row, png_bytes, card_data)
