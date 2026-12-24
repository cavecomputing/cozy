"""Character card file helpers shared by route modules."""

import io
import os
import zlib
from copy import deepcopy

from PIL import Image

from nanook import shared
from nanook.shared import write_file_atomic
from nanook.png_utils import extract_png_chara, write_png_chara

Image.MAX_IMAGE_PIXELS = shared.MAX_IMAGE_PIXELS

CARD_DATA_DEFAULTS = {
    'name': 'Unnamed',
    'description': '',
    'personality': '',
    'scenario': '',
    'first_mes': '',
    'mes_example': '',
    'creator_notes': '',
    'system_prompt': '',
    'post_history_instructions': '',
    'alternate_greetings': [],
    'character_book': None,
    'tags': [],
    'creator': '',
    'character_version': '',
    'extensions': {},
}


def bytes_crc(data):
    """Compute CRC32 of raw bytes, returned as an 8-character hex string."""
    return format(zlib.crc32(data) & 0xFFFFFFFF, '08x')


def file_crc(path):
    """Compute CRC32 of a file, returned as an 8-character hex string."""
    with open(path, 'rb') as f:
        return bytes_crc(f.read())


def read_character_card(path):
    """Parse embedded card data from a PNG file. Returns dict or None."""
    try:
        with open(path, 'rb') as f:
            return extract_png_chara(f.read())
    except OSError:
        return None


# Both of the above pull an entire card off disk — often more than a megabyte —
# and the list endpoint used to do it twice per card on every single request.
# path -> ((mtime_ns, size), value). Keyed by path rather than by stat so a
# changed file replaces its own entry instead of leaving one behind per edit.
_crc_memo = {}
_card_memo = {}


def _memoized(memo, path, compute):
    """Return compute(path), reused while the file's mtime and size are unchanged.

    The stat happens on every call, so a new or modified file is never served a
    stale value: only a file whose mtime *and* size both still match skips the
    read. No lock — dict get/set are atomic under the GIL, and two threads
    racing a miss compute the same value.
    """
    try:
        st = os.stat(path)
    except OSError:
        return None
    stamp = (st.st_mtime_ns, st.st_size)
    hit = memo.get(path)
    if hit is not None and hit[0] == stamp:
        return hit[1]
    value = compute(path)
    # Caching a None result is deliberate: a PNG carrying no card chunk should
    # not be re-read on every request either.
    memo[path] = (stamp, value)
    return value


def file_crc_cached(path):
    """CRC32 of *path* as hex, or None if it cannot be stat'd."""
    return _memoized(_crc_memo, path, file_crc)


_placeholder_memo = {}


def _is_placeholder_png(path):
    """True for make_minimal_png()'s 1x1 stand-in rather than real artwork."""
    try:
        with open(path, 'rb') as f:
            head = f.read(24)
    except OSError:
        return False
    # IHDR opens every PNG, and its first two fields are width and height.
    return head[12:16] == b'IHDR' and head[16:24] == bytes([0, 0, 0, 1, 0, 0, 0, 1])


def has_placeholder_image(path):
    """Whether the card at *path* was saved without a picture of its own.

    A card needs a PNG to carry its data, so one created or imported without an
    image lives in the 1x1 placeholder; the UI draws initials for it instead.
    """
    return bool(_memoized(_placeholder_memo, path, _is_placeholder_png))


def read_character_card_cached(path):
    """Parsed card data for *path*, or None.

    The returned dict is SHARED between callers. Treat it as read-only: any
    path that mutates a card before writing it back (update_character does)
    must call read_character_card() instead, or it will poison the cache.
    """
    return _memoized(_card_memo, path, read_character_card)


def get_character_card(conn, char_id):
    """Return (row, full_card_dict) for *char_id*, or (None, None) if absent/missing.

    Uses the read-only cached reader; callers that mutate the card before
    writing it back must call read_character_card() directly.
    """
    row = conn.execute('SELECT * FROM characters WHERE id=?', (char_id,)).fetchone()
    if not row or row['missing']:
        return None, None
    path = os.path.join(shared.CHARACTERS_DIR, row['filename'])
    return row, read_character_card_cached(path)


def get_character_card_data(conn, char_id):
    """Return the character card's inner `data` dict, or `{}` if absent/missing."""
    _, card = get_character_card(conn, char_id)
    return card.get('data', card) if card else {}


def character_name(conn, char_id, fallback='Character'):
    """Return a character's display name as text, coercing numeric names."""
    data = get_character_card_data(conn, char_id)
    return _typed_like(data.get('name'), '') or fallback


def normalize_to_v2(card_data):
    """Normalize V1/V2/flat card data into a proper V2 card dict."""
    if isinstance(card_data, dict) and card_data.get('spec') == 'chara_card_v2':
        return card_data
    data = card_data.get('data', card_data)
    return {
        'spec': 'chara_card_v2',
        'spec_version': '2.0',
        'data': card_data_fields(data),
    }


def safe_int(value, default):
    try:
        return int(value) if value is not None and value != '' else default
    except (TypeError, ValueError):
        return default


def coerce_keys(value):
    if value is None:
        return []
    if isinstance(value, str):
        return [k.strip() for k in value.split(',') if k.strip()]
    if isinstance(value, list):
        return [str(k) for k in value if k is not None and str(k) != '']
    return []


