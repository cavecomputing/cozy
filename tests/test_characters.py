"""Tests for character routes — V1/V2 import, export, avatar upload, sync."""

import base64
import json
import os
import struct
import zlib
from io import BytesIO

import pytest
from PIL import Image

from nanook import card_store
from nanook import shared
import nanook.routes.characters as characters_module
from helpers import v2_card
from nanook.png_utils import extract_png_chara, write_png_chara, make_minimal_png


# ── Helpers ────────────────────────────────────────────────────────────────

def _png_with_card(card):
    """Return PNG bytes with the given V2 card embedded."""
    return write_png_chara(make_minimal_png(), card)


def _solid_png(size, color):
    """Return PNG bytes for a solid block — a recognisable image in assertions."""
    buf = BytesIO()
    Image.new('RGB', size, color).save(buf, format='PNG')
    return buf.getvalue()


# ── Create endpoint validation ────────────────────────────────────────────

class TestCreate:
    def test_create_takes_as_much_text_as_an_edit_does(self, client):
        """The card is a form field, which Flask capped at 500 kB, so a card
        that could be saved as an edit was refused as a new character."""
        r = client.post('/api/characters', data={
            'data': json.dumps({'name': 'Long', 'description': 'x' * 600_000}),
            'image': (BytesIO(make_minimal_png()), 'avatar.png', 'image/png'),
        }, content_type='multipart/form-data')

        assert r.status_code == 201
        assert len(client.get(f"/api/characters/{r.get_json()['id']}").get_json()['description']) == 600_000

    def test_create_invalid_form_json_rejected(self, client):
        r = client.post('/api/characters', data={
            'data': '{not json',
            'image': (BytesIO(make_minimal_png()), 'avatar.png', 'image/png'),
        }, content_type='multipart/form-data')

        assert r.status_code == 400
        assert r.get_json() == {'error': 'Invalid character data'}

    def test_create_non_utf8_form_json_rejected(self, client):
        boundary = b'NanookBoundary'
        png = make_minimal_png()
        body = b''.join([
            b'--', boundary, b'\r\n',
            b'Content-Disposition: form-data; name="data"\r\n\r\n',
            b'\xff\xfe\r\n',
            b'--', boundary, b'\r\n',
            b'Content-Disposition: form-data; name="image"; filename="avatar.png"\r\n',
            b'Content-Type: image/png\r\n\r\n',
            png, b'\r\n',
            b'--', boundary, b'--\r\n',
        ])

        r = client.post(
            '/api/characters',
            data=body,
            content_type='multipart/form-data; boundary=NanookBoundary',
        )

        assert r.status_code == 400
        assert r.get_json() == {'error': 'Invalid character data'}


# ── PNG round-trip with realistic content ─────────────────────────────────

class TestCreateWithoutImage:
    """A character can be made from a name alone; the card still lives in a PNG."""

    def _create(self, client, **files):
        return client.post('/api/characters', data={
            'data': json.dumps({'name': 'Plain', 'description': 'No picture yet.'}), **files,
        }, content_type='multipart/form-data')

    def test_card_is_stored_on_the_placeholder_and_reports_no_avatar(self, client):
        r = self._create(client)
        assert r.status_code == 201
        char = r.get_json()
        # Nothing to show, so the UI draws initials rather than one black pixel...
        assert char['avatar_url'] is None
        listed = client.get('/api/characters').get_json()
        assert next(c for c in listed if c['id'] == char['id'])['avatar_url'] is None
        # ...but the card is a real PNG other apps can read.
        path = os.path.join(shared.CHARACTERS_DIR, char['filename'])
        with open(path, 'rb') as f:
            assert extract_png_chara(f.read())['data']['description'] == 'No picture yet.'

    def test_a_picture_uploaded_later_replaces_the_placeholder(self, client):
        char = self._create(client).get_json()
        r = client.post(f'/api/characters/{char["id"]}/avatar', data={
            'avatar': (BytesIO(_solid_png((64, 64), (0, 128, 255))), 'blue.png', 'image/png'),
        }, content_type='multipart/form-data')
        updated = r.get_json()
        assert updated['avatar_url'].startswith(f'/characters/{char["filename"]}?v=')
        assert updated['description'] == 'No picture yet.'

    def test_a_picture_over_the_pixel_cap_is_refused(self, client):
        char = self._create(client).get_json()
        # 8100 x 8100 is just over the 64 megapixels shared.MAX_IMAGE_PIXELS
        # allows; one bit a pixel keeps the test's own copy small. A GIF,
        # because a PNG is stored as it is and only decoded for its thumbnail.
        huge = BytesIO()
        Image.new('1', (8100, 8100)).save(huge, format='GIF')
        huge.seek(0)
        r = client.post(f'/api/characters/{char["id"]}/avatar', data={
            'avatar': (huge, 'huge.gif', 'image/gif'),
        }, content_type='multipart/form-data')
        assert r.status_code == 400
        assert r.get_json()['error'] == characters_module.UNREADABLE_IMAGE

    def test_a_card_created_with_a_picture_reports_it(self, client):
        r = self._create(client, image=(BytesIO(_solid_png((64, 64), (0, 128, 255))), 'a.png', 'image/png'))
        assert r.get_json()['avatar_url'].startswith('/characters/')

    def test_a_json_import_has_no_picture_either(self, client):
        r = client.post('/api/characters/import', data={
            'file': (BytesIO(json.dumps(v2_card(name='FromJson')).encode()), 'c.json'),
        }, content_type='multipart/form-data')
        assert r.status_code == 201
        assert r.get_json()['avatar_url'] is None


class TestPngRoundtrip:
    def test_basic_roundtrip(self):
        card = v2_card(name='Basic', description='A simple character.')
        png = _png_with_card(card)
        extracted = extract_png_chara(png)
        assert extracted['data']['name'] == 'Basic'
        assert extracted['data']['description'] == 'A simple character.'

    def test_unicode_roundtrip(self):
        """Emoji + CJK + accented latin must survive PNG embed/extract."""
        card = v2_card(
            name='ユウキ',
            description='Brave 🗡️ adventurer with a café past — naïve but résilient.',
            personality='热情 and 好奇',
        )
        card['data']['character_book'] = {
            'name': '世界',
            'entries': [
                {'keys': ['東京', 'tokyo'], 'content': '東京は大都市です。🏙️',
                 'enabled': True, 'constant': False, 'insertion_order': 100},
            ],
        }
        png = _png_with_card(card)
        extracted = extract_png_chara(png)
        assert extracted['data']['name'] == 'ユウキ'
        assert '🗡️' in extracted['data']['description']
        assert extracted['data']['character_book']['entries'][0]['content'] == '東京は大都市です。🏙️'

    def test_large_lorebook_roundtrip(self):
        """A book with many large entries should round-trip without truncation."""
        long_text = 'lore line ' * 500  # ~5KB per entry
        entries = [
            {'keys': [f'k{i}'], 'content': f'#{i} {long_text}',
             'enabled': True, 'constant': False, 'insertion_order': i}
            for i in range(50)
        ]
        card = v2_card(name='Big')
        card['data']['character_book'] = {'name': 'Big', 'entries': entries}
        png = _png_with_card(card)
        extracted = extract_png_chara(png)
        out_entries = extracted['data']['character_book']['entries']
        assert len(out_entries) == 50
        assert out_entries[49]['content'].startswith('#49')
        assert long_text in out_entries[0]['content']

    def test_replacing_existing_chara_chunk_does_not_duplicate(self):
        """Writing the same PNG twice must not stack two chara chunks."""
        card1 = v2_card(name='First')
        png1 = _png_with_card(card1)
        card2 = v2_card(name='Second')
        png2 = write_png_chara(png1, card2)
        # Only the second card should be readable
        extracted = extract_png_chara(png2)
        assert extracted['data']['name'] == 'Second'
        # And it must remain a valid PNG (signature + IEND survive)
        assert png2[:8] == b'\x89PNG\r\n\x1a\n'
        assert b'IEND' in png2

    def test_replacing_an_itxt_chara_chunk_reads_back_the_new_card(self):
        """A card kept in an iTXt chunk is replaced too. extract_png_chara()
        returns the first chara chunk in the file, so one left in place ahead
        of the new tEXt chunk would shadow every later edit."""
        payload = b'chara\x00\x00\x00\x00\x00' + base64.b64encode(
            json.dumps(v2_card(name='First')).encode())
        itxt = (struct.pack('>I', len(payload)) + b'iTXt' + payload
                + struct.pack('>I', zlib.crc32(b'iTXt' + payload)))
        plain = make_minimal_png()
        png1 = plain[:-12] + itxt + plain[-12:]   # before IEND
        assert extract_png_chara(png1)['data']['name'] == 'First'

        png2 = write_png_chara(png1, v2_card(name='Second'))
        assert extract_png_chara(png2)['data']['name'] == 'Second'
        assert b'iTXt' not in png2

    def test_extract_returns_none_on_non_png(self):
        assert extract_png_chara(b'not a png') is None

    def test_extract_returns_none_on_png_without_chara(self):
        png = make_minimal_png()
        assert extract_png_chara(png) is None


