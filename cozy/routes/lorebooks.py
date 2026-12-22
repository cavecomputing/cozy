"""Standalone lorebook CRUD, import and export.

Standalone lorebooks store the same V2 ``character_book`` JSON object that
embedded lorebooks use, so the frontend resolver works on both without
modification. ``move_lorebook()`` takes a book from one place to the other,
and the chats using it along.
"""

import json
import logging

from flask import Blueprint, request, jsonify

from cozy.card_store import (
    get_character_card, get_character_card_data, normalize_character_book, safe_int, update_character_card,
)
from cozy.shared import get_db, json_body, json_download, not_found, safe_download_name, text_field

log = logging.getLogger('cozy')

lorebooks_bp = Blueprint('lorebooks', __name__)


def _parse_book(raw):
    try:
        b = json.loads(raw or '{}')
        return normalize_character_book(b) or normalize_character_book({})
    except (TypeError, ValueError):
        return normalize_character_book({})


def _full_dict(row):
    return {
        'id': row['id'],
        'name': row['name'],
        'book': _parse_book(row['book']),
        'created_at': row['created_at'],
        'updated_at': row['updated_at'],
    }


def _summarise(row):
    """Dict for list view. Includes the full book — the request builder reads
    entries straight off `state.lorebooks` to inject into prompts, and a
    single-user app's lorebook collection is small enough to ship in full."""
    d = _full_dict(row)
    d['entry_count'] = len(d['book']['entries'])
    return d


def _normalize_imported_book(raw):
    """Normalize an imported lorebook JSON into V2 ``character_book`` shape.

    Accepts:
      - A bare V2 character_book object: ``{name, entries: [...], ...}``
      - A wrapped one: ``{character_book: {...}}``
      - A full character card: ``{spec, data: {character_book: {...}}}``
      - SillyTavern world-info JSON: object-keyed entries with key/keysecondary
        aliases, ``order`` instead of ``insertion_order``, ``disable`` (inverted
        ``enabled``), and similar variations.

    Always emits the V2 shape with ``extensions`` defaulted to ``{}`` on the
    book and on every entry — those fields are required by the spec.
    """
    if not isinstance(raw, dict):
        raise ValueError('Lorebook must be a JSON object')

    # Unwrap common containers
    if isinstance(raw.get('character_book'), dict):
        raw = raw['character_book']
    elif isinstance(raw.get('data'), dict) and isinstance(raw['data'].get('character_book'), dict):
        raw = raw['data']['character_book']

    if 'entries' not in raw:
        raise ValueError('Lorebook is missing required "entries" field')
    if not isinstance(raw['entries'], (list, dict)):
        raise ValueError('Lorebook "entries" must be an array or object')

    # normalize_character_book() settles the SillyTavern spellings: entries
    # keyed by index, key/keysecondary, order, disable, and book defaults.
    # What is left here is keeping only the fields the V2 spec names.
    norm = normalize_character_book(raw)
    book = {
        'name': str(norm.get('name', '')).strip(),
        'description': str(norm.get('description', '') or ''),
        'scan_depth': norm['scan_depth'],
        'recursive_scanning': norm['recursive_scanning'],
        'extensions': norm['extensions'],
        'entries': [],
        'max_entries': norm['max_entries'],
    }
    if 'token_budget' in raw:
        book['token_budget'] = safe_int(raw.get('token_budget'), 0)

    for raw_entry in norm['entries']:
        entry = {
            'keys': raw_entry['keys'],
            'secondary_keys': raw_entry['secondary_keys'],
            'content': str(raw_entry.get('content', '') or ''),
            'comment': str(raw_entry.get('comment', '') or ''),
            'enabled': raw_entry['enabled'],
            'constant': bool(raw_entry.get('constant', False)),
            'selective': bool(raw_entry.get('selective', False)),
            'case_sensitive': bool(raw_entry.get('case_sensitive', False)),
            'insertion_order': raw_entry['insertion_order'],
            'extensions': raw_entry['extensions'],
        }
        # Preserve optional V2 spec fields when present
        for opt in ('name', 'priority', 'id', 'position'):
            if raw_entry.get(opt) is not None:
                entry[opt] = raw_entry[opt]
        book['entries'].append(entry)

    return book


