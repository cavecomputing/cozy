"""Chat CRUD routes."""

import json
import logging
import os
from datetime import datetime, timezone

from flask import Blueprint, request, jsonify, Response

from nanook.card_store import character_name, get_character_card_data, normalize_character_book
from nanook.shared import attachment, get_db, json_body, not_found, safe_download_name, text_field
from nanook.summarizer import parse_summary_json

log = logging.getLogger('nanook')

chats_bp = Blueprint('chats', __name__)


def chat_to_dict(row, scene=()):
    """Coerce the SQLite Row into a plain dict with normalised lorebook flags."""
    d = dict(row)
    d['active_lorebook_embedded'] = bool(d.get('active_lorebook_embedded') or 0)
    d['summary_enabled'] = bool(d.get('summary_enabled') or 0)
    # Expose a structured companion to the stored JSON. The summary is written by
    # the background worker alone; generic chat updates never accept this field.
    d['summary'] = parse_summary_json(d.get('summary_json'))
    d['scene_persona_ids'] = list(scene)
    return d


def chat_with_scene(conn, chat_id):
    row = conn.execute('SELECT * FROM chats WHERE id=?', (chat_id,)).fetchone()
    scene = conn.execute('SELECT version_id FROM chat_scene_versions WHERE chat_id=? ORDER BY position',
                         (chat_id,))
    return chat_to_dict(row, (v['version_id'] for v in scene))


def remove_speaker_from_scene(conn, chat_id, version_id):
    """A speaker cannot also appear as a second version of themselves."""
    conn.execute(
        'DELETE FROM chat_scene_versions WHERE chat_id=? AND version_id IN '
        '(SELECT id FROM persona_versions WHERE persona_id=(SELECT persona_id FROM persona_versions WHERE id=?))',
        (chat_id, version_id)
    )


def _character_has_lorebook(conn, char_id):
    """True if the character's PNG card embeds a non-empty character_book."""
    book = normalize_character_book(get_character_card_data(conn, char_id).get('character_book'))
    return bool(book and book.get('entries'))


def _ensure_utc_iso(value):
    """Return a UTC-aware ISO-8601 string.

    If *value* is falsy (NULL / empty) the current UTC time is used.
    Otherwise the value is parsed, forced to UTC, and re-serialised so
    callers always get a consistent ``+00:00``-suffixed string.
    """
    if not value:
        return datetime.now(timezone.utc).isoformat()
    try:
        return datetime.fromisoformat(str(value).replace('Z', '+00:00')).replace(tzinfo=timezone.utc).isoformat()
    except ValueError:
        return datetime.now(timezone.utc).isoformat()


def default_chat_name():
    """The local-time stamp a chat is named with when nobody names it.

    Mirrors chatStamp() in static/js/utils.js, so a chat created through the
    API or by a fork gets the same name the UI hands out.
    """
    return datetime.now().strftime('%Y-%m-%d:%H-%M-%S')


def _parse_optional_fk(conn, raw, field, table, label):
    """Parse an optional foreign-key id (`None`/`''`/`0` clears). Returns (id, error)."""
    if raw is None or raw == '' or (raw == 0 and not isinstance(raw, bool)):
        return None, None
    if isinstance(raw, bool):
        return None, (jsonify({'error': f'{field} must be an integer or null'}), 400)
    try:
        row_id = int(raw)
    except (TypeError, ValueError, OverflowError):
        return None, (jsonify({'error': f'{field} must be an integer or null'}), 400)
    if not conn.execute(f'SELECT 1 FROM {table} WHERE id=?', (row_id,)).fetchone():
        return None, not_found(label)
    return row_id, None


def _default_user_name(conn, chat_id):
    row = conn.execute('''
        SELECT COALESCE(p.name, m.persona_name) AS name
        FROM messages m
        LEFT JOIN persona_profiles p ON m.persona_id = p.id
        WHERE m.chat_id=? AND m.role='user' AND COALESCE(p.name, m.persona_name) IS NOT NULL
        ORDER BY m.id ASC
        LIMIT 1
    ''', (chat_id,)).fetchone()
    if row and row['name']:
        return row['name']
    row = conn.execute(
        'SELECT name FROM persona_profiles WHERE is_default=1 ORDER BY id ASC LIMIT 1'
    ).fetchone()
    return row['name'] if row and row['name'] else 'User'