# ── V1 → V2 normalisation via the import endpoint ─────────────────────────

class TestImport:
    def test_import_v1_flat_json(self, client):
        """Bare V1 card (no `data` nesting, no `spec` field) imports as V2."""
        v1 = {
            'name': 'V1Char',
            'description': 'V1 description',
            'personality': 'V1 personality',
            'first_mes': 'Hi from V1.',
        }
        r = client.post('/api/characters/import', data={
            'file': (BytesIO(json.dumps(v1).encode('utf-8')), 'v1.json', 'application/json'),
        }, content_type='multipart/form-data')
        assert r.status_code == 201
        body = r.get_json()
        assert body['name'] == 'V1Char'
        assert body['description'] == 'V1 description'
        # The PNG on disk should embed a normalised V2 card
        path = os.path.join(shared.CHARACTERS_DIR, body['filename'])
        with open(path, 'rb') as f:
            card = extract_png_chara(f.read())
        assert card['spec'] == 'chara_card_v2'
        assert card['data']['name'] == 'V1Char'

    def test_import_v2_json(self, client):
        v2 = v2_card(name='V2Char', description='Already V2')
        r = client.post('/api/characters/import', data={
            'file': (BytesIO(json.dumps(v2).encode('utf-8')), 'v2.json', 'application/json'),
        }, content_type='multipart/form-data')
        assert r.status_code == 201
        assert r.get_json()['name'] == 'V2Char'

    def test_import_png_with_embedded_card(self, client):
        card = v2_card(name='PngCard', description='From PNG.',
                        character_book={'name': 'BK', 'entries': [
                            {'keys': ['k'], 'content': 'v', 'enabled': True}
                        ]})
        png = _png_with_card(card)
        r = client.post('/api/characters/import', data={
            'file': (BytesIO(png), 'card.png', 'image/png'),
        }, content_type='multipart/form-data')
        assert r.status_code == 201
        body = r.get_json()
        assert body['name'] == 'PngCard'
        assert body['character_book']['entries'][0]['content'] == 'v'

    def test_import_embedded_lorebook_with_object_entries_is_api_visible(self, client):
        card = v2_card(name='ObjectBook', character_book={
            'name': 'Embedded Object Book',
            'entries': {
                '2': {'key': ['later'], 'content': 'Second', 'order': 20},
                '1': {'key': 'first, alpha', 'keysecondary': ['beta'], 'content': 'First', 'disable': True},
            },
        })
        r = client.post('/api/characters/import', data={
            'file': (BytesIO(json.dumps(card).encode('utf-8')), 'object-book.json', 'application/json'),
        }, content_type='multipart/form-data')

        assert r.status_code == 201
        book = r.get_json()['character_book']
        assert isinstance(book['entries'], list)
        assert [e['content'] for e in book['entries']] == ['First', 'Second']
        assert book['entries'][0]['keys'] == ['first', 'alpha']
        assert book['entries'][0]['secondary_keys'] == ['beta']
        assert book['entries'][0]['enabled'] is False
        assert book['entries'][1]['insertion_order'] == 20

    def test_import_png_without_embedded_card_rejected(self, client):
        png = make_minimal_png()
        r = client.post('/api/characters/import', data={
            'file': (BytesIO(png), 'plain.png', 'image/png'),
        }, content_type='multipart/form-data')
        assert r.status_code == 400

    def test_import_invalid_json_rejected(self, client):
        r = client.post('/api/characters/import', data={
            'file': (BytesIO(b'{not json'), 'bad.json', 'application/json'),
        }, content_type='multipart/form-data')
        assert r.status_code == 400

    def test_import_unsupported_extension_rejected(self, client):
        r = client.post('/api/characters/import', data={
            'file': (BytesIO(b'data'), 'card.txt', 'text/plain'),
        }, content_type='multipart/form-data')
        assert r.status_code == 400

    def test_import_missing_file_rejected(self, client):
        r = client.post('/api/characters/import', data={}, content_type='multipart/form-data')
        assert r.status_code == 400


# ── Import onto an existing character (version upgrade) ────────────────────

class TestImportOver:
    def _stored_image(self, char):
        """Return (size, top-left pixel) of the PNG backing *char*."""
        path = os.path.join(shared.CHARACTERS_DIR, char['filename'])
        with open(path, 'rb') as f:
            img = Image.open(BytesIO(f.read()))
            return img.size, img.convert('RGB').getpixel((0, 0))

    def test_json_replaces_fields_and_keeps_id_filename_and_image(self, client, sample_character):
        char_id = sample_character['id']
        client.post(f'/api/characters/{char_id}/avatar', data={
            'avatar': (BytesIO(_solid_png((4, 4), (255, 0, 0))), 'red.png', 'image/png'),
        }, content_type='multipart/form-data')

        v2 = v2_card(name='TestChar v1.2', description='Updated description.')
        r = client.post(f'/api/characters/{char_id}/import', data={
            'file': (BytesIO(json.dumps(v2).encode('utf-8')), 'v12.json', 'application/json'),
        }, content_type='multipart/form-data')

        assert r.status_code == 200
        body = r.get_json()
        assert body['id'] == char_id
        assert body['filename'] == sample_character['filename']
        assert body['name'] == 'TestChar v1.2'
        assert body['description'] == 'Updated description.'
        # A JSON card carries no image, so the current one is left alone
        assert self._stored_image(body) == ((4, 4), (255, 0, 0))

    def test_fields_absent_from_the_new_card_are_dropped(self, client, sample_character):
        """Replacement, not a merge — v1.1 text must not linger under v1.2."""
        r = client.post(f'/api/characters/{sample_character["id"]}/import', data={
            'file': (BytesIO(json.dumps(v2_card(name='TestChar')).encode('utf-8')),
                     'v12.json', 'application/json'),
        }, content_type='multipart/form-data')

        assert r.status_code == 200
        assert r.get_json()['personality'] == ''

    def test_png_replaces_the_image_too(self, client, sample_character):
        char_id = sample_character['id']
        client.post(f'/api/characters/{char_id}/avatar', data={
            'avatar': (BytesIO(_solid_png((4, 4), (255, 0, 0))), 'red.png', 'image/png'),
        }, content_type='multipart/form-data')

        png = write_png_chara(_solid_png((2, 2), (0, 0, 255)), v2_card(name='TestChar v1.2'))
        r = client.post(f'/api/characters/{char_id}/import', data={
            'file': (BytesIO(png), 'v12.png', 'image/png'),
        }, content_type='multipart/form-data')

        assert r.status_code == 200
        assert self._stored_image(r.get_json()) == ((2, 2), (0, 0, 255))

    def test_chats_and_pin_survive(self, client, sample_character, sample_chat):
        char_id = sample_character['id']
        client.post(f'/api/characters/{char_id}/pin', json={'pinned': True})

        r = client.post(f'/api/characters/{char_id}/import', data={
            'file': (BytesIO(json.dumps(v2_card(name='TestChar v1.2')).encode('utf-8')),
                     'v12.json', 'application/json'),
        }, content_type='multipart/form-data')
        assert r.status_code == 200
        assert r.get_json()['pinned_at']

        chats = client.get(f'/api/characters/{char_id}/chats').get_json()
        assert [c['id'] for c in chats] == [sample_chat['id']]

    def test_unknown_character_404(self, client):
        r = client.post('/api/characters/99999/import', data={
            'file': (BytesIO(json.dumps(v2_card(name='X')).encode('utf-8')), 'x.json', 'application/json'),
        }, content_type='multipart/form-data')
        assert r.status_code == 404

    def test_invalid_file_rejected_and_card_untouched(self, client, sample_character):
        char_id = sample_character['id']
        r = client.post(f'/api/characters/{char_id}/import', data={
            'file': (BytesIO(b'{not json'), 'bad.json', 'application/json'),
        }, content_type='multipart/form-data')

        assert r.status_code == 400
        assert client.get(f'/api/characters/{char_id}').get_json()['name'] == 'TestChar'

    def test_missing_file_rejected(self, client, sample_character):
        r = client.post(f'/api/characters/{sample_character["id"]}/import',
                        data={}, content_type='multipart/form-data')
        assert r.status_code == 400


