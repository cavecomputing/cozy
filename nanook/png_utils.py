"""PNG Character Card utilities: read and write the tEXt chunks that hold a card.

'chara' holds the V2 card, the one Nanook reads. A card made by another app can
also carry a V3 copy in 'ccv3', which apps that know V3 read first.
"""

import json
import base64
import hashlib
import struct
import zlib

# Chunks that define the rendered image. Everything else (tEXt/iTXt/zTXt, time
# stamps, colour-management hints) can change without changing a single pixel.
PIXEL_CHUNKS = frozenset((
    b'IHDR', b'PLTE', b'tRNS', b'IDAT',
    b'acTL', b'fcTL', b'fdAT',   # APNG animation frames
))


def make_minimal_png() -> bytes:
    """Return a minimal valid 1x1 black RGB PNG (used when no avatar exists)."""
    def _chunk(ctype: bytes, data: bytes) -> bytes:
        c = ctype + data
        return struct.pack('>I', len(data)) + c + struct.pack('>I', zlib.crc32(c) & 0xFFFFFFFF)

    sig  = b'\x89PNG\r\n\x1a\n'
    ihdr = _chunk(b'IHDR', struct.pack('>IIBBBBB', 1, 1, 8, 2, 0, 0, 0))
    # 1-row scanline: filter byte (0 = None) + R G B
    idat = _chunk(b'IDAT', zlib.compress(b'\x00\x00\x00\x00'))
    iend = _chunk(b'IEND', b'')
    return sig + ihdr + idat + iend


def _card_chunk(keyword: bytes, card: dict) -> bytes:
    """A tEXt chunk holding the card as base64 JSON, the format readers like
    SillyTavern expect."""
    json_str = json.dumps(card, ensure_ascii=False)
    raw_data = keyword + b'\x00' + base64.b64encode(json_str.encode('utf-8'))
    crc_val  = struct.pack('>I', zlib.crc32(b'tEXt' + raw_data) & 0xFFFFFFFF)
    return struct.pack('>I', len(raw_data)) + b'tEXt' + raw_data + crc_val


def write_png_chara(png_bytes: bytes, card: dict, v3_card: dict = None) -> bytes:
    """
    Put a card in a PNG byte string, with its V3 copy when it has one. Any
    card chunk (tEXt or iTXt) already there goes, a V3 copy included: one left
    behind would show other apps the text of the card before this.
    """
    if png_bytes[:8] != b'\x89PNG\r\n\x1a\n':
        raise ValueError('Not a valid PNG')

    card_chunks = _card_chunk(b'chara', card)
    if v3_card:
        card_chunks += _card_chunk(b'ccv3', v3_card)

    out = bytearray(png_bytes[:8])   # PNG signature
    pos = 8
    while pos < len(png_bytes) - 8:
        try:
            clen  = struct.unpack('>I', png_bytes[pos:pos + 4])[0]
            ctype = png_bytes[pos + 4:pos + 8]
        except struct.error:
            break

        # Skip any existing card chunk so we don't duplicate. iTXt counts
        # too: extract_png_chara() returns the first one in the file, so an
        # old iTXt card left ahead of ours would shadow every edit.
        if ctype in (b'tEXt', b'iTXt'):
            chunk_data = png_bytes[pos + 8:pos + 8 + clen]
            try:
                nul = chunk_data.index(b'\x00')
                if chunk_data[:nul].decode('latin-1').lower() in ('chara', 'ccv3'):
                    pos += 12 + clen
                    continue
            except (ValueError, UnicodeDecodeError):
                pass

        # Insert our chunks immediately before IEND
        if ctype == b'IEND':
            out += card_chunks

        out += png_bytes[pos:pos + 12 + clen]
        pos += 12 + clen
        if ctype == b'IEND':
            break

    return bytes(out)


def parse_card(text):
    """
    Parse a card's JSON. An emoji cut in half by the tool that made the card is
    half a character, which neither the database nor a PNG's UTF-8 can hold, so
    a chat could not be started with its greeting. The half becomes a "\ufffd".
    """
    whole = json.dumps(json.loads(text), ensure_ascii=False)
    return json.loads(whole.encode('utf-16', 'surrogatepass').decode('utf-16', 'replace'))


