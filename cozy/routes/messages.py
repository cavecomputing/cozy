"""Message and swipe routes."""

import gzip

from flask import Blueprint, request, jsonify

from cozy.routes.chats import (
    MESSAGE_WITH_PERSONA_SQL, chat_with_scene, default_chat_name, messages_with_swipes,
    remove_speaker_from_scene,
)
from cozy.shared import get_db, json_body, not_found, text_field
from cozy.summarizer import dump_summary_json, fork_summary, parse_summary_json

messages_bp = Blueprint('messages', __name__)


def _swipe_to_dict(row):
    return {
        'id': row['id'],
        'content': row['content'],
        'created_at': row['created_at'],
        'edited_at': row['edited_at'],
        'output_tokens': row['output_tokens'],
    }


def _message_to_dict(row, swipes, swipe_index=0):
    message = dict(row)
    del message['selected_swipe_id']
    # A message that was never swiped or edited has one swipe, a copy of its
    # own content. Sent with every message, that doubled the size of a chat,
    # so `swipes` is only there when it says more than `content` does, and
    # the page stands the content in for it otherwise.
    if len(swipes) > 1 or any(s['edited_at'] or s['content'] != row['content'] for s in swipes):
        message['swipes'] = [_swipe_to_dict(swipe) for swipe in swipes]
        message['swipe_index'] = swipe_index
    elif swipes and swipes[0]['output_tokens'] is not None:
        message['output_tokens'] = swipes[0]['output_tokens']
    return message


@messages_bp.route('/api/chats/<int:chat_id>/fork', methods=['POST'])
def fork_chat(chat_id):
    """Create a new chat containing all messages up to and including message_id."""
    msg_id = request.args.get('message_id', type=int)
    if not msg_id:
        return jsonify({'error': 'message_id query parameter is required'}), 400

    with get_db() as conn:
        conn.execute('BEGIN IMMEDIATE')
        chat = conn.execute('SELECT * FROM chats WHERE id=?', (chat_id,)).fetchone()
        if not chat:
            return not_found('Chat')
        msg = conn.execute('SELECT * FROM messages WHERE id=? AND chat_id=?', (msg_id, chat_id)).fetchone()
        if not msg:
            return not_found('Message')

        name = default_chat_name()

        # Where the fork hangs: on this chat at this message, unless this chat is
        # itself a fork cut at this very message, in which case the new one joins
        # it as a sibling so the branches that meet at a message stay one group.
        # (A parent that has since been deleted no longer counts.)
        parent_chat_id, parent_msg_id = chat_id, msg_id
        if chat['fork_msg_id'] == msg_id and chat['parent_chat_id'] and conn.execute(
            'SELECT 1 FROM chats WHERE id=?', (chat['parent_chat_id'],)
        ).fetchone():
            parent_chat_id, parent_msg_id = chat['parent_chat_id'], chat['parent_msg_id']

        # A fork continues the same conversation, so per-chat settings come with it.
        # The Author's Note especially: it is user-written text the docs point at for
        # anything that must always be remembered, and losing it here was silent.
        # Auto Summary too — its memory is remapped onto the copies below, since
        # leaving it behind turned memory off and let older history silently drop
        # out of the fork's context.
        cur = conn.execute(
            'INSERT INTO chats (character_id, name, active_lorebook_id, active_lorebook_embedded, '
            'author_note, persona_id, summary_enabled, parent_chat_id, parent_msg_id) '
            'VALUES (?,?,?,?,?,?,?,?,?)',
            (chat['character_id'], name, chat['active_lorebook_id'], chat['active_lorebook_embedded'],
             chat['author_note'], chat['persona_id'], chat['summary_enabled'],
             parent_chat_id, parent_msg_id)
        )
        new_chat_id = cur.lastrowid
        conn.execute(
            'INSERT INTO chat_scene_versions (chat_id, version_id, position) '
            'SELECT ?, version_id, position FROM chat_scene_versions WHERE chat_id=?',
            (new_chat_id, chat_id)
        )

        messages_to_copy = conn.execute(
            'SELECT * FROM messages WHERE chat_id=? AND id <= ? ORDER BY id ASC',
            (chat_id, msg_id)
        ).fetchall()

        old_to_new = {}
        selected_swipes = {}
        for m in messages_to_copy:
            cur = conn.execute(
                'INSERT INTO messages (chat_id, role, content, persona_id, persona_name, created_at) '
                'VALUES (?,?,?,?,?,?)',
                (new_chat_id, m['role'], m['content'], m['persona_id'], m['persona_name'],
                 m['created_at'])
            )
            old_to_new[m['id']] = cur.lastrowid
            selected_swipes[m['selected_swipe_id']] = cur.lastrowid

        if old_to_new:
            placeholders = ','.join('?' for _ in old_to_new)
            swipes = conn.execute(
                f'SELECT * FROM message_swipes WHERE message_id IN ({placeholders}) ORDER BY id ASC',
                list(old_to_new.keys())
            ).fetchall()
            for s in swipes:
                cur = conn.execute(
                    'INSERT INTO message_swipes (message_id, content, created_at, edited_at, output_tokens) '
                    'VALUES (?,?,?,?,?)',
                    (old_to_new[s['message_id']], s['content'], s['created_at'], s['edited_at'],
                     s['output_tokens'])
                )
                # The copy shows the swipe its original was showing.
                if s['id'] in selected_swipes:
                    conn.execute(
                        'UPDATE messages SET selected_swipe_id=? WHERE id=?',
                        (cur.lastrowid, selected_swipes[s['id']]),
                    )

        # The fork's own copy of the message it was cut at, where its branch
        # pill goes; the parent's is parent_msg_id.
        conn.execute('UPDATE chats SET fork_msg_id=? WHERE id=?', (old_to_new[msg_id], new_chat_id))

        summary_json, watermark = fork_summary(
            chat['summary_json'], chat['summary_up_to_msg_id'], msg_id, old_to_new
        )
        if summary_json:
            conn.execute(
                'UPDATE chats SET summary_json=?, summary_up_to_msg_id=? WHERE id=?',
                (summary_json, watermark, new_chat_id),
            )

        return jsonify(chat_with_scene(conn, new_chat_id)), 201