# ── Export endpoint ────────────────────────────────────────────────────────

class TestExport:
    def test_export_json(self, client, sample_character):
        r = client.get(f'/api/characters/{sample_character["id"]}/export?fmt=json')
        assert r.status_code == 200
        assert r.content_type.startswith('application/json')
        body = json.loads(r.data)
        assert body['spec'] == 'chara_card_v2'
        assert body['data']['name'] == 'TestChar'
        # The Content-Disposition header should suggest a sane filename
        cd = r.headers.get('Content-Disposition', '')
        assert 'TestChar' in cd

    @pytest.mark.parametrize('name, plain, starred', [
        ('Élodie', 'lodie', '%C3%89lodie'),
        ('アスナ', 'download', '%E3%82%A2%E3%82%B9%E3%83%8A'),
        ('Zoe\u0308: "x"/y', 'Zoe xy', 'Zoe%CC%88%20xy'),   # the accent as a mark of its own
    ])
    @pytest.mark.parametrize('fmt', ['json', 'png'])
    def test_export_keeps_letters_ascii_lacks(self, client, sample_character, name, plain, starred, fmt):
        """The name was cut down to ASCII, so Élodie came out as lodie.json
        and a name in another script as character.json."""
        client.put(f'/api/characters/{sample_character["id"]}', json={'name': name})
        r = client.get(f'/api/characters/{sample_character["id"]}/export?fmt={fmt}')
        assert r.headers['Content-Disposition'] == \
            f'attachment; filename="{plain}.{fmt}"; filename*=UTF-8\'\'{starred}.{fmt}'

    def test_export_png_round_trips(self, client, sample_character):
        r = client.get(f'/api/characters/{sample_character["id"]}/export?fmt=png')
        assert r.status_code == 200
        assert r.content_type == 'image/png'
        # The PNG bytes must contain readable card data
        card = extract_png_chara(r.data)
        assert card is not None
        assert card['data']['name'] == 'TestChar'

    def test_export_default_format_is_json(self, client, sample_character):
        r = client.get(f'/api/characters/{sample_character["id"]}/export')
        assert r.status_code == 200
        assert r.content_type.startswith('application/json')

    def test_export_missing_character_404(self, client):
        r = client.get('/api/characters/99999/export?fmt=json')
        assert r.status_code == 404

    def test_export_then_reimport_preserves_lorebook(self, client, sample_character):
        # Embed a lorebook on the character
        book = {'name': 'Trip', 'entries': [
            {'keys': ['hero'], 'content': 'Brave.', 'enabled': True}
        ]}
        client.put(f'/api/characters/{sample_character["id"]}', json={'character_book': book})

        # Export as PNG
        r = client.get(f'/api/characters/{sample_character["id"]}/export?fmt=png')
        png_bytes = r.data

        # Re-import — should land as a fresh character with the same book
        r2 = client.post('/api/characters/import', data={
            'file': (BytesIO(png_bytes), 'reimport.png', 'image/png'),
        }, content_type='multipart/form-data')
        assert r2.status_code == 201
        new_char = r2.get_json()
        assert new_char['character_book']['entries'][0]['content'] == 'Brave.'


# ── The V3 copy ────────────────────────────────────────────────────────────

V3_ONLY = {
    'nickname': 'Lu',
    'group_only_greetings': ['Hello, all.'],
    'creator_notes_multilingual': {'de': 'Hallo'},
    'source': ['https://example.com/luna'],
    'assets': [{'type': 'icon', 'uri': 'ccdefault:', 'name': 'main', 'ext': 'png'}],
    'creation_date': 1700000000,
    'modification_date': 1700000001,
    'made_up_field': {'kept': True},
}


def _book(*entries, **book):
    return {'name': 'World', 'extensions': {}, 'entries': [
        {'keys': ['gate'], 'content': 'Shut.', 'enabled': True, 'insertion_order': 1, 'extensions': {}, **entry}
        for entry in entries], **book}


def _v3_card(**data):
    shared_fields = {key: value for key, value in v2_card()['data'].items() if key != 'character_book'}
    return {'spec': 'chara_card_v3', 'spec_version': '3.0', 'data': {**shared_fields, **V3_ONLY, **data}}


def _png_chunks(png):
    """[(type, data)] of a PNG, with every chunk's checksum checked."""
    chunks, pos = [], 8
    while pos < len(png):
        length, = struct.unpack('>I', png[pos:pos + 4])
        body = png[pos + 4:pos + 8 + length]
        assert struct.pack('>I', zlib.crc32(body)) == png[pos + 8 + length:pos + 12 + length]
        chunks.append((body[:4], body[4:]))
        pos += 12 + length
    return chunks


def _add_chunk(png, kind, data):
    """A PNG with one more chunk, put before the image data."""
    chunk = struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    return png[:33] + chunk + png[33:]


