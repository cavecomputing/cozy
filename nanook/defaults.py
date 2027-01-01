"""Content Nanook ships with: the two seeders that put bundled content into a
data directory, and what turns a prompt from before the fixed layout into one.

Characters hand their content over once, tracked by a ``*_seeded`` flag that
is never reset. Prompts are the exception and are
restored on every start, which makes nanook/bundled/prompts/ — not the database —
the source of truth for which presets exist.
"""

import json
import logging
import os
import re

from nanook import shared
from nanook.shared import get_db

log = logging.getLogger('nanook')


# ── Templates into plain text ───────────────────────────────────────────────
# Nanook places the card, the persona, the lorebook and the memory itself now
# (the layout is in static/js/context-analysis.js), and a prompt is two boxes
# of plain text. A template gives up what it used to place and keeps its words.

# {{#name}}…{{/name}}: a part that was sent only when it had something to say.
_SECTION = re.compile(r'\{\{#(\w+)\}\}(.*?)\{\{/\1\}\}', re.S)
_PLACEHOLDER = re.compile(
    r'\{\{(?:description|personality|scenario|persona|mesExamples|lorebook|author_note'
    r'|summary|system_prompt|post_history_instructions|user_message)\}\}', re.I)
_HEADING = re.compile(r'^[ \t]*\[[^\]\n]*\][ \t]*$', re.M)
_EMPTY_TAG = re.compile(r'<([A-Za-z][\w.:-]*)(?:\s[^<>]*)?>\s*</\1\s*>')
# The headings the stock templates opened on, where a wrapper tag sits now.
_STOCK_HEADING = re.compile(r'\A\[(?:System|Post-History) Instructions\][ \t]*\n', re.I)


def _section_words(match):
    """A section without its placeholder, or nothing when only a heading is left."""
    body = _PLACEHOLDER.sub('', match.group(2))
    return body if _HEADING.sub('', body).strip() else ''


def _plain_text(template, wrapper):
    """Strip legacy template placeholders, headings and wrapper tags from one box."""
    text = _SECTION.sub(_section_words, template)
    text = _PLACEHOLDER.sub('', text)
    while True:
        text, emptied = _EMPTY_TAG.subn('', text)
        if not emptied:
            break
    text = re.sub(rf'</?{wrapper}(?:\s[^<>]*)?>', '', text).strip()
    text = _STOCK_HEADING.sub('', text)
    return re.sub(r'\n(?:[ \t]*\n){2,}', '\n\n', text).strip()


def plain_prompt(content, post_history):
    """Turn a legacy prompt's two templates into plain System and Post-History text.

    Text that is already plain comes back as it is.
    """
    return (
        _plain_text(content, 'system_instructions'),
        _plain_text(post_history, 'post_history_instructions'),
    )


def seed_default_characters():
    """Copy the bundled character cards into CHARACTERS_DIR on a fresh install.

    Runs at most once per data directory: the `default_characters_seeded`
    setting is flipped to '1' afterwards whether or not anything was copied, so
    a character the user later deletes stays deleted across restarts. The copies
    are ordinary cards on disk from then on — `_sync_characters` indexes them on
    the next `/api/characters` request, and nothing marks them as special.
    """
    with get_db() as conn:
        row = conn.execute(
            "SELECT value FROM settings WHERE key='default_characters_seeded'"
        ).fetchone()
        if row is None or row['value'] != '0':
            return

        seeded = []
        if os.path.isdir(shared.BUNDLED_CHARACTERS_DIR):
            os.makedirs(shared.CHARACTERS_DIR, exist_ok=True)
            for filename in sorted(os.listdir(shared.BUNDLED_CHARACTERS_DIR)):
                if not filename.lower().endswith('.png') or filename.startswith('.'):
                    continue
                source = os.path.join(shared.BUNDLED_CHARACTERS_DIR, filename)
                target = os.path.join(shared.CHARACTERS_DIR, filename)
                if not os.path.isfile(source) or os.path.exists(target):
                    continue
                try:
                    # Copied whole or not at all: a copy cut short used to stay
                    # behind, and the exists() check above skipped it forever.
                    with open(source, 'rb') as f:
                        shared.write_file_atomic(target, f.read())
                except OSError:
                    # A default character is a nicety, not a reason to refuse to
                    # start. Log it and leave the flag unset so a later run retries.
                    log.exception('Could not seed bundled character %s', filename)
                    return
                seeded.append(filename[:-len('.png')])
        if seeded:
            log.info('Added the bundled characters: %s', ', '.join(seeded))

        conn.execute(
            "UPDATE settings SET value='1' WHERE key='default_characters_seeded'"
        )


# "NanoBear" and "NanoBear v4.0": the standard house prompt. Any other word
# after NanoBear ("NanoBear Story v4.0") makes a variant, never the default,
# however it sorts or whatever version it carries.
STANDARD_NANOBEAR_RE = re.compile(r'^NanoBear(?: v\d+\.\d+)?$')