@lorebooks_bp.route('/api/lorebooks', methods=['GET'])
def list_lorebooks():
    with get_db() as conn:
        rows = conn.execute(
            'SELECT * FROM lorebooks ORDER BY name COLLATE NOCASE ASC'
        ).fetchall()
        return jsonify([_summarise(r) for r in rows])


@lorebooks_bp.route('/api/lorebooks', methods=['POST'])
def create_lorebook():
    data = json_body()
    name = text_field(data, 'name')
    if not name:
        return jsonify({'error': 'name is required'}), 400
    book = data.get('book') if isinstance(data.get('book'), dict) else normalize_character_book({'name': name})
    book['name'] = name
    with get_db() as conn:
        cur = conn.execute(
            'INSERT INTO lorebooks (name, book) VALUES (?, ?)',
            (name, json.dumps(book))
        )
        row = conn.execute('SELECT * FROM lorebooks WHERE id=?', (cur.lastrowid,)).fetchone()
        return jsonify(_full_dict(row)), 201


@lorebooks_bp.route('/api/lorebooks/<int:book_id>', methods=['GET'])
def get_lorebook(book_id):
    with get_db() as conn:
        row = conn.execute('SELECT * FROM lorebooks WHERE id=?', (book_id,)).fetchone()
        if not row:
            return not_found('Lorebook')
        return jsonify(_full_dict(row))


@lorebooks_bp.route('/api/lorebooks/<int:book_id>', methods=['PUT'])
def update_lorebook(book_id):
    data = json_body()
    with get_db() as conn:
        row = conn.execute('SELECT * FROM lorebooks WHERE id=?', (book_id,)).fetchone()
        if not row:
            return not_found('Lorebook')

        existing = data['book'] if isinstance(data.get('book'), dict) else _parse_book(row['book'])

        # Determine the canonical name. Explicit `name` field wins; otherwise
        # fall back to whatever is on the (possibly new) book; otherwise keep
        # the existing column value.
        name = (text_field(data, 'name') or text_field(existing, 'name')
                or (row['name'] or '').strip() or 'Untitled')
        existing['name'] = name

        conn.execute(
            'UPDATE lorebooks SET name=?, book=?, updated_at=CURRENT_TIMESTAMP WHERE id=?',
            (name, json.dumps(existing), book_id)
        )
        row = conn.execute('SELECT * FROM lorebooks WHERE id=?', (book_id,)).fetchone()
        return jsonify(_full_dict(row))


@lorebooks_bp.route('/api/lorebooks/<int:book_id>', methods=['DELETE'])
def delete_lorebook(book_id):
    with get_db() as conn:
        if not conn.execute('SELECT 1 FROM lorebooks WHERE id=?', (book_id,)).fetchone():
            return not_found('Lorebook')
        conn.execute('DELETE FROM lorebooks WHERE id=?', (book_id,))
        return jsonify({'success': True})


@lorebooks_bp.route('/api/lorebooks/<int:book_id>/move', methods=['POST'])
@lorebooks_bp.route('/api/characters/<int:char_id>/lorebook/move', methods=['POST'])
def move_lorebook(book_id=None, char_id=None):
    """Save ``book`` in the card of ``to_character_id``, or as a standalone
    lorebook when that is null, and remove it from where it was.

    Every chat using the book keeps it if it can. One with another character
    can't use a book inside a card, so it is left with none. When there are such
    chats, or the card already holds a book, nothing is moved until the request
    comes back with ``confirmed``: the answer counts both instead.
    """
    data = json_body()
    to_char = data.get('to_character_id')
    book = normalize_character_book(data.get('book'))
    name = text_field(book or {}, 'name')
    if not name:
        return jsonify({'error': 'name is required'}), 400
    if to_char is not None and type(to_char) is not int:
        return jsonify({'error': 'to_character_id must be an integer or null'}), 400
    if to_char == char_id:
        return jsonify({'error': 'The lorebook is already there'}), 400

    with get_db() as conn:
        conn.execute('BEGIN IMMEDIATE')
        if book_id is not None:
            found = conn.execute('SELECT 1 FROM lorebooks WHERE id=?', (book_id,)).fetchone()
            using, source = 'active_lorebook_id=?', book_id
        else:
            from_row, _ = get_character_card(conn, char_id)
            found = get_character_card_data(conn, char_id).get('character_book')
            using, source = 'active_lorebook_embedded=1 AND character_id=?', char_id
        if not found:
            return not_found('Lorebook')

        chats = conn.execute(f'SELECT id, character_id, updated_at FROM chats WHERE {using}', (source,)).fetchall()
        if to_char is not None:
            to_row, _ = get_character_card(conn, to_char)
            if not to_row:
                return not_found('Character')
            replaced = normalize_character_book(get_character_card_data(conn, to_char).get('character_book'))
            entries = len(replaced['entries']) if replaced else 0
            losing = sum(chat['character_id'] != to_char for chat in chats)
            if (entries or losing) and data.get('confirmed') is not True:
                return jsonify({'moved': False, 'replaced_entries': entries, 'losing_chats': losing})

        new_id = None
        if to_char is None:
            new_id = conn.execute('INSERT INTO lorebooks (name, book) VALUES (?, ?)',
                                  (name, json.dumps(book))).lastrowid
        conn.execute(f'UPDATE chats SET active_lorebook_id=?, active_lorebook_embedded=(character_id IS ?) WHERE {using}',
                     (new_id, to_char, source))
        if book_id is not None:
            conn.execute('DELETE FROM lorebooks WHERE id=?', (book_id,))
        # The cards last, as a file can't be rolled back, and the copy before
        # the removal: a failure can leave the book in both, never in neither.
        if to_char is not None:
            update_character_card(conn, to_row, {'character_book': book})
        if char_id is not None:
            update_character_card(conn, from_row, {'character_book': None})
        return jsonify({
            'moved': True,
            'lorebook_id': new_id,
            'chats': [
                {'id': chat['id'], 'updated_at': chat['updated_at'], 'active_lorebook_id': new_id,
                 'active_lorebook_embedded': chat['character_id'] == to_char}
                for chat in chats
            ],
        })