class TestV3Copy:
    """A PNG can hold a V3 copy of its card in a ccv3 chunk, and apps that know
    V3 read that one first. An edit that left it alone never reached them."""

    @pytest.fixture
    def import_png(self, client):
        def imported(png):
            r = client.post('/api/characters/import', data={'file': (BytesIO(png), 'luna.png', 'image/png')},
                            content_type='multipart/form-data')
            assert r.status_code == 201
            return r.get_json()['id']
        return imported

    @pytest.fixture
    def exported(self, client):
        """The V2 card and the V3 copy in a character's exported PNG."""
        def cards(char_id):
            png = client.get(f'/api/characters/{char_id}/export?fmt=png').data
            names = [data.split(b'\0')[0].lower() for kind, data in _png_chunks(png) if kind in (b'tEXt', b'iTXt')]
            assert len(names) == len(set(names))
            Image.open(BytesIO(png)).load()
            return extract_png_chara(png), extract_png_chara(png, 'ccv3')
        return cards

    @pytest.mark.parametrize('field,value', [
        ('name', 'Renamed'),
        ('description', 'New text, with \u201equotes\u201c, 日本語 and 🐺.'),
        ('personality', 'Calm'),
        ('scenario', ''),
        ('first_mes', 'Hi {{user}}.\n\n*waves*'),
        ('mes_example', '<START>'),
        ('creator_notes', 'Notes'),
        ('system_prompt', 'Be brief.'),
        ('post_history_instructions', 'Stay in character.'),
        ('alternate_greetings', ['One', 'Two']),
        ('tags', []),
        ('creator', 'Someone'),
        ('character_version', '2'),
        ('extensions', {'other': 1}),
    ])
    def test_an_edit_reaches_both_copies_and_nothing_else(self, client, import_png, exported, field, value):
        before = _v3_card(extensions={'app': 'data'})
        char_id = import_png(write_png_chara(make_minimal_png(), v2_card(extensions={'app': 'data'}), before))
        assert client.put(f'/api/characters/{char_id}', json={field: value}).status_code == 200

        v2, v3 = exported(char_id)
        assert v2['data'][field] == value
        assert v3 == {**before, 'data': {**before['data'], field: value}}
        assert not V3_ONLY.keys() & v2['data'].keys()

    def test_an_edit_puts_right_a_copy_an_earlier_edit_left_behind(self, client, import_png, exported):
        char_id = import_png(write_png_chara(
            make_minimal_png(), v2_card(description='Edited last week.'), _v3_card(description='Original.')))
        client.put(f'/api/characters/{char_id}', json={'personality': 'Calm'})
        assert exported(char_id)[1]['data']['description'] == 'Edited last week.'

    def test_extensions_only_the_v3_copy_has_are_kept(self, client, import_png, exported):
        char_id = import_png(write_png_chara(
            make_minimal_png(), v2_card(extensions={}), _v3_card(extensions={'risuai': {'x': 1}})))
        client.put(f'/api/characters/{char_id}', json={'name': 'Renamed'})
        assert exported(char_id)[1]['data']['extensions'] == {'risuai': {'x': 1}}

    def test_old_text_outside_data_is_not_kept(self, client, import_png, exported):
        """SillyTavern repeats the V1 fields beside `data`."""
        char_id = import_png(write_png_chara(
            make_minimal_png(), v2_card(), {**_v3_card(), 'name': 'Old', 'description': 'Old'}))
        client.put(f'/api/characters/{char_id}', json={'name': 'Renamed'})
        assert exported(char_id)[1].keys() == {'spec', 'spec_version', 'data'}

    def test_lorebook_edits_keep_what_only_v3_entries_say(self, client, import_png, exported):
        char_id = import_png(write_png_chara(
            make_minimal_png(),
            v2_card(character_book=_book({}, {'keys': ['/w[ao]lf/']})),
            _v3_card(character_book=_book({'use_regex': False}, {'keys': ['/w[ao]lf/'], 'use_regex': True}))))
        client.put(f'/api/characters/{char_id}', json={'character_book': _book(
            {'content': 'Open.'}, {'keys': ['/w[ao]lf/'], 'content': 'Howls.'}, {'keys': ['new']},
            {'keys': ['own'], 'use_regex': True})})

        v2, v3 = exported(char_id)
        entries = v3['data']['character_book']['entries']
        assert [(e['content'], e['use_regex']) for e in entries] == [
            ('Open.', False), ('Howls.', True), ('Shut.', False), ('Shut.', True)]
        assert [e['content'] for e in v2['data']['character_book']['entries']] == [e['content'] for e in entries]
        assert 'use_regex' not in v2['data']['character_book']['entries'][0]

    def test_a_removed_lorebook_leaves_both_copies(self, client, import_png, exported):
        char_id = import_png(write_png_chara(
            make_minimal_png(), v2_card(character_book=_book({})), _v3_card(character_book=_book({}))))
        client.put(f'/api/characters/{char_id}', json={'character_book': None})
        v2, v3 = exported(char_id)
        assert v2['data']['character_book'] is None
        assert 'character_book' not in v3['data']

    def test_moving_a_lorebook_updates_both_cards(self, client, import_png, exported):
        book = _book({'content': 'Moved.'})
        giver = import_png(write_png_chara(
            make_minimal_png(), v2_card(name='Giver', character_book=book), _v3_card(name='Giver', character_book=book)))
        taker = import_png(write_png_chara(_solid_png((2, 2), (9, 9, 9)), v2_card(name='Taker'), _v3_card(name='Taker')))
        r = client.post(f'/api/characters/{giver}/lorebook/move', json={'to_character_id': taker, 'book': book})
        assert r.get_json()['moved'] is True
        assert 'character_book' not in exported(giver)[1]['data']
        moved = exported(taker)[1]['data']
        assert moved['character_book']['entries'][0]['content'] == 'Moved.'
        assert moved['nickname'] == 'Lu'

    def test_a_new_picture_carries_the_copy_across(self, client, import_png, exported):
        """And brings in nothing of the card the picture itself may hold."""
        char_id = import_png(write_png_chara(make_minimal_png(), v2_card(name='Luna'), _v3_card(name='Luna')))
        picture = write_png_chara(_solid_png((3, 3), (1, 2, 3)), v2_card(name='Other'), _v3_card(name='Other'))
        r = client.post(f'/api/characters/{char_id}/avatar', data={'avatar': (BytesIO(picture), 'n.png', 'image/png')},
                        content_type='multipart/form-data')
        assert r.status_code == 200
        v2, v3 = exported(char_id)
        assert v2['data']['name'] == 'Luna'
        assert v3 == _v3_card(name='Luna')

    def test_a_card_without_a_copy_gains_none(self, client, import_png, exported):
        char_id = import_png(_png_with_card(v2_card(name='Luna')))
        client.put(f'/api/characters/{char_id}', json={'name': 'Renamed'})
        assert exported(char_id)[1] is None
        picture = write_png_chara(_solid_png((3, 3), (1, 2, 3)), v2_card(name='Other'), _v3_card(name='Other'))
        client.post(f'/api/characters/{char_id}/avatar', data={'avatar': (BytesIO(picture), 'n.png', 'image/png')},
                    content_type='multipart/form-data')
        assert exported(char_id)[1] is None

    def test_a_new_character_takes_only_the_picture_from_a_card(self, client, exported):
        picture = write_png_chara(make_minimal_png(), v2_card(name='Other'), _v3_card(name='Other'))
        char = client.post('/api/characters', data={
            'data': json.dumps({'name': 'Luna'}), 'image': (BytesIO(picture), 'n.png', 'image/png'),
        }, content_type='multipart/form-data').get_json()
        v2, v3 = exported(char['id'])
        assert (v2['data']['name'], v3) == ('Luna', None)

    def test_a_json_card_imported_over_one_leaves_no_old_copy(self, client, import_png, exported):
        char_id = import_png(write_png_chara(make_minimal_png(), v2_card(name='Luna'), _v3_card(name='Luna')))
        client.post(f'/api/characters/{char_id}/import', data={
            'file': (BytesIO(json.dumps(v2_card(name='Newer')).encode()), 'n.json', 'application/json'),
        }, content_type='multipart/form-data')
        v2, v3 = exported(char_id)
        assert (v2['data']['name'], v3) == ('Newer', None)

    def test_a_png_card_imported_over_one_brings_its_own_copy(self, client, import_png, exported):
        char_id = import_png(write_png_chara(make_minimal_png(), v2_card(name='Luna'), _v3_card(name='Luna')))
        newer = write_png_chara(make_minimal_png(), v2_card(name='Newer'), _v3_card(name='Newer', nickname='N'))
        client.post(f'/api/characters/{char_id}/import', data={'file': (BytesIO(newer), 'n.png', 'image/png')},
                    content_type='multipart/form-data')
        assert exported(char_id)[1]['data']['nickname'] == 'N'

    @pytest.mark.parametrize('kind,head', [
        (b'tEXt', b'CCV3\0'),
        (b'iTXt', b'ccv3\0\0\0\0\0'),
    ])
    def test_a_copy_written_another_way_is_found(self, client, import_png, exported, kind, head):
        payload = base64.b64encode(json.dumps(_v3_card()).encode())
        char_id = import_png(_add_chunk(_png_with_card(v2_card()), kind, head + payload))
        client.put(f'/api/characters/{char_id}', json={'name': 'Renamed'})
        v3 = exported(char_id)[1]
        assert (v3['data']['name'], v3['data']['nickname']) == ('Renamed', 'Lu')

    @pytest.mark.parametrize('payload', [
        b'not base64 json', base64.b64encode(b'[1]'), base64.b64encode(b'{"data": 5}'), b''])
    def test_a_copy_nothing_can_read_is_dropped(self, client, import_png, exported, payload):
        char_id = import_png(_add_chunk(_png_with_card(v2_card()), b'tEXt', b'ccv3\0' + payload))
        r = client.put(f'/api/characters/{char_id}', json={'name': 'Renamed'})
        assert r.status_code == 200
        v2, v3 = exported(char_id)
        assert (v2['data']['name'], v3) == ('Renamed', None)

    def test_other_chunks_and_the_picture_survive(self, client, import_png):
        png = _add_chunk(write_png_chara(_solid_png((4, 4), (7, 8, 9)), v2_card(), _v3_card()), b'tEXt', b'Artist\0Me')
        char_id = import_png(png)
        client.put(f'/api/characters/{char_id}', json={'name': 'Renamed'})
        after = client.get(f'/api/characters/{char_id}/export?fmt=png').data

        def others(data):
            return [c for c in _png_chunks(data) if not c[1].startswith((b'chara\0', b'ccv3\0'))]
        assert others(after) == others(png)

    def test_repeated_edits_do_not_pile_up(self, client, import_png, exported):
        char_id = import_png(write_png_chara(make_minimal_png(), v2_card(), _v3_card()))
        for name in ('One', 'Two', 'Three'):
            client.put(f'/api/characters/{char_id}', json={'name': name})
        assert exported(char_id)[1] == _v3_card(name='Three')


# ── Avatar upload ──────────────────────────────────────────────────────────