@messages_bp.route('/api/chats/<int:chat_id>/messages', methods=['GET'])
def list_messages(chat_id):
    with get_db() as conn:
        if not conn.execute('SELECT id FROM chats WHERE id=?', (chat_id,)).fetchone():
            return not_found('Chat')
        response = jsonify([
            _message_to_dict(row, swipes, index)
            for row, swipes, index in messages_with_swipes(conn, chat_id)
        ])

    # Only history reads carry the entire transcript. Keep compression local
    # to this finished JSON response so it can never buffer a live reply.
    response.vary.add('Accept-Encoding')
    if response.content_length > 4096 and request.accept_encodings.best_match(['gzip', 'identity']) == 'gzip':
        compressed = gzip.compress(response.get_data(), compresslevel=1, mtime=0)
        if len(compressed) < response.content_length:
            response.set_data(compressed)
            response.headers['Content-Encoding'] = 'gzip'
    return response


def insert_message(conn, chat_id, role, content, persona_id=None, output_tokens=None, *, select_speaker=False):
    """Add a message to a chat, with the first swipe every message has.

    ``output_tokens`` is how many tokens the model wrote for a reply, thinking
    included, where its API said. A deleted speaker in a stale tab returns
    None so the caller can leave the unsent message in the composer.
    """
    if persona_id is not None:
        if type(persona_id) is not int or not 0 < persona_id < 2**63:
            return None
        conn.execute('BEGIN IMMEDIATE')
        if not conn.execute('SELECT 1 FROM persona_versions WHERE id=?', (persona_id,)).fetchone():
            return None
    cur = conn.execute(
        'INSERT INTO messages (chat_id, role, content, persona_id) VALUES (?,?,?,?)',
        (chat_id, role, content, persona_id)
    )
    msg_id = cur.lastrowid
    # Seed first swipe with the original content
    conn.execute(
        'INSERT INTO message_swipes (message_id, content, output_tokens) VALUES (?,?,?)',
        (msg_id, content, output_tokens),
    )
    # Direct message posts select their speaker. A streamed turn already has
    # a separate selection save, which may have moved on while memory ran.
    if select_speaker and role == 'user' and persona_id is not None:
        remove_speaker_from_scene(conn, chat_id, persona_id)
        conn.execute(
            'UPDATE chats SET updated_at=CURRENT_TIMESTAMP, persona_id=? WHERE id=?',
            (persona_id, chat_id),
        )
    else:
        conn.execute('UPDATE chats SET updated_at=CURRENT_TIMESTAMP WHERE id=?', (chat_id,))
    row = conn.execute(MESSAGE_WITH_PERSONA_SQL + '''
        WHERE m.id=?
    ''', (msg_id,)).fetchone()
    return _message_to_dict(row, [{'content': content, 'edited_at': None, 'output_tokens': output_tokens}])


def _rewind_summary(conn, msg_id, replacement=None):
    """Retain only complete batches before a changed message.

    Called within the write transaction, before the old content disappears.
    Later batches saw the old story too. An entry without a source range
    cannot be proven to precede this change.
    """
    row = conn.execute(
        'SELECT c.id, c.summary_json, m.content FROM messages m '
        'JOIN chats c ON c.id=m.chat_id WHERE m.id=? AND m.id<=c.summary_up_to_msg_id',
        (msg_id,),
    ).fetchone()
    if not row or row['content'] == replacement:
        return {}
    kept = []
    for line in parse_summary_json(row['summary_json'])['lines']:
        if 'end_msg_id' not in line or line['end_msg_id'] >= msg_id:
            break
        kept.append(line)
    summary = {'lines': kept}
    through = kept[-1]['end_msg_id'] if kept else None
    # An in-flight worker that used the old story must not publish over us.
    conn.execute(
        "UPDATE chats SET summary_json=?, summary_up_to_msg_id=?, "
        "summary_status='idle', summary_status_detail='' WHERE id=?",
        (dump_summary_json(summary) if kept else '', through, row['id']),
    )
    return {'memory': {'id': row['id'], 'summary': summary, 'summary_up_to_msg_id': through,
                       'summary_status': 'idle', 'summary_status_detail': ''}}