# "NanoBear v4.0" is NanoBear at version 4.0: a name may end in " v" and a
# version, <major>.<minor> in digits. Mirrored in static/js/preset-match.js,
# which reads the picker's pill and /prompt's newest edition off it the same way.
VERSIONED_NAME_RE = re.compile(r'^(.+?) v(\d+\.\d+)$')


# Which layout a preset is sent in (static/js/context-analysis.js).
PROMPT_TYPES = ('roleplay', 'story')


def preset_name(filename):
    """The name a preset file gives its preset: the filename minus .json, version included."""
    return re.sub(r'\.json$', '', filename, flags=re.IGNORECASE).strip()


def version_key(name):
    """Order two preset names by their version: "v2.10" above "v2.2", none below both.

    The two halves compare as integers rather than as text, which is what keeps
    "NanoBear v10.0" from sorting below "NanoBear v2.1".
    """
    match = VERSIONED_NAME_RE.match(name)
    if not match:
        return (-1, 0)
    major, minor = match.group(2).split('.')
    return (int(major), int(minor))


def seed_default_prompts():
    """Restore every bundled prompt preset missing from system_prompts, each start.

    This is the one seeder that keeps no bookkeeping and is **deliberately not
    once-only**: the directory is the source of truth, so a preset the user
    deletes is back the next time Nanook starts. Removing one for good means
    deleting its file — or, under Docker, rebuilding without it. That is the
    trade for the folder being the whole interface: drop a JSON file in and it
    appears on the next start, on new and existing installs alike.

    A preset's name is its *filename* minus .json, version included, as in
    "NanoBear v4.0.json", the same as for an imported file. So a revision
    ships as a new file, "NanoBear v4.1.json", with the old one deleted: an
    install holding NanoBear v4.0 gains v4.1 beside it and the older row is
    left exactly as it is.

    A name already present is skipped, never overwritten, so edits to a
    bundled preset survive a restart, and editing a file without renaming it
    reaches nobody who already has it. Renaming a bundled preset in Nanook does
    not stick: the original name is missing again, and it comes back beside it.

    On a fresh install the *standard NanoBear* carrying the greatest version
    also becomes the active prompt, which is how a new house version takes over
    without a constant to maintain. A variant such as "NanoBear Story" never wins, whatever
    version it carries, and with no standard name in the bundle the default
    falls back to the last preset seeded.
    """
    if not os.path.isdir(shared.BUNDLED_PROMPTS_DIR):
        return

    with get_db() as conn:
        existing = {r['name'] for r in conn.execute('SELECT name FROM system_prompts').fetchall()}
        # No prompts of the user's own means a fresh install, where the bundle
        # also decides which preset starts out active.
        fresh_install = not existing
        last_id = None
        best_nanobear = None  # (version_key, id) of the greatest standard name

        for filename in sorted(os.listdir(shared.BUNDLED_PROMPTS_DIR)):
            if not filename.lower().endswith('.json') or filename.startswith('.'):
                continue
            name = preset_name(filename)
            if name in existing:
                continue
            source = os.path.join(shared.BUNDLED_PROMPTS_DIR, filename)
            try:
                with open(source, encoding='utf-8') as handle:
                    preset = json.load(handle)
                content = preset['content']
                post_history = preset.get('post_history_content', '')
                prompt_type = preset.get('type', 'roleplay')
                if prompt_type not in PROMPT_TYPES:
                    raise ValueError(f'no such preset type: {prompt_type!r}')
            except (OSError, ValueError, KeyError, TypeError):
                # A bundled preset is a nicety, not a reason to refuse to start.
                # Log it and move on; the next start retries the file.
                log.exception('Could not seed bundled prompt %s', filename)
                continue

            cursor = conn.execute(
                'INSERT INTO system_prompts (name, content, post_history_content, type) VALUES (?, ?, ?, ?)',
                (name, content, post_history, prompt_type),
            )
            existing.add(name)
            log.info('Added the bundled prompt %s', name)
            last_id = cursor.lastrowid
            # The greatest version wins, not the last file read: "v10.0" sorts
            # below "v2.1" as a filename.
            key = version_key(name)
            if STANDARD_NANOBEAR_RE.match(name) and (
                best_nanobear is None or key > best_nanobear[0]
            ):
                best_nanobear = (key, cursor.lastrowid)

        # Left to itself the picker falls back to whichever prompt sorts
        # *first*, which is not necessarily a NanoBear. An existing install
        # already has a selection, and gaining presets must not move it.
        default_id = best_nanobear[1] if best_nanobear else last_id
        if fresh_install and default_id is not None:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('active_system_prompt', ?) "
                "ON CONFLICT(key) DO NOTHING",
                (str(default_id),),
            )