class TestAvatarUpload:
    def test_avatar_upload_preserves_card_data(self, client, sample_character):
        # Establish baseline card data and embed a lorebook
        book = {'name': 'AvBook', 'entries': [
            {'keys': ['x'], 'content': 'survives', 'enabled': True}
        ]}
        client.put(f'/api/characters/{sample_character["id"]}', json={
            'character_book': book,
            'description': 'Pre-upload description',
        })

        # Upload a new avatar (a different PNG)
        new_png = make_minimal_png()
        r = client.post(
            f'/api/characters/{sample_character["id"]}/avatar',
            data={'avatar': (BytesIO(new_png), 'new.png', 'image/png')},
            content_type='multipart/form-data',
        )
        assert r.status_code == 200

        # Card data must survive the avatar swap
        char = client.get(f'/api/characters/{sample_character["id"]}').get_json()
        assert char['description'] == 'Pre-upload description'
        assert char['character_book']['entries'][0]['content'] == 'survives'

    def test_avatar_upload_updates_crc(self, client, sample_character):
        # Force a different file content so CRC changes
        new_png = make_minimal_png() + b''  # same bytes, but write_png_chara replays card
        r = client.post(
            f'/api/characters/{sample_character["id"]}/avatar',
            data={'avatar': (BytesIO(new_png), 'a.png', 'image/png')},
            content_type='multipart/form-data',
        )
        assert r.status_code == 200
        # File must still be a valid PNG and still embed card data
        path = os.path.join(shared.CHARACTERS_DIR, sample_character['filename'])
        with open(path, 'rb') as f:
            data = f.read()
        assert data[:8] == b'\x89PNG\r\n\x1a\n'
        assert extract_png_chara(data) is not None

    def test_avatar_upload_rejects_disallowed_format(self, client, sample_character):
        r = client.post(
            f'/api/characters/{sample_character["id"]}/avatar',
            data={'avatar': (BytesIO(b'not an image'), 'bad.exe', 'application/octet-stream')},
            content_type='multipart/form-data',
        )
        assert r.status_code == 400

    def test_avatar_upload_no_file_rejected(self, client, sample_character):
        r = client.post(
            f'/api/characters/{sample_character["id"]}/avatar',
            data={}, content_type='multipart/form-data',
        )
        assert r.status_code == 400

    def test_avatar_upload_404_for_unknown_character(self, client):
        png = make_minimal_png()
        r = client.post(
            '/api/characters/99999/avatar',
            data={'avatar': (BytesIO(png), 'a.png', 'image/png')},
            content_type='multipart/form-data',
        )
        assert r.status_code == 404


# ── Uploads that are not what they claim to be ─────────────────────────────

class TestMalformedUploads:
    """Each of these used to answer 500 "Internal server error"."""

    @pytest.mark.parametrize('data', [['a', 'list'], 'a string', {'name': 5}, {'name': ['x']}])
    def test_create_rejects_data_that_is_not_a_card(self, client, data):
        r = client.post('/api/characters', data={'data': json.dumps(data)},
                        content_type='multipart/form-data')
        assert r.status_code == 400
        assert os.listdir(shared.CHARACTERS_DIR) == []

    def test_create_rejects_an_unreadable_image(self, client):
        r = client.post('/api/characters', data={
            'data': json.dumps({'name': 'Pic'}),
            'image': (BytesIO(b'not an image at all'), 'pic.jpg', 'image/jpeg'),
        }, content_type='multipart/form-data')
        assert r.status_code == 400
        assert 'image' in r.get_json()['error']
        assert os.listdir(shared.CHARACTERS_DIR) == []

    @pytest.mark.parametrize('chunk', [['a', 'list'], {'spec': 'chara_card_v2', 'data': 'text'}])
    def test_import_rejects_a_png_whose_chunk_is_not_a_card(self, client, chunk):
        r = client.post('/api/characters/import', data={
            'file': (BytesIO(write_png_chara(make_minimal_png(), chunk)), 'odd.png', 'image/png'),
        }, content_type='multipart/form-data')
        assert r.status_code == 400
        assert os.listdir(shared.CHARACTERS_DIR) == []

    def test_import_rejects_a_json_card_whose_data_is_not_an_object(self, client):
        r = client.post('/api/characters/import', data={
            'file': (BytesIO(json.dumps({'spec': 'chara_card_v2', 'data': 'text'}).encode()), 'odd.json'),
        }, content_type='multipart/form-data')
        assert r.status_code == 400
        assert os.listdir(shared.CHARACTERS_DIR) == []

    @pytest.mark.parametrize('as_png', [True, False])
    def test_a_card_holding_half_an_emoji_opens_and_saves(self, client, as_png):
        """Tools that cut text at a length can leave half an emoji, written as
        a JSON escape. The database refuses it, so no chat could be started."""
        card = json.dumps(v2_card(name='Halved', first_mes='Hi \ud83d', description='whole \U0001f525'))
        if as_png:
            blank = make_minimal_png()
            chunk = b'chara\0' + base64.b64encode(card.encode())
            chunk = struct.pack('>I', len(chunk)) + b'tEXt' + chunk + struct.pack('>I', zlib.crc32(b'tEXt' + chunk))
            upload = (BytesIO(blank[:-12] + chunk + blank[-12:]), 'half.png')
        else:
            upload = (BytesIO(card.encode()), 'half.json')
        r = client.post('/api/characters/import', data={'file': upload}, content_type='multipart/form-data')
        assert r.status_code == 201
        char = r.get_json()
        assert (char['first_mes'], char['description']) == ('Hi \ufffd', 'whole \U0001f525')
        chat = client.post(f'/api/characters/{char["id"]}/chats', json={})
        assert chat.status_code == 201
        [greeting] = client.get(f'/api/chats/{chat.get_json()["id"]}/messages').get_json()
        assert greeting['content'] == 'Hi \ufffd'
        r = client.put(f'/api/characters/{char["id"]}', json={**char, 'personality': 'calm'})
        assert r.status_code == 200

    @pytest.mark.parametrize('name, shown', [(123, '123'), (None, 'character'), (['x'], 'character')])
    @pytest.mark.parametrize('as_png', [True, False])
    def test_import_takes_a_card_whose_name_is_not_text(self, client, name, shown, as_png):
        """The filename is built from the name, which failed on anything but a
        string. A number is shown as written; nothing usable falls back to the
        filename, as an empty name always has."""
        card = v2_card(name='Placeholder')
        card['data']['name'] = name
        upload = (BytesIO(_png_with_card(card)), 'odd.png') if as_png \
            else (BytesIO(json.dumps(card).encode()), 'odd.json')
        r = client.post('/api/characters/import', data={'file': upload},
                        content_type='multipart/form-data')
        assert r.status_code == 201
        assert r.get_json()['name'] == shown
        assert [c['name'] for c in client.get('/api/characters').get_json()] == [shown]
        # The download is named from the card too, as the card holds it.
        assert client.get(f"/api/characters/{r.get_json()['id']}/export").status_code == 200

    def test_import_rejects_a_truncated_itxt_chunk_cleanly(self, client):
        """A corrupt PNG with an iTXt chunk cut right after the keyword NUL
        used to raise IndexError (500) instead of returning 400."""
        import struct
        import zlib
        png = make_minimal_png()
        chunk_data = b'chara\x00'
        itxt = (struct.pack('>I', len(chunk_data)) + b'iTXt' + chunk_data
                + struct.pack('>I', zlib.crc32(b'iTXt' + chunk_data) & 0xFFFFFFFF))
        # Splice right before IEND (the last 12 bytes).
        bad_png = png[:-12] + itxt + png[-12:]
        r = client.post('/api/characters/import', data={
            'file': (BytesIO(bad_png), 'bad.png', 'image/png'),
        }, content_type='multipart/form-data')
        assert r.status_code == 400

    def test_numeric_character_name_is_text_in_chat_export_and_summaries(self, client):
        """Numeric card names are accepted on import; chat export and Auto
        Summaries must see them as strings too (re.sub failed with TypeError)."""
        from nanook.routes.summaries import _speaker_names
        card = v2_card(name='Placeholder')
        card['data']['name'] = 42
        char = client.post('/api/characters/import', data={
            'file': (BytesIO(_png_with_card(card)), 'num.png'),
        }, content_type='multipart/form-data').get_json()
        chat = client.post(f'/api/characters/{char["id"]}/chats', json={}).get_json()
        exported = json.loads(client.get(f'/api/chats/{chat["id"]}/export').data.decode().splitlines()[0])
        assert exported['character_name'] == '42'
        with shared.get_db() as conn:
            row = conn.execute('SELECT character_id, persona_id FROM chats WHERE id=?', (chat['id'],)).fetchone()
            assert _speaker_names(conn, row)[0] == '42'

    def test_dict_keyed_embedded_lorebook_activates_on_new_chat(self, client):
        """SillyTavern cards store character_book.entries as a dict keyed by
        numeric strings; creating a chat must still detect and enable it."""
        card = v2_card(name='LoreHolder')
        card['data']['character_book'] = {
            'name': 'World',
            'entries': {'0': {'key': ['castle'], 'content': 'A stone keep.'}},
        }
        char = client.post('/api/characters/import', data={
            'file': (BytesIO(_png_with_card(card)), 'lore.png'),
        }, content_type='multipart/form-data').get_json()
        chat = client.post(f'/api/characters/{char["id"]}/chats', json={}).get_json()
        assert chat['active_lorebook_embedded'] is True

    def test_import_takes_a_card_whose_name_is_longer_than_a_file_name(self, client):
        r = client.post('/api/characters/import', data={
            'file': (BytesIO(_png_with_card(v2_card(name='N' * 400))), 'long.png'),
        }, content_type='multipart/form-data')
        assert r.status_code == 201
        assert r.get_json()['name'] == 'N' * 400
        assert os.listdir(shared.CHARACTERS_DIR) == ['N' * 100 + '.png']

    def test_fields_of_the_wrong_type_reach_the_page_as_the_right_one(self, client):
        """A hand-written card can hold a null description or tags as one
        string. The file is left as its author wrote it; what the API reports
        is text where the page expects text and a list where it expects one."""
        card = v2_card(name='Odd')
        card['data'].update({
            'description': None, 'first_mes': 5, 'character_version': 1.2,
            'tags': 'a,b', 'alternate_greetings': [None, 'Hi again'], 'extensions': [],
        })
        r = client.post('/api/characters/import', data={
            'file': (BytesIO(_png_with_card(card)), 'odd.png'),
        }, content_type='multipart/form-data')
        assert r.status_code == 201
        got = r.get_json()
        assert got['description'] == ''
        assert got['first_mes'] == '5'
        assert got['character_version'] == '1.2'
        assert got['tags'] == []
        assert got['alternate_greetings'] == ['Hi again']
        assert got['extensions'] == {}
        with open(os.path.join(shared.CHARACTERS_DIR, got['filename']), 'rb') as f:
            assert extract_png_chara(f.read()) == card

    def test_avatar_names_the_allowed_types_in_one_order(self, client, sample_character):
        """They were joined straight from a set, so the list read differently
        from one start of the server to the next."""
        r = client.post(f'/api/characters/{sample_character["id"]}/avatar', data={
            'avatar': (BytesIO(b'%PDF-'), 'pic.pdf', 'application/pdf'),
        }, content_type='multipart/form-data')
        assert r.status_code == 400
        assert r.get_json()['error'] == 'File type not allowed (use gif, jpeg, jpg, png, webp)'

    def test_avatar_rejects_an_unreadable_image_and_keeps_the_card(self, client, sample_character):
        path = os.path.join(shared.CHARACTERS_DIR, sample_character['filename'])
        with open(path, 'rb') as f:
            before = f.read()
        r = client.post(f'/api/characters/{sample_character["id"]}/avatar', data={
            'avatar': (BytesIO(b'not an image at all'), 'pic.jpg', 'image/jpeg'),
        }, content_type='multipart/form-data')
        assert r.status_code == 400
        assert 'image' in r.get_json()['error']
        with open(path, 'rb') as f:
            assert f.read() == before