# The name is the persona's while it exists, and after that the copy
# delete_persona() left on the message.
MESSAGE_WITH_PERSONA_SQL = '''
    SELECT m.id, m.chat_id, m.role, m.content, m.persona_id, m.created_at,
           COALESCE(p.name, m.persona_name) AS persona_name
    FROM message_texts m
    LEFT JOIN persona_profiles p ON m.persona_id = p.id
'''


def messages_with_swipes(conn, chat_id):
    """Read a chat in order, keeping swipes with the message they belong to."""
    rows = conn.execute(MESSAGE_WITH_PERSONA_SQL + '''
        WHERE m.chat_id=?
        ORDER BY m.id ASC
    ''', (chat_id,)).fetchall()
    if not rows:
        return
    swipes_by_message = {}
    for swipe in conn.execute('''
        SELECT s.id, s.message_id, s.content, s.selected, s.created_at, s.edited_at, s.output_tokens
        FROM message_swipes s
        JOIN messages m ON m.id = s.message_id
        WHERE m.chat_id=?
        ORDER BY s.message_id ASC, s.id ASC
    ''', (chat_id,)):
        swipes_by_message.setdefault(swipe['message_id'], []).append(swipe)

    for row in rows:
        swipes = swipes_by_message.pop(row['id'])
        yield row, swipes, next(i for i, swipe in enumerate(swipes) if swipe['selected'])


def _chat_jsonl(conn, chat, char_name):
    chat_id = chat['id']
    user_name = _default_user_name(conn, chat_id)
    lines = [{
        'user_name': user_name,
        'character_name': char_name,
        'create_date': _ensure_utc_iso(chat['created_at']),
        'chat_metadata': {},
    }]

    for row, swipes, swipe_id in messages_with_swipes(conn, chat_id):
        is_user = row['role'] == 'user'
        item = {
            'name': (row['persona_name'] if is_user else char_name) or user_name,
            'is_user': is_user,
            'send_date': _ensure_utc_iso(row['created_at']),
            'mes': row['content'],
        }
        if len(swipes) > 1:
            item['swipe_id'] = swipe_id
            item['swipes'] = [swipe['content'] for swipe in swipes]
        lines.append(item)

    return '\n'.join(json.dumps(line, ensure_ascii=False) for line in lines) + '\n'