# ── Import / export ────────────────────────────────────────────────────────

@lorebooks_bp.route('/api/lorebooks/import', methods=['POST'])
def import_lorebook():
    """Create a new standalone lorebook from a JSON payload.

    Accepts either a multipart upload with a ``file`` field, or a raw JSON
    body. The payload may be a bare V2 ``character_book`` object, a wrapped
    one, a full character card with embedded book, or SillyTavern world-info
    JSON — see :func:`_normalize_imported_book`.
    """
    payload = None
    if request.files and 'file' in request.files:
        try:
            payload = json.loads(request.files['file'].read().decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            return jsonify({'error': f'Invalid JSON in upload: {e}'}), 400
    else:
        payload = request.get_json(silent=True)
        if payload is None:
            return jsonify({'error': 'No JSON payload provided'}), 400

    try:
        book = _normalize_imported_book(payload)
    except ValueError as e:
        return jsonify({'error': str(e)}), 400

    name_override = (request.form.get('name') or request.args.get('name') or '').strip()
    name = (name_override or book.get('name') or 'Imported Lorebook').strip() or 'Imported Lorebook'
    book['name'] = name

    with get_db() as conn:
        cur = conn.execute(
            'INSERT INTO lorebooks (name, book) VALUES (?, ?)',
            (name, json.dumps(book))
        )
        log.info('Imported the lorebook %s', name)
        row = conn.execute('SELECT * FROM lorebooks WHERE id=?', (cur.lastrowid,)).fetchone()
        return jsonify(_full_dict(row)), 201


@lorebooks_bp.route('/api/lorebooks/<int:book_id>/export', methods=['GET'])
def export_lorebook(book_id):
    """Download a standalone lorebook as a V2 ``character_book`` JSON file."""
    with get_db() as conn:
        row = conn.execute('SELECT * FROM lorebooks WHERE id=?', (book_id,)).fetchone()
        if not row:
            return not_found('Lorebook')
        book = _parse_book(row['book'])

    return json_download(book, f"{safe_download_name(row['name'], 'lorebook')}.json")


@lorebooks_bp.route('/api/characters/<int:char_id>/export-lorebook', methods=['GET'])
def export_character_lorebook(char_id):
    """Download a character's embedded lorebook as JSON."""
    with get_db() as conn:
        row, card = get_character_card(conn, char_id)
        if not row:
            return not_found('Character')
        char_data = (card or {}).get('data', card or {})
    book = normalize_character_book(char_data.get('character_book'))
    if not isinstance(book, dict) or not book.get('entries'):
        return jsonify({'error': 'This character has no embedded lorebook'}), 400

    name = book.get('name') or char_data.get('name') or 'lorebook'
    return json_download(book, f"{safe_download_name(name, 'lorebook')}.json")