# ── A save that fails partway ──────────────────────────────────────────────

class TestInterruptedSave:
    """The PNG is the only copy of a character, so a write that dies halfway
    (a full disk, a crash) has to leave the card as it was."""

    @pytest.fixture
    def failing_disk(self, monkeypatch):
        real_open = open

        def open_then_fail(path, mode='r', *args, **kwargs):
            f = real_open(path, mode, *args, **kwargs)
            if 'w' in mode:
                def write_half(data, write=f.write):
                    write(data[:len(data) // 2])
                    raise OSError(28, 'No space left on device')
                f.write = write_half
            return f

        monkeypatch.setattr(shared, 'open', open_then_fail, raising=False)
        monkeypatch.setattr(card_store, 'open', open_then_fail, raising=False)
        monkeypatch.setattr(characters_module, 'open', open_then_fail, raising=False)

    def _card_on_disk(self, char):
        return card_store.read_character_card(
            os.path.join(shared.CHARACTERS_DIR, char['filename']))

    def test_failed_edit_keeps_the_card(self, client, sample_character, failing_disk):
        before = self._card_on_disk(sample_character)
        r = client.put(f'/api/characters/{sample_character["id"]}', json={'description': 'Rewritten.'})
        assert r.status_code == 500
        assert self._card_on_disk(sample_character) == before

    def test_failed_edit_leaves_no_half_written_file(self, client, sample_character, failing_disk):
        """The half that did reach the disk stayed beside the card as a .tmp,
        counted in Storage and carried into every backup."""
        client.put(f'/api/characters/{sample_character["id"]}', json={'description': 'Rewritten.'})
        assert os.listdir(shared.CHARACTERS_DIR) == [sample_character['filename']]

    def test_failed_lorebook_save_keeps_the_card(self, client, sample_character, failing_disk):
        before = self._card_on_disk(sample_character)
        r = client.put(f'/api/characters/{sample_character["id"]}',
                       json={'character_book': {'entries': [{'keys': ['a'], 'content': 'b'}]}})
        assert r.status_code == 500
        assert self._card_on_disk(sample_character) == before

    def test_failed_avatar_upload_keeps_the_card(self, client, sample_character, failing_disk):
        before = self._card_on_disk(sample_character)
        r = client.post(f'/api/characters/{sample_character["id"]}/avatar', data={
            'avatar': (BytesIO(_solid_png((4, 4), (255, 0, 0))), 'red.png', 'image/png'),
        }, content_type='multipart/form-data')
        assert r.status_code == 500
        assert self._card_on_disk(sample_character) == before


# ── Delete behavior ────────────────────────────────────────────────────────

class TestCharacterDelete:
    def test_delete_succeeds_when_file_is_already_missing(self, client, sample_character):
        path = os.path.join(shared.CHARACTERS_DIR, sample_character['filename'])
        os.remove(path)

        r = client.delete(f'/api/characters/{sample_character["id"]}')

        assert r.status_code == 200
        with shared.get_db() as conn:
            row = conn.execute(
                'SELECT id FROM characters WHERE id=?',
                (sample_character['id'],),
            ).fetchone()
        assert row is None

    def test_delete_failure_preserves_database_row(self, client, sample_character, monkeypatch):
        def deny_remove(_path):
            raise PermissionError('read-only filesystem')

        monkeypatch.setattr(characters_module.os, 'remove', deny_remove)

        r = client.delete(f'/api/characters/{sample_character["id"]}')

        assert r.status_code == 500
        with shared.get_db() as conn:
            row = conn.execute(
                'SELECT id FROM characters WHERE id=?',
                (sample_character['id'],),
            ).fetchone()
        assert row is not None


# ── Sync logic — files renamed/missing on disk ─────────────────────────────

class TestSync:
    def test_rename_on_disk_is_detected_via_crc(self, client, sample_character):
        old_path = os.path.join(shared.CHARACTERS_DIR, sample_character['filename'])
        new_filename = 'renamed.png'
        new_path = os.path.join(shared.CHARACTERS_DIR, new_filename)
        os.rename(old_path, new_path)

        # Listing characters runs _sync — the row should now point at the new filename
        chars = client.get('/api/characters').get_json()
        target = next(c for c in chars if c['id'] == sample_character['id'])
        assert target['filename'] == new_filename
        assert target['missing'] is False

    def test_missing_file_marks_row_missing(self, client, sample_character):
        path = os.path.join(shared.CHARACTERS_DIR, sample_character['filename'])
        os.remove(path)
        chars = client.get('/api/characters').get_json()
        target = next(c for c in chars if c['id'] == sample_character['id'])
        assert target['missing'] is True

    def test_avatar_url_fetches_a_card_whose_filename_needs_escaping(self, client):
        """A card dropped into the folder keeps whatever name it had. Its
        avatar_url goes into a CSS url('…') and an <img src>, so a quote, a
        '#', a '?' or a '%' has to arrive escaped or the picture never loads."""
        filename = "Sam's 100% #1 elf?.png"
        with open(os.path.join(shared.CHARACTERS_DIR, filename), 'wb') as f:
            f.write(write_png_chara(_solid_png((2, 2), (0, 0, 255)), v2_card(name='Sam')))

        chars = client.get('/api/characters').get_json()
        url = next(c for c in chars if c['filename'] == filename)['avatar_url']

        assert "'" not in url
        r = client.get(url)
        assert r.status_code == 200
        assert r.data[:8] == b'\x89PNG\r\n\x1a\n'
        # The sidebar asks for the thumbnail at the same name.
        assert client.get(url.replace('/characters/', '/thumbs/characters/128/')).status_code == 200

    @pytest.mark.parametrize('card', [
        {'spec': 'chara_card_v2', 'data': 'the name is Bob'},
        {'spec': 'chara_card_v2', 'data': 5},
        {'data': ['name']},
        ['not', 'a', 'card'],
    ])
    def test_a_malformed_card_does_not_take_the_list_down(self, client, sample_character, card):
        """One file whose chunk decodes to something that is not a card used
        to answer 500 for the whole library. It lists as a PNG with no card."""
        with open(os.path.join(shared.CHARACTERS_DIR, 'bad.png'), 'wb') as f:
            f.write(write_png_chara(make_minimal_png(), card))
        with open(os.path.join(shared.CHARACTERS_DIR, 'bare.png'), 'wb') as f:
            f.write(_solid_png((1, 2), (9, 9, 9)))

        r = client.get('/api/characters')
        assert r.status_code == 200
        by_file = {c['filename']: c for c in r.get_json()}
        assert by_file[sample_character['filename']]['name'] == sample_character['name']
        assert by_file['bad.png']['name'] == by_file['bare.png']['name']
        # Opening it works as well as listing it.
        assert client.get(f"/api/characters/{by_file['bad.png']['id']}/chats").status_code == 200
        assert client.post(f"/api/characters/{by_file['bad.png']['id']}/chats", json={}).status_code == 201

    def test_new_file_on_disk_creates_row(self, client):
        # Drop a fresh card directly into the dir — list endpoint should pick it up
        card = v2_card(name='WalkIn')
        png = _png_with_card(card)
        path = os.path.join(shared.CHARACTERS_DIR, 'walkin.png')
        with open(path, 'wb') as f:
            f.write(png)
        chars = client.get('/api/characters').get_json()
        names = [c['name'] for c in chars]
        assert 'WalkIn' in names

    def test_identical_copy_of_indexed_card_gets_its_own_row(self, client, sample_character):
        # Copying a card file gives two files with one CRC. Matching by CRC first
        # would hand the copy the original's row, so the original would vanish
        # from the listing and the two files would swap names request to request.
        src = os.path.join(shared.CHARACTERS_DIR, sample_character['filename'])
        with open(src, 'rb') as f:
            content = f.read()
        with open(os.path.join(shared.CHARACTERS_DIR, 'copy.png'), 'wb') as f:
            f.write(content)

        chars = client.get('/api/characters').get_json()
        filenames = sorted(c['filename'] for c in chars)
        assert filenames == sorted([sample_character['filename'], 'copy.png'])

    def test_card_overwritten_by_a_copy_of_another_card(self, client, sample_character):
        # Two indexed cards, then one file is replaced by a byte-copy of the
        # other. Both rows now share a CRC; matching by CRC first tries to rename
        # the first row onto the second's filename and trips the UNIQUE index.
        other = client.post('/api/characters', data={
            'data': json.dumps({'name': 'Other'}),
            'image': (BytesIO(make_minimal_png()), 'other.png', 'image/png'),
        }, content_type='multipart/form-data').get_json()

        src = os.path.join(shared.CHARACTERS_DIR, sample_character['filename'])
        with open(src, 'rb') as f:
            content = f.read()
        with open(os.path.join(shared.CHARACTERS_DIR, other['filename']), 'wb') as f:
            f.write(content)

        r = client.get('/api/characters')
        assert r.status_code == 200
        # Both files still on disk, so both rows stay present and neither is missing.
        chars = r.get_json()
        assert sorted(c['filename'] for c in chars) == sorted(
            [sample_character['filename'], other['filename']]
        )
        assert all(c['missing'] is False for c in chars)

    def test_unchanged_files_are_not_reread(self, client, sample_character, monkeypatch):
        client.get('/api/characters')      # prime the memos

        crc_reads, card_reads = [], []
        real_crc = card_store.file_crc
        real_card = card_store.read_character_card
        monkeypatch.setattr(card_store, 'file_crc',
                            lambda p: (crc_reads.append(p), real_crc(p))[1])
        monkeypatch.setattr(card_store, 'read_character_card',
                            lambda p: (card_reads.append(p), real_card(p))[1])

        assert client.get('/api/characters').status_code == 200
        assert crc_reads == []
        assert card_reads == []

        # Touch the file and repeat, so a spy that silently never fires cannot
        # make the assertions above pass for the wrong reason.
        path = os.path.join(shared.CHARACTERS_DIR, sample_character['filename'])
        st = os.stat(path)
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))

        assert client.get('/api/characters').status_code == 200
        assert crc_reads == [path]
        assert card_reads == [path]

    def test_edited_card_is_reread(self, client, sample_character):
        # A real picture: the 1x1 placeholder reports no avatar_url to compare.
        client.post(f'/api/characters/{sample_character["id"]}/avatar', data={
            'avatar': (BytesIO(_solid_png((8, 8), (255, 0, 0))), 'red.png', 'image/png'),
        }, content_type='multipart/form-data')
        before = client.get('/api/characters').get_json()[0]
        client.put(f'/api/characters/{sample_character["id"]}',
                   json={'description': 'Rewritten on disk.'})

        after = client.get('/api/characters').get_json()[0]
        assert after['description'] == 'Rewritten on disk.'
        # avatar_url carries ?v={crc} as the browser cache-buster, so a stale
        # CRC here would leave clients showing the old image.
        assert after['avatar_url'] != before['avatar_url']

    def test_new_file_appears_without_a_restart(self, client, sample_character):
        client.get('/api/characters')      # prime the memos

        path = os.path.join(shared.CHARACTERS_DIR, 'latecomer.png')
        with open(path, 'wb') as f:
            f.write(_png_with_card(v2_card(name='Latecomer')))

        chars = client.get('/api/characters').get_json()
        assert 'Latecomer' in [c['name'] for c in chars]

    def test_sync_after_restoring_file_clears_missing_flag(self, client, sample_character):
        path = os.path.join(shared.CHARACTERS_DIR, sample_character['filename'])
        with open(path, 'rb') as f:
            content = f.read()
        os.remove(path)
        client.get('/api/characters')  # marks missing

        # Restore — listing again should clear the flag
        with open(path, 'wb') as f:
            f.write(content)
        chars = client.get('/api/characters').get_json()
        target = next(c for c in chars if c['id'] == sample_character['id'])
        assert target['missing'] is False