def insert_swipe(conn, msg_id, content, output_tokens=None):
    """Add a swipe to a message and put it on show."""
    cur = conn.execute(
        'INSERT INTO message_swipes (message_id, content, output_tokens) VALUES (?,?,?)',
        (msg_id, content, output_tokens),
    )
    changes = _rewind_summary(conn, msg_id, content)
    conn.execute(
        'UPDATE messages SET content=?, selected_swipe_id=? WHERE id=?',
        (content, cur.lastrowid, msg_id),
    )
    row = conn.execute('SELECT * FROM message_swipes WHERE id=?', (cur.lastrowid,)).fetchone()
    return {**dict(row), **changes}


@messages_bp.route('/api/chats/<int:chat_id>/messages', methods=['POST'])
def add_message(chat_id):
    with get_db() as conn:
        if not conn.execute('SELECT id FROM chats WHERE id=?', (chat_id,)).fetchone():
            return not_found('Chat')
        data       = json_body()
        role       = data.get('role', '')
        content    = text_field(data, 'content')
        if role not in ('user', 'character'):
            return jsonify({'error': 'role must be "user" or "character"'}), 400
        if not content:
            return jsonify({'error': 'content is required'}), 400
        row = insert_message(conn, chat_id, role, content, data.get('persona_id'), select_speaker=True)
        if row is None:
            return not_found('Persona')
        return jsonify(row), 201


# ── Swipe routes ───────────────────────────────────────────────────────────

@messages_bp.route('/api/messages/<int:msg_id>/swipes', methods=['POST'])
def add_swipe(msg_id):
    with get_db() as conn:
        msg = conn.execute('SELECT * FROM messages WHERE id=?', (msg_id,)).fetchone()
        if not msg:
            return not_found('Message')
        content = text_field(json_body(), 'content')
        if not content:
            return jsonify({'error': 'content is required'}), 400
        return jsonify(insert_swipe(conn, msg_id, content)), 201


# ── Message update / delete ────────────────────────────────────────────────

@messages_bp.route('/api/messages/<int:msg_id>', methods=['PUT'])
def update_message(msg_id):
    """Show one of a message's swipes, or rewrite it when `content` comes too.

    `swipe_index` names the swipe, counting from 0 in the order they were made.
    It is required either way. Text cannot name a swipe, since a regenerate that
    repeats itself leaves two holding the same text, and "the one on show" may
    not be the one the page had up: a page loaded before this route took an
    index pages through swipes by sending their text alone, which must not be
    read as an edit of whichever swipe is on show.
    """
    data = json_body()
    index = data.get('swipe_index')
    if not isinstance(index, int) or isinstance(index, bool) or index < 0:
        return jsonify({'error': 'swipe_index is required'}), 400
    content = text_field(data, 'content')
    if 'content' in data and not content:
        return jsonify({'error': 'content required'}), 400
    with get_db() as conn:
        conn.execute('BEGIN IMMEDIATE')
        if not conn.execute('SELECT id FROM messages WHERE id=?', (msg_id,)).fetchone():
            return not_found('Message')
        swipe = conn.execute(
            'SELECT id, content FROM message_swipes WHERE message_id=? '
            'ORDER BY id ASC LIMIT 1 OFFSET ?',
            (msg_id, index),
        ).fetchone()
        if not swipe:
            return not_found('Swipe')
        # Saved unchanged, an edit is not an edit: the swipe is only marked
        # when its text actually differs from what it held. Its token count
        # was the model's, so the rewritten text goes back to an estimate.
        if content and content != swipe['content']:
            conn.execute(
                'UPDATE message_swipes SET content=?, edited_at=CURRENT_TIMESTAMP, '
                'output_tokens=NULL WHERE id=?',
                (content, swipe['id']),
            )
        # The message carries a copy of the text on show, for everything that
        # reads a chat without its swipes. These two routes are what write it.
        changes = _rewind_summary(conn, msg_id, content or swipe['content'])
        conn.execute(
            'UPDATE messages SET content=?, selected_swipe_id=? WHERE id=?',
            (content or swipe['content'], swipe['id'], msg_id),
        )
        return jsonify({'success': True, **changes})


@messages_bp.route('/api/messages/<int:msg_id>', methods=['DELETE'])
def delete_message(msg_id):
    with get_db() as conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT id FROM messages WHERE id=?', (msg_id,)).fetchone()
        if not row:
            return not_found('Message')
        changes = _rewind_summary(conn, msg_id)
        conn.execute('DELETE FROM messages WHERE id=?', (msg_id,))
        return jsonify({'success': True, **changes})