def _parse_jsonl(raw):
    rows = []
    for idx, line in enumerate(raw.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError as e:
            raise ValueError(f'Line {idx}: invalid JSON ({e.msg})') from e
        if not isinstance(parsed, dict):
            raise ValueError(f'Line {idx}: expected a JSON object')
        rows.append(parsed)
    if not rows:
        raise ValueError('Chat file is empty')
    return rows


def _normalise_swipes(message, warnings, line_no):
    content = str(message.get('mes') or '')
    raw_swipes = message.get('swipes')
    if raw_swipes is None:
        return [content], 0
    if not isinstance(raw_swipes, list):
        warnings.append(f'Line {line_no}: ignored non-array swipes field')
        return [content], 0
    swipes = [s for s in raw_swipes if isinstance(s, str)]
    if len(swipes) != len(raw_swipes):
        warnings.append(f'Line {line_no}: ignored non-text swipe entries')
    if not swipes:
        return [content], 0
    try:
        swipe_id = int(message.get('swipe_id', 0))
    except (TypeError, ValueError, OverflowError):   # OverflowError: Infinity
        swipe_id = 0
        warnings.append(f'Line {line_no}: invalid swipe_id; selected the first swipe')
    if content not in swipes:
        insert_at = min(max(swipe_id, 0), len(swipes))
        swipes.insert(insert_at, content)
        warnings.append(f'Line {line_no}: mes was not present in swipes; added it for round-trip safety')
    swipe_id = min(max(swipe_id, 0), len(swipes) - 1)
    return swipes, swipe_id


@chats_bp.route('/api/characters/<int:char_id>/chats', methods=['GET'])
def list_chats(char_id):
    with get_db() as conn:
        if not conn.execute('SELECT id FROM characters WHERE id=?', (char_id,)).fetchone():
            return not_found('Character')
        rows = conn.execute(
            'SELECT * FROM chats WHERE character_id=? ORDER BY created_at ASC, id ASC', (char_id,)
        ).fetchall()
        scenes = {}
        for member in conn.execute(
            'SELECT s.chat_id, s.version_id FROM chat_scene_versions s JOIN chats c ON c.id=s.chat_id '
            'WHERE c.character_id=? ORDER BY s.position', (char_id,)
        ):
            scenes.setdefault(member['chat_id'], []).append(member['version_id'])
        return jsonify([chat_to_dict(r, scenes.get(r['id'], ())) for r in rows])


@chats_bp.route('/api/characters/<int:char_id>/chats', methods=['POST'])
def create_chat(char_id):
    with get_db() as conn:
        if not conn.execute('SELECT id FROM characters WHERE id=?', (char_id,)).fetchone():
            return not_found('Character')
        name = text_field(json_body(), 'name') or default_chat_name()
        embedded_default = 1 if _character_has_lorebook(conn, char_id) else 0
        cur = conn.execute(
            'INSERT INTO chats (character_id, name, active_lorebook_embedded) '
            'VALUES (?, ?, ?)',
            (char_id, name, embedded_default)
        )
        chat_id = cur.lastrowid
        # The card's greeting opens the chat, its alternates as swipes behind
        # it, saved with the chat. The page used to add them in a request each,
        # and a phone locked partway kept only some.
        card = get_character_card_data(conn, char_id)
        greeting, alternates = card.get('first_mes'), card.get('alternate_greetings')
        if isinstance(greeting, str) and greeting.strip():
            alternates = [a for a in alternates if isinstance(a, str) and a.strip()] if isinstance(alternates, list) else []
            msg_id = conn.execute(
                "INSERT INTO messages (chat_id, role) VALUES (?, 'character')", (chat_id,)
            ).lastrowid
            conn.executemany(
                'INSERT INTO message_swipes (message_id, content, selected) VALUES (?, ?, ?)',
                [(msg_id, text, index == 0) for index, text in enumerate([greeting, *alternates])],
            )
        row = conn.execute('SELECT * FROM chats WHERE id=?', (chat_id,)).fetchone()
        return jsonify(chat_to_dict(row)), 201


@chats_bp.route('/api/chats/<int:chat_id>/export', methods=['GET'])
def export_chat(chat_id):
    with get_db() as conn:
        # Keep the chat, message text and swipes on the same read snapshot.
        conn.execute('BEGIN')
        chat = conn.execute('SELECT * FROM chats WHERE id=?', (chat_id,)).fetchone()
        if chat is None:
            return not_found('Chat')
        char_name = character_name(conn, chat['character_id'])
        body = _chat_jsonl(conn, chat, char_name)
        # The character first: an unrenamed chat is named for a moment, which
        # says nothing among other characters' exports. That name's colon
        # becomes a space, since a safe name has none and would run the date
        # into the time.
        parts = (char_name, chat['name'].replace(':', ' '))
        stem = ' - '.join(filter(None, (safe_download_name(part, '') for part in parts)))
        filename = f"{stem or 'chat'}.jsonl"
        return Response(
            body,
            mimetype='application/jsonl; charset=utf-8',
            headers={'Content-Disposition': attachment(filename)},
        )


@chats_bp.route('/api/chats/import', methods=['POST'])
def import_chat():
    try:
        char_id = int(request.args.get('character_id', ''))
    except (TypeError, ValueError):
        return jsonify({'error': 'character_id is required'}), 400
    if not request.files or 'file' not in request.files:
        return jsonify({'error': 'No file uploaded'}), 400

    upload = request.files['file']
    try:
        rows = _parse_jsonl(upload.read().decode('utf-8'))
    except UnicodeDecodeError:
        return jsonify({'error': 'File must be UTF-8 text'}), 400
    except ValueError as e:
        return jsonify({'error': str(e)}), 400

    # SillyTavern opens a chat file with a line about the chat, not a message.
    # A file from elsewhere can start straight in, and its first line is kept.
    has_header = 'mes' not in rows[0]
    header = rows[0] if has_header else {}
    messages = rows[1:] if has_header else rows
    warnings = []
    with get_db() as conn:
        if not conn.execute('SELECT id FROM characters WHERE id=?', (char_id,)).fetchone():
            return not_found('Character')

        name = os.path.splitext(upload.filename or '')[0] or 'Imported Chat'
        if header.get('create_date'):
            name = f'Imported {header["create_date"]}'
        cur = conn.execute(
            'INSERT INTO chats (character_id, name, active_lorebook_embedded) VALUES (?, ?, ?)',
            (char_id, name[:120], 1 if _character_has_lorebook(conn, char_id) else 0)
        )
        chat_id = cur.lastrowid

        for line_no, message in enumerate(messages, start=2 if has_header else 1):
            if message.get('is_system'):
                warnings.append(f'Line {line_no}: skipped system message; Nanook does not store hidden/system chat rows')
                continue
            if 'extra' in message:
                warnings.append(f'Line {line_no}: ignored extra metadata')
            if 'swipe_info' in message:
                warnings.append(f'Line {line_no}: ignored swipe_info metadata')

            if not str(message.get('mes') or '').strip():
                warnings.append(f'Line {line_no}: skipped empty message')
                continue
            role = 'user' if message.get('is_user') else 'character'
            swipes, swipe_id = _normalise_swipes(message, warnings, line_no)
            # Blank swipes are skipped, and mes is one of the swipes, so one is kept.
            if not swipes[swipe_id].strip():
                swipe_id = next(i for i, swipe in enumerate(swipes) if swipe.strip())
                warnings.append(f'Line {line_no}: the selected swipe was blank; selected the first that is not')

            msg_id = conn.execute(
                'INSERT INTO messages (chat_id, role) VALUES (?, ?)', (chat_id, role)
            ).lastrowid
            conn.executemany(
                'INSERT INTO message_swipes (message_id, content, selected) VALUES (?, ?, ?)',
                [(msg_id, swipe, index == swipe_id) for index, swipe in enumerate(swipes) if swipe.strip()],
            )

        conn.execute('UPDATE chats SET updated_at=CURRENT_TIMESTAMP WHERE id=?', (chat_id,))
        log.info('Imported a chat of %d lines for character %d, with %d warnings',
                 len(messages), char_id, len(warnings))
        row = conn.execute('SELECT * FROM chats WHERE id=?', (chat_id,)).fetchone()
        result = chat_to_dict(row)
        result['warnings'] = warnings
        return jsonify(result), 201


@chats_bp.route('/api/chats/<int:chat_id>', methods=['PUT'])
def update_chat(chat_id):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'A JSON object body is required'}), 400

    with get_db() as conn:
        # Keep the version lookup and chat write together. Other patches can
        # still run alongside the summary worker until the actual write.
        if 'persona_id' in data or 'scene_persona_ids' in data:
            conn.execute('BEGIN IMMEDIATE')
        # Do not load the generated summary into this read/modify/write path. Summary
        # content is worker-owned and has its own endpoints under /summary.
        row = conn.execute(
            'SELECT active_lorebook_id, active_lorebook_embedded, persona_id FROM chats WHERE id=?',
            (chat_id,),
        ).fetchone()
        if not row:
            return not_found('Chat')
        if 'summary_json' in data:
            return jsonify({
                'error': 'summary_json is server-managed; use the summary run and '
                         'reset endpoints',
            }), 400

        updates = []
        params = []

        if 'name' in data:
            name = text_field(data, 'name')
            if name:
                updates.append('name=?')
                params.append(name)

        cur_lb_id = row['active_lorebook_id']
        cur_lb_embedded = row['active_lorebook_embedded'] or 0

        # `active_lorebook_id`: explicit None clears, integer sets, omitted leaves alone.
        if 'active_lorebook_id' in data:
            cur_lb_id, err = _parse_optional_fk(
                conn, data['active_lorebook_id'], 'active_lorebook_id', 'lorebooks', 'Lorebook'
            )
            if err:
                return err

        if 'active_lorebook_embedded' in data:
            cur_lb_embedded = 1 if data['active_lorebook_embedded'] else 0

        # When embedded is selected, clear any standalone id (mutually exclusive).
        if cur_lb_embedded:
            cur_lb_id = None

        if 'active_lorebook_id' in data or 'active_lorebook_embedded' in data:
            updates.extend(('active_lorebook_id=?', 'active_lorebook_embedded=?'))
            params.extend((cur_lb_id, cur_lb_embedded))

        if 'author_note' in data:
            updates.append('author_note=?')
            params.append(str(data['author_note'] or ''))

        # The selected speaker belongs to the chat, even before the next send.
        if 'persona_id' in data:
            new_persona, err = _parse_optional_fk(
                conn, data['persona_id'], 'persona_id', 'persona_versions', 'Persona'
            )
            if err:
                return err
            updates.append('persona_id=?')
            params.append(new_persona)

        # `scene_persona_ids`: the personas in the scene beside the one
        # speaking, which the page sends to the model with it.
        if 'scene_persona_ids' in data:
            scene = data['scene_persona_ids']
            if not isinstance(scene, list) or not all(type(i) is int for i in scene):
                return jsonify({'error': 'scene_persona_ids must be a list of persona ids'}), 400
            # Only one version of each persona belongs in a chat.
            families = dict(conn.execute('SELECT id, persona_id FROM persona_versions'))
            speaker = new_persona if 'persona_id' in data else row['persona_id']
            seen = {families.get(speaker)}
            conn.execute('DELETE FROM chat_scene_versions WHERE chat_id=?', (chat_id,))
            for position, version_id in enumerate(scene):
                family = families.get(version_id)
                if family is not None and family not in seen:
                    conn.execute('INSERT INTO chat_scene_versions (chat_id, version_id, position) VALUES (?,?,?)',
                                 (chat_id, version_id, position))
                    seen.add(family)
        elif 'persona_id' in data and new_persona is not None:
            remove_speaker_from_scene(conn, chat_id, new_persona)

        # The generic chat patch may toggle enablement, but generated content,
        # watermark, and job status remain server-managed.
        if 'summary_enabled' in data:
            updates.append('summary_enabled=?')
            enabled = 1 if data['summary_enabled'] else 0
            params.append(enabled)
            if not enabled:
                # Commit disablement and cancellation in one row update. In-flight
                # workers must discard their result rather than revive paused memory.
                updates.extend(("summary_status='idle'", "summary_status_detail=''"))

        updates.append('updated_at=CURRENT_TIMESTAMP')
        params.append(chat_id)
        conn.execute(f"UPDATE chats SET {', '.join(updates)} WHERE id=?", params)
        return jsonify(chat_with_scene(conn, chat_id))