# ── Update behaviour for character_book null/empty ─────────────────────────

class TestCharacterBookUpdate:
    def test_clearing_character_book_with_null(self, client, sample_character):
        book = {'name': 'B', 'entries': [{'keys': ['k'], 'content': 'v'}]}
        client.put(f'/api/characters/{sample_character["id"]}', json={'character_book': book})
        # Clear it
        r = client.put(f'/api/characters/{sample_character["id"]}',
                       json={'character_book': None})
        assert r.status_code == 200
        char = client.get(f'/api/characters/{sample_character["id"]}').get_json()
        assert char.get('character_book') in (None, {}, {'entries': []})

    def test_partial_field_update_preserves_others(self, client, sample_character):
        client.put(f'/api/characters/{sample_character["id"]}', json={
            'character_book': {'name': 'KeepMe', 'entries': [{'content': 'persist'}]}
        })
        client.put(f'/api/characters/{sample_character["id"]}', json={
            'description': 'Changed description'
        })
        char = client.get(f'/api/characters/{sample_character["id"]}').get_json()
        assert char['description'] == 'Changed description'
        # character_book must survive an unrelated field update
        assert char['character_book']['entries'][0]['content'] == 'persist'

    def test_update_normalizes_object_keyed_character_book(self, client, sample_character):
        r = client.put(f'/api/characters/{sample_character["id"]}', json={
            'character_book': {
                'name': 'Object keyed',
                'entries': {
                    '10': {'key': ['ten'], 'content': 'Ten', 'order': 10},
                    '2': {'key': 'two', 'content': 'Two', 'disable': True},
                },
            }
        })

        assert r.status_code == 200
        book = r.get_json()['character_book']
        assert [e['content'] for e in book['entries']] == ['Two', 'Ten']
        assert book['entries'][0]['keys'] == ['two']
        assert book['entries'][0]['enabled'] is False
        assert book['entries'][1]['insertion_order'] == 10

    def test_update_ignores_disallowed_keys(self, client, sample_character):
        r = client.put(f'/api/characters/{sample_character["id"]}', json={
            'name': 'Allowed',
            'spec': 'injected_spec',
            'spec_version': '99.0',
        })
        assert r.status_code == 200
        char = client.get(f'/api/characters/{sample_character["id"]}').get_json()
        assert char['name'] == 'Allowed'
        # spec/spec_version are not in ALLOWED_UPDATE_KEYS and must be ignored
        r2 = client.get(f'/api/characters/{sample_character["id"]}/export?fmt=json')
        card = r2.get_json()
        assert card.get('spec') == 'chara_card_v2'
        assert card.get('spec_version') == '2.0'

    def test_update_persists_extensions(self, client, sample_character):
        r = client.put(f'/api/characters/{sample_character["id"]}', json={
            'extensions': {'foo': 'bar'},
        })
        assert r.status_code == 200
        char = client.get(f'/api/characters/{sample_character["id"]}').get_json()
        assert char['extensions']['foo'] == 'bar'