def _decode_card(b64_text: str) -> dict:
    """
    Decode a card chunk's base64 JSON. Raises ValueError unless it is a
    card: an object whose `data`, when it has one, is an object too. Every
    reader indexes into both, so anything else has to count as no card.
    """
    padded = b64_text.rstrip('=')
    padded += '=' * (-len(padded) % 4)
    card = parse_card(base64.b64decode(padded))
    if not isinstance(card, dict) or not isinstance(card.get('data', card), dict):
        raise ValueError('not a character card')
    return card


def extract_png_chara(file_bytes: bytes, keyword: str = 'chara'):
    """
    Pull card JSON out of a PNG's tEXt or iTXt chunk named *keyword*: the V2
    card in 'chara', or its V3 copy in 'ccv3'.
    Returns a parsed dict, or None if nothing found.
    """
    if file_bytes[:8] != b'\x89PNG\r\n\x1a\n':
        return None

    pos = 8
    while pos < len(file_bytes) - 12:
        try:
            chunk_len  = struct.unpack('>I', file_bytes[pos:pos + 4])[0]
            chunk_type = file_bytes[pos + 4:pos + 8].decode('ascii', errors='replace')
            chunk_data = file_bytes[pos + 8:pos + 8 + chunk_len]
        except (struct.error, UnicodeDecodeError):
            break

        if chunk_type == 'tEXt':
            try:
                nul  = chunk_data.index(b'\x00')
                key  = chunk_data[:nul].decode('latin-1')
                val  = chunk_data[nul + 1:].decode('latin-1')
                if key.lower() == keyword:          # case-insensitive: older TavernAI used "Chara"
                    return _decode_card(val)
            except ValueError:
                pass

        elif chunk_type == 'iTXt':
            try:
                nul  = chunk_data.index(b'\x00')
                key  = chunk_data[:nul].decode('utf-8')
                rest = chunk_data[nul + 1:]
                comp_flag   = rest[0]
                rest        = rest[2:]                          # skip flag + method
                nul2        = rest.index(b'\x00')
                rest        = rest[nul2 + 1:]                  # skip language tag
                nul3        = rest.index(b'\x00')
                val_bytes   = rest[nul3 + 1:]
                if comp_flag:
                    val_bytes = zlib.decompress(val_bytes)
                val = val_bytes.decode('utf-8')
                if key.lower() == keyword:          # case-insensitive match
                    return _decode_card(val)
            except (ValueError, IndexError, zlib.error):
                pass

        pos += 12 + chunk_len
        if chunk_type == 'IEND':
            break

    return None


def png_pixel_key(file_bytes: bytes):
    """
    Return a 16-hex-char key identifying a PNG's *image content* only.

    Hashes just the chunks that define the rendered pixels (see PIXEL_CHUNKS),
    so embedding or editing a 'chara' tEXt chunk leaves the key unchanged.
    That matters because a character card's CRC changes on every text edit
    while its artwork does not — keying derived images on this instead means
    editing a card's description doesn't orphan its thumbnails.

    Returns None if *file_bytes* is not a walkable PNG; callers fall back to a
    stat-based key for other formats.
    """
    if file_bytes[:8] != b'\x89PNG\r\n\x1a\n':
        return None

    digest = hashlib.blake2b(digest_size=8)
    pos = 8
    saw_ihdr = False
    while pos + 8 <= len(file_bytes):
        try:
            chunk_len = struct.unpack('>I', file_bytes[pos:pos + 4])[0]
        except struct.error:
            return None
        chunk_type = file_bytes[pos + 4:pos + 8]
        end = pos + 8 + chunk_len
        if end + 4 > len(file_bytes):
            return None                      # truncated mid-chunk
        if chunk_type in PIXEL_CHUNKS:
            saw_ihdr = saw_ihdr or chunk_type == b'IHDR'
            # Length and type are implied by the payload's position in the
            # stream, but hashing them keeps chunk boundaries unambiguous.
            digest.update(chunk_type)
            digest.update(file_bytes[pos + 8:end])
        pos = end + 4                        # skip the chunk's trailing CRC
        if chunk_type == b'IEND':
            break

    return digest.hexdigest() if saw_ihdr else None