def _book_entries_as_list(entries):
    if isinstance(entries, dict):
        try:
            keys = sorted(entries.keys(), key=lambda k: int(k))
        except (TypeError, ValueError):
            keys = list(entries.keys())
        entries = [entries[k] for k in keys]
    if not isinstance(entries, list):
        return []

    out = []
    for raw_entry in entries:
        if not isinstance(raw_entry, dict):
            continue
        entry = deepcopy(raw_entry)
        entry['keys'] = coerce_keys(
            raw_entry.get('keys') if 'keys' in raw_entry else raw_entry.get('key')
        )
        entry['secondary_keys'] = coerce_keys(
            raw_entry.get('secondary_keys') if 'secondary_keys' in raw_entry else raw_entry.get('keysecondary')
        )
        if 'enabled' in raw_entry:
            entry['enabled'] = bool(raw_entry['enabled'])
        elif 'disable' in raw_entry:
            entry['enabled'] = not bool(raw_entry['disable'])
        else:
            entry.setdefault('enabled', True)
        if 'insertion_order' not in raw_entry and 'order' in raw_entry:
            entry['insertion_order'] = safe_int(raw_entry.get('order'), 100)
        else:
            entry['insertion_order'] = safe_int(raw_entry.get('insertion_order'), 100)
        if not isinstance(entry.get('extensions'), dict):
            entry['extensions'] = {}
        out.append(entry)
    return out


def normalize_character_book(raw_book):
    """Return a UI/editor-friendly V2 character_book dict.

    Imported cards sometimes carry SillyTavern world-info style entries as an
    object keyed by numeric strings, while Nanook's editor and prompt resolver
    expect a list. Preserve unknown fields, but normalize the common entry
    aliases so embedded books behave like standalone lorebooks.
    """
    if not isinstance(raw_book, dict):
        return None
    book = deepcopy(raw_book)
    book.setdefault('name', '')
    book.setdefault('description', '')
    book['scan_depth'] = safe_int(book.get('scan_depth'), 20)
    book['max_entries'] = safe_int(book.get('max_entries'), 20)
    book['recursive_scanning'] = bool(book.get('recursive_scanning', False))
    if not isinstance(book.get('extensions'), dict):
        book['extensions'] = {}
    book['entries'] = _book_entries_as_list(book.get('entries'))
    return book


def _typed_like(value, default):
    """Return *value* as the kind of thing *default* is.

    Cards are written by other tools and by hand, so a field can hold the
    wrong type: a null description, a version typed as the number 1.2, tags as
    one string. The page expects text to be text and lists to be lists.
    """
    if isinstance(default, str):
        if isinstance(value, str):
            return value
        # A bare number is still a name or a version worth showing.
        is_number = isinstance(value, (int, float)) and not isinstance(value, bool)
        return str(value) if is_number else ''
    if isinstance(default, list):
        return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []
    if isinstance(default, dict):
        return value if isinstance(value, dict) else {}
    return value


def card_data_fields(card_data):
    """Return API-facing character data fields with V2 defaults applied."""
    data = card_data.get('data', card_data) if isinstance(card_data, dict) else {}
    fields = {
        key: _typed_like(data[key], default) if key in data else deepcopy(default)
        for key, default in CARD_DATA_DEFAULTS.items()
    }
    fields['character_book'] = normalize_character_book(fields.get('character_book'))
    return fields



def ensure_png(image_bytes):
    """Convert any supported image format to PNG bytes.

    Raises ValueError when Pillow cannot read *image_bytes* as an image.
    """
    if image_bytes[:8] == b'\x89PNG\r\n\x1a\n':
        return image_bytes
    buf = io.BytesIO()
    try:
        Image.open(io.BytesIO(image_bytes)).save(buf, format='PNG')
    except (OSError, Image.DecompressionBombError) as e:
        raise ValueError('not a readable image') from e
    return buf.getvalue()


def _updated_v3_copy(v3_card, data, edited):
    """The V3 copy of a card with the text of its V2 *data*.

    Every field the two formats share is set, not only the *edited* ones, so
    that a copy left behind by an earlier edit is put right too. The fields only
    V3 has stay as they are, and so do extensions, which hold other apps' data.
    """
    v3_data = dict(v3_card.get('data', v3_card))
    old_book = v3_data.get('character_book')
    v3_data.update({key: data[key] for key in CARD_DATA_DEFAULTS
                    if key in data and (key != 'extensions' or key in edited)})
    if isinstance(data.get('character_book'), dict):
        # V3 wants use_regex on every entry. A V2 book may lack it, and then
        # the entry with the same keys in the old copy says what it was.
        old_entries = _book_entries_as_list(old_book.get('entries')) if isinstance(old_book, dict) else []
        regex_keys = [entry['keys'] for entry in old_entries if entry.get('use_regex') is True]
        entries = _book_entries_as_list(data['character_book'].get('entries'))
        for entry in entries:
            entry.setdefault('use_regex', entry['keys'] in regex_keys)
        v3_data['character_book'] = {**data['character_book'], 'entries': entries}
    elif 'character_book' in data:
        del v3_data['character_book']  # V3 leaves it out where V2 may hold a null.
    return {'spec': 'chara_card_v3', 'spec_version': v3_card.get('spec_version', '3.0'), 'data': v3_data}


def update_character_card(conn, row, fields):
    """Set *fields* on the card of the character *row*, and return the card."""
    path = os.path.join(shared.CHARACTERS_DIR, row['filename'])
    with open(path, 'rb') as f:
        png_bytes = f.read()
    existing_card = extract_png_chara(png_bytes) or {'data': {}}
    card = {
        'spec': 'chara_card_v2',
        'spec_version': '2.0',
        'data': {**existing_card.get('data', existing_card), **fields},
    }
    v3_card = extract_png_chara(png_bytes, 'ccv3')
    png_bytes = write_png_chara(png_bytes, card, v3_card and _updated_v3_copy(v3_card, card['data'], fields))
    write_file_atomic(path, png_bytes)
    conn.execute('UPDATE characters SET crc=? WHERE id=?', (bytes_crc(png_bytes), row['id']))
    return card