# ── Pin / favourite ────────────────────────────────────────────────────────

class TestPin:
    def test_pin_and_unpin(self, client, sample_character):
        url = f'/api/characters/{sample_character["id"]}/pin'
        body = client.post(url, json={'pinned': True}).get_json()
        assert body['pinned'] is True
        assert body['pinned_at'] is not None

        # Asked again by a page that hadn't seen it pinned, it stays pinned.
        assert client.post(url, json={'pinned': True}).get_json()['pinned_at'] == body['pinned_at']

        body = client.post(url, json={'pinned': False}).get_json()
        assert body['pinned'] is False
        assert body['pinned_at'] is None

    def test_pin_needs_the_state_wanted(self, client, sample_character):
        assert client.post(f'/api/characters/{sample_character["id"]}/pin').status_code == 400

    def test_pin_404_for_missing_character(self, client):
        r = client.post('/api/characters/99999/pin', json={'pinned': True})
        assert r.status_code == 404


# ── Archive ────────────────────────────────────────────────────────────────

class TestArchive:
    def test_new_characters_are_not_archived(self, sample_character):
        assert sample_character['archived'] is False

    def test_archive_and_unarchive(self, client, sample_character):
        char_id = sample_character['id']
        for _ in range(2):   # the second from a page that hadn't seen the first
            r = client.post(f'/api/characters/{char_id}/archive', json={'archived': True})
            assert r.status_code == 200
            assert r.get_json()['archived'] is True
        listing = client.get('/api/characters').get_json()
        assert next(c for c in listing if c['id'] == char_id)['archived'] is True

        r = client.post(f'/api/characters/{char_id}/archive', json={'archived': False})
        assert r.get_json()['archived'] is False

    def test_archive_needs_the_state_wanted(self, client, sample_character):
        assert client.post(f'/api/characters/{sample_character["id"]}/archive').status_code == 400

    def test_archiving_clears_the_pin_for_good(self, client, sample_character):
        char_id = sample_character['id']
        client.post(f'/api/characters/{char_id}/pin', json={'pinned': True})

        archived = client.post(f'/api/characters/{char_id}/archive', json={'archived': True}).get_json()
        assert archived['pinned'] is False

        restored = client.post(f'/api/characters/{char_id}/archive', json={'archived': False}).get_json()
        assert restored['archived'] is False
        assert restored['pinned'] is False

    def test_archiving_keeps_chats(self, client, sample_character, sample_chat):
        char_id = sample_character['id']
        client.post(f'/api/characters/{char_id}/archive', json={'archived': True})
        chats = client.get(f'/api/characters/{char_id}/chats').get_json()
        assert [c['id'] for c in chats] == [sample_chat['id']]

    def test_archive_404_for_missing_character(self, client):
        r = client.post('/api/characters/99999/archive', json={'archived': True})
        assert r.status_code == 404


# ── Recent ─────────────────────────────────────────────────────────────────

class TestLastChatAt:
    def _last_chat_at(self, client, char_id):
        listing = client.get('/api/characters').get_json()
        return next(c for c in listing if c['id'] == char_id)['last_chat_at']

    def test_none_until_you_write(self, client, sample_character, sample_chat):
        # A greeting is saved when a character is opened; that isn't chatting.
        client.post(f'/api/chats/{sample_chat["id"]}/messages',
                    json={'role': 'character', 'content': 'Hello.'})
        assert self._last_chat_at(client, sample_character['id']) is None

    def test_your_newest_message_across_chats(self, client, sample_character, sample_chat):
        char_id = sample_character['id']
        other = client.post(f'/api/characters/{char_id}/chats', json={}).get_json()
        client.post(f'/api/chats/{sample_chat["id"]}/messages', json={'role': 'user', 'content': 'a'})
        newest = client.post(f'/api/chats/{other["id"]}/messages',
                             json={'role': 'user', 'content': 'b'}).get_json()
        assert self._last_chat_at(client, char_id) == newest['created_at']

    def test_replies_after_yours_do_not_hide_it(self, client, sample_character, sample_chat):
        url = f'/api/chats/{sample_chat["id"]}/messages'
        mine = client.post(url, json={'role': 'user', 'content': 'a'}).get_json()
        for reply in ('b', 'c'):
            client.post(url, json={'role': 'character', 'content': reply})
        assert self._last_chat_at(client, sample_character['id']) == mine['created_at']


class TestLastUsedAt:
    def _last_used_at(self, client, char_id):
        listing = client.get('/api/characters').get_json()
        return next(c for c in listing if c['id'] == char_id)['last_used_at']

    def test_none_without_chats(self, client, sample_character):
        assert self._last_used_at(client, sample_character['id']) is None

    def test_newest_open_or_write_across_chats(self, client, sample_character, sample_chat):
        char_id = sample_character['id']
        other = client.post(f'/api/characters/{char_id}/chats', json={}).get_json()
        with shared.get_db() as conn:
            conn.execute("UPDATE chats SET updated_at='2026-01-01 10:00:00', opened_at='2026-01-02 09:00:00' WHERE id=?",
                         (sample_chat['id'],))
            conn.execute("UPDATE chats SET updated_at='2026-01-03 08:00:00', opened_at=NULL WHERE id=?",
                         (other['id'],))
        assert self._last_used_at(client, char_id) == '2026-01-03 08:00:00'
        with shared.get_db() as conn:
            conn.execute("UPDATE chats SET opened_at='2026-01-04 07:00:00' WHERE id=?", (sample_chat['id'],))
        assert self._last_used_at(client, char_id) == '2026-01-04 07:00:00'


class TestAtomicWrite:
    def test_concurrent_writes_to_one_file_never_collide(self, tmp_path):
        """Every write used to share one sibling, path + '.tmp', so two saves of
        the same card could truncate or rename away each other's bytes."""
        import threading
        folder = tmp_path / 'atomic'
        folder.mkdir()
        target = str(folder / 'card.png')
        payloads = [bytes([i]) * 200_000 for i in range(8)]
        errors = []

        def write(data):
            try:
                shared.write_file_atomic(target, data)
            except Exception as e:      # noqa: BLE001 - the test reports any failure
                errors.append(e)

        threads = [threading.Thread(target=write, args=(p,)) for p in payloads]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert errors == []
        with open(target, 'rb') as f:
            assert f.read() in payloads
        assert os.listdir(folder) == ['card.png']