@chats_bp.route('/api/chats/<int:chat_id>/opened', methods=['POST'])
def mark_chat_opened(chat_id):
    """Record that this chat is the one on screen, so every device resumes it.
    Its own time, not updated_at: opening a chat isn't using it, and the chat
    list's "2 hours ago" reads updated_at."""
    with get_db() as conn:
        # A user can open two chats within one second and then reload.
        if conn.execute("""UPDATE chats SET opened_at=strftime('%Y-%m-%d %H:%M:%f','now')
                           WHERE id=?""", (chat_id,)).rowcount == 0:
            return not_found('Chat')
        # Remember the first speaker without changing updated_at. A late
        # open must never replace a selection already saved on this chat.
        speaker = json_body().get('persona_id')
        if type(speaker) is int and 0 < speaker < 2**63:
            changed = conn.execute(
                'UPDATE chats SET persona_id=? WHERE id=? AND persona_id IS NULL '
                'AND EXISTS (SELECT 1 FROM persona_versions WHERE id=?)', (speaker, chat_id, speaker)
            )
            if changed.rowcount:
                remove_speaker_from_scene(conn, chat_id, speaker)
        row = conn.execute('SELECT opened_at FROM chats WHERE id=?', (chat_id,)).fetchone()
        return jsonify({'opened_at': row['opened_at']})


@chats_bp.route('/api/chats/<int:chat_id>', methods=['DELETE'])
def delete_chat(chat_id):
    with get_db() as conn:
        if not conn.execute('SELECT id FROM chats WHERE id=?', (chat_id,)).fetchone():
            return not_found('Chat')
        conn.execute('DELETE FROM chats WHERE id=?', (chat_id,))
        return jsonify({'success': True})
