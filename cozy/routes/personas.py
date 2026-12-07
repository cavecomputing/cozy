"""Persona CRUD routes."""

import os

from flask import Blueprint, request, jsonify

from cozy import shared
from cozy.shared import get_db, json_body, not_found, persona_avatar_url, text_field

personas_bp = Blueprint('personas', __name__)


def persona_to_dict(row):
    d = dict(row)
    d['avatar_url'] = persona_avatar_url(d.get('avatar_path'), d.get('updated_at'))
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
    if not name:
        return jsonify({'error': 'name is required'}), 400
    tagline = text_field(data, 'tagline')
    description = text_field(data, 'description')
    with get_db() as conn:
        cur = conn.execute(
            'INSERT INTO personas (name, tagline, description) VALUES (?,?,?)', (name, tagline, description)
        )
        row = conn.execute('SELECT * FROM personas WHERE id=?', (cur.lastrowid,)).fetchone()
        return jsonify(persona_to_dict(row)), 201


@personas_bp.route('/api/personas/<int:persona_id>', methods=['PUT'])
def update_persona(persona_id):
    with get_db() as conn:
        row = conn.execute('SELECT * FROM personas WHERE id=?', (persona_id,)).fetchone()
        if not row:
            return not_found('Persona')
        data = json_body()
        name = text_field(data, 'name') or row['name']
        # Fall back only when the key is absent — an explicit '' clears the field
        tagline = text_field(data, 'tagline') if 'tagline' in data else row['tagline']
        description = text_field(data, 'description') if 'description' in data else row['description']
        conn.execute(
            'UPDATE personas SET name=?, tagline=?, description=?, updated_at=CURRENT_TIMESTAMP WHERE id=?',
            (name, tagline, description, persona_id)
        )
        row = conn.execute('SELECT * FROM personas WHERE id=?', (persona_id,)).fetchone()
        return jsonify(persona_to_dict(row))


@personas_bp.route('/api/personas/<int:persona_id>', methods=['DELETE'])
def delete_persona(persona_id):
    with get_db() as conn:
        row = conn.execute('SELECT * FROM personas WHERE id=?', (persona_id,)).fetchone()
        if not row:
            return not_found('Persona')
        if row['is_default']:
            return jsonify({'error': 'Cannot delete the default persona'}), 400
        if row['avatar_path']:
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
        if 'avatar' not in request.files:
            return jsonify({'error': 'No file provided'}), 400
        file = request.files['avatar']
        ext = shared.validate_image_extension(file)
        if not ext:
            return jsonify({'error': f'File type not allowed (use {", ".join(sorted(shared.ALLOWED_IMG))})'}), 400
        # The new picture lands whole before the old one goes. The old one used
        # to be deleted first, so a save that failed (a full disk) left the
        # persona with no picture at all.
        old_filename = row['avatar_path']
        filename = f"{persona_id}.{ext}"
        target = os.path.join(shared.PERSONAS_DIR, filename)
        shared.write_file_atomic(target, file.read())
        try:
            conn.execute(
                'UPDATE personas SET avatar_path=?, updated_at=CURRENT_TIMESTAMP WHERE id=?',
                (filename, persona_id)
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
