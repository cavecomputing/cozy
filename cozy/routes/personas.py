"""Persona CRUD routes."""

import os

from flask import Blueprint, jsonify

from cozy import shared
from cozy.shared import avatar_upload, get_db, json_body, not_found, text_field

personas_bp = Blueprint('personas', __name__)


def family_of(row):
    """The id a persona's versions share. One that never had a version has no
    `family_id`, and its own id stands in."""
    return row['family_id'] or row['id']


def persona_to_dict(row):
    d = dict(row)
    d['family_id'] = family_of(row)
    avatar_path = d.get('avatar_path')
    stamp = (d.get('updated_at') or '').replace(' ', 'T').replace(':', '')
    d['avatar_url'] = f'/personas/{avatar_path}?v={stamp}' if avatar_path else None
    return d


@personas_bp.route('/api/personas', methods=['GET'])
def list_personas():
    with get_db() as conn:
        rows = conn.execute('SELECT * FROM personas ORDER BY is_default DESC, created_at ASC').fetchall()
        return jsonify([persona_to_dict(r) for r in rows])


@personas_bp.route('/api/personas', methods=['POST'])
def create_persona():
    data = json_body()
    name = text_field(data, 'name')
    version_of = data.get('version_of')
    if version_of is None and not name:
        return jsonify({'error': 'name is required'}), 400
    tagline = text_field(data, 'tagline')
    description = text_field(data, 'description')
    with get_db() as conn:
        # `version_of`: any persona this one is another version of. A version
        # is a persona of its own (its chats and messages name it by id) that
        # shares the family's name and picture.
        family = avatar_path = None
        version_name = ''
        if version_of is not None:
            # Matched here rather than bound into a query, where a list or a
            # number too large for SQLite raises instead of finding nothing.
            original = type(version_of) is int and next(
                (p for p in conn.execute('SELECT * FROM personas') if p['id'] == version_of), None)
            if not original:
                return not_found('Persona')
            version_name = text_field(data, 'version_name')
            if not version_name:
                return jsonify({'error': 'version_name is required'}), 400
            # Even an older editor sending a name cannot rename the family here.
            name = original['name']
            family, avatar_path = family_of(original), original['avatar_path']
            # The one it is a version of was the only one until now, so it
            # needed no name of its own.
            conn.execute("UPDATE personas SET version_name='Original' WHERE id=? AND version_name=''",
                         (original['id'],))
        cur = conn.execute(
            'INSERT INTO personas (name, tagline, description, family_id, version_name, avatar_path)'
            ' VALUES (?,?,?,?,?,?)',
            (name, tagline, description, family, version_name, avatar_path)
        )
        row = conn.execute('SELECT * FROM personas WHERE id=?', (cur.lastrowid,)).fetchone()
        return jsonify(persona_to_dict(row)), 201


def _rename_family(conn, family, name):
    """Every version of a persona carries the one name."""
    conn.execute('UPDATE personas SET name=?, updated_at=CURRENT_TIMESTAMP WHERE ? IN (id, family_id) AND name!=?',
                 (name, family, name))


@personas_bp.route('/api/personas/<int:persona_id>', methods=['PUT'])
def update_persona(persona_id):
    with get_db() as conn:
        row = conn.execute('SELECT * FROM personas WHERE id=?', (persona_id,)).fetchone()
        if not row:
            return not_found('Persona')
        data = json_body()
        # A version edit can arrive with a stale copy of the shared name.
        name = text_field(data, 'name')
        if name and 'version_name' not in data:
            _rename_family(conn, family_of(row), name)
        # Fall back only when the key is absent — an explicit '' clears the field
        tagline = text_field(data, 'tagline') if 'tagline' in data else row['tagline']
        description = text_field(data, 'description') if 'description' in data else row['description']
        version_name = text_field(data, 'version_name') or row['version_name']
        conn.execute(
            'UPDATE personas SET tagline=?, description=?, version_name=?, updated_at=CURRENT_TIMESTAMP WHERE id=?',
            (tagline, description, version_name, persona_id)
        )
        row = conn.execute('SELECT * FROM personas WHERE id=?', (persona_id,)).fetchone()
        return jsonify(persona_to_dict(row))


@personas_bp.route('/api/personas/<int:persona_id>', methods=['DELETE'])
def delete_persona(persona_id):
    with get_db() as conn:
        row = conn.execute('SELECT * FROM personas WHERE id=?', (persona_id,)).fetchone()
        if not row:
            return not_found('Persona')
        # One version of a persona can go where the persona can't. The oldest
        # of the others takes over what it was: the default, and the one
        # speaking in the chats it spoke in.
        heir = conn.execute('SELECT id FROM personas WHERE ? IN (id, family_id) AND id!=? ORDER BY id LIMIT 1',
                            (family_of(row), persona_id)).fetchone()
        if row['is_default'] and not heir:
            return jsonify({'error': 'Cannot delete the default persona'}), 400
        if heir:
            if row['is_default']:
                conn.execute('UPDATE personas SET is_default=1 WHERE id=?', (heir['id'],))
            conn.execute('UPDATE chats SET persona_id=? WHERE persona_id=?', (heir['id'], persona_id))
        # Its other versions go on showing the picture they share.
        shared_picture = conn.execute(
            'SELECT 1 FROM personas WHERE avatar_path=? AND id!=?', (row['avatar_path'], persona_id)
        ).fetchone()
        if row['avatar_path'] and not shared_picture:
            avatar_file = os.path.join(shared.PERSONAS_DIR, row['avatar_path'])
            try:
                os.remove(avatar_file)
            except FileNotFoundError:
                pass
        # Its messages keep the name they were sent under. They only hold the
        # persona's id, which names nobody once the row is gone.
        conn.execute(
            'UPDATE messages SET persona_name=? WHERE persona_id=?', (row['name'], persona_id)
        )
        conn.execute('DELETE FROM personas WHERE id=?', (persona_id,))
        return jsonify({'success': True})


@personas_bp.route('/api/personas/<int:persona_id>/avatar', methods=['POST'])
def upload_persona_avatar(persona_id):
    with get_db() as conn:
        row = conn.execute('SELECT * FROM personas WHERE id=?', (persona_id,)).fetchone()
        if not row:
            return not_found('Persona')
        file, ext, error = avatar_upload()
        if error:
            return error
        # The new picture lands whole before the old one goes. The old one used
        # to be deleted first, so a save that failed (a full disk) left the
        # persona with no picture at all.
        # One file for the whole family, named for it.
        family = family_of(row)
        old_filename = row['avatar_path']
        filename = f"{family}.{ext}"
        target = os.path.join(shared.PERSONAS_DIR, filename)
        shared.write_file_atomic(target, file.read())
        try:
            conn.execute(
                'UPDATE personas SET avatar_path=?, updated_at=CURRENT_TIMESTAMP WHERE ? IN (id, family_id)',
                (filename, family)
            )
            row = conn.execute('SELECT * FROM personas WHERE id=?', (persona_id,)).fetchone()
            conn.commit()
        except Exception:
            if filename != old_filename:
                os.remove(target)
            raise
    if old_filename and old_filename != filename:
        try:
            os.remove(os.path.join(shared.PERSONAS_DIR, old_filename))
        except FileNotFoundError:
            pass
    return jsonify(persona_to_dict(row))
