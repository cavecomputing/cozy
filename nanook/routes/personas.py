"""Persona identities own a name and picture. A speaker is one of their versions."""

import os

from flask import Blueprint, jsonify

from nanook import shared
from nanook.shared import avatar_upload, get_db, json_body, not_found, text_field

personas_bp = Blueprint('personas', __name__)


def persona_to_dict(row):
    d = dict(row)
    avatar_path = d.get('avatar_path')
    stamp = (d.get('updated_at') or '').replace(' ', 'T').replace(':', '')
    d['avatar_url'] = f'/personas/{avatar_path}?v={stamp}' if avatar_path else None
    return d


def _profile(conn, version_id):
    return conn.execute('SELECT * FROM persona_profiles WHERE id=?', (version_id,)).fetchone()


@personas_bp.route('/api/personas', methods=['GET'])
def list_personas():
    with get_db() as conn:
        rows = conn.execute('SELECT * FROM persona_profiles ORDER BY is_default DESC, created_at, id')
        return jsonify([persona_to_dict(r) for r in rows])


def _label_taken(conn, persona_id, label, except_id=None):
    return conn.execute(
        'SELECT 1 FROM persona_versions WHERE persona_id=? AND version_name=? AND id IS NOT ?',
        (persona_id, label, except_id)
    ).fetchone()


@personas_bp.route('/api/personas', methods=['POST'])
def create_persona():
    data = json_body()
    version_of = data.get('version_of')
    with get_db() as conn:
        conn.execute('BEGIN IMMEDIATE')
        if version_of is None:
            name = text_field(data, 'name')
            if not name:
                return jsonify({'error': 'name is required'}), 400
            persona_id = conn.execute('INSERT INTO personas (name) VALUES (?)', (name,)).lastrowid
            label = ''
        else:
            if type(version_of) is not int or not 0 < version_of < 2**63:
                return not_found('Persona')
            original = _profile(conn, version_of)
            if not original:
                return not_found('Persona')
            persona_id = original['family_id']
            label = text_field(data, 'version_name')
            if not label:
                return jsonify({'error': 'version_name is required'}), 400
            # Keep the line the user already sees when it becomes a version.
            # Check for a collision before writing either label.
            first_label = original['version_name'] or original['tagline'] or 'Original'
            if label.lower() == first_label.lower() or _label_taken(conn, persona_id, label):
                return jsonify({'error': 'This persona already has a version with that label.'}), 409
            if not original['version_name']:
                conn.execute('UPDATE persona_versions SET version_name=? WHERE id=?', (first_label, version_of))

        version_id = conn.execute(
            'INSERT INTO persona_versions (persona_id, version_name, tagline, description) VALUES (?,?,?,?)',
            (persona_id, label, text_field(data, 'tagline'), text_field(data, 'description'))
        ).lastrowid
        return jsonify(persona_to_dict(_profile(conn, version_id))), 201


@personas_bp.route('/api/personas/<int:version_id>', methods=['PUT'])
def update_persona(version_id):
    with get_db() as conn:
        conn.execute('BEGIN IMMEDIATE')
        row = _profile(conn, version_id)
        if not row:
            return not_found('Persona')
        data = json_body()
        label = text_field(data, 'version_name')
        if label and _label_taken(conn, row['family_id'], label, version_id):
            return jsonify({'error': 'This persona already has a version with that label.'}), 409
        # A version edit can arrive with a stale copy of the shared name.
        name = text_field(data, 'name')
        if name and 'version_name' not in data:
            conn.execute('UPDATE personas SET name=?, updated_at=CURRENT_TIMESTAMP WHERE id=?',
                         (name, row['family_id']))
        if label or 'tagline' in data or 'description' in data:
            tagline = text_field(data, 'tagline') if 'tagline' in data else row['tagline']
            description = text_field(data, 'description') if 'description' in data else row['description']
            conn.execute(
                'UPDATE persona_versions SET tagline=?, description=?, version_name=?, updated_at=CURRENT_TIMESTAMP WHERE id=?',
                (tagline, description, label or row['version_name'], version_id)
            )
        return jsonify(persona_to_dict(_profile(conn, version_id)))


@personas_bp.route('/api/persona-families/<int:family_id>', methods=['DELETE'])
@personas_bp.route('/api/personas/<int:version_id>', methods=['DELETE'])
def delete_persona(family_id=None, version_id=None):
    """Delete a whole persona in one transaction, or just one version of it."""
    with get_db() as conn:
        conn.execute('BEGIN IMMEDIATE')
        if version_id is not None:
            version = _profile(conn, version_id)
            if not version:
                return not_found('Persona')
            family_id = version['family_id']
        persona = conn.execute('SELECT * FROM personas WHERE id=?', (family_id,)).fetchone()
        if not persona:
            return not_found('Persona')

        # A single version leaves its chats to its oldest sibling. Removing
        # the last version is the same operation as removing the whole persona.
        heir = None
        if version_id is not None:
            heir = conn.execute('SELECT id FROM persona_versions WHERE persona_id=? AND id!=? ORDER BY id LIMIT 1',
                                (family_id, version_id)).fetchone()
        if heir:
            conn.execute('UPDATE messages SET persona_name=? WHERE persona_id=?', (persona['name'], version_id))
            conn.execute('UPDATE chats SET persona_id=? WHERE persona_id=?', (heir['id'], version_id))
            conn.execute('DELETE FROM persona_versions WHERE id=?', (version_id,))
            if version['is_default']:
                conn.execute('UPDATE persona_versions SET is_default=1 WHERE id=?', (heir['id'],))
        else:
            if conn.execute('SELECT 1 FROM persona_versions WHERE persona_id=? AND is_default=1', (family_id,)).fetchone():
                return jsonify({'error': 'Cannot delete the default persona'}), 400
            # Keep history before the foreign keys remove the versions and
            # scene memberships and clear their chats' speakers.
            conn.execute('UPDATE messages SET persona_name=? WHERE persona_id IN '
                         '(SELECT id FROM persona_versions WHERE persona_id=?)', (persona['name'], family_id))
            conn.execute('DELETE FROM personas WHERE id=?', (family_id,))
            picture = persona['avatar_path']
            if picture and not conn.execute('SELECT 1 FROM personas WHERE avatar_path=?', (picture,)).fetchone():
                try:
                    os.remove(os.path.join(shared.PERSONAS_DIR, picture))
                except FileNotFoundError:
                    pass
        return jsonify({'success': True, 'replacement_id': heir['id'] if heir else None})


@personas_bp.route('/api/personas/<int:version_id>/avatar', methods=['POST'])
def upload_persona_avatar(version_id):
    with get_db() as conn:
        conn.execute('BEGIN IMMEDIATE')
        row = _profile(conn, version_id)
        if not row:
            return not_found('Persona')
        file, ext, error = avatar_upload()
        if error:
            return error
        # The new picture lands whole before the old one goes. The old one used
        # to be deleted first, so a save that failed (a full disk) left the
        # persona with no picture at all.
        # One file for the whole family, named for it.
        family = row['family_id']
        old_filename = row['avatar_path']
        filename = f"{family}.{ext}"
        target = os.path.join(shared.PERSONAS_DIR, filename)
        shared.write_file_atomic(target, file.read())
        try:
            conn.execute(
                'UPDATE personas SET avatar_path=?, updated_at=CURRENT_TIMESTAMP WHERE id=?',
                (filename, family)
            )
            row = _profile(conn, version_id)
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
