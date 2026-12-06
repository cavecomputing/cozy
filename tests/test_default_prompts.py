"""Tests for the prompt presets Cozy ships in cozy/bundled/prompts/ and seeds."""

import json
import os
import re

from cozy import shared
from cozy import defaults


def _active_prompt_name():
    with shared.get_db() as conn:
        active = conn.execute(
            "SELECT value FROM settings WHERE key='active_system_prompt'"
        ).fetchone()
        if active is None:
            return None
        row = conn.execute(
            'SELECT name FROM system_prompts WHERE id=?', (active['value'],)
        ).fetchone()
    return row['name'] if row else None


def _prompt_names():
    with shared.get_db() as conn:
        return sorted(
            r['name'] for r in
            conn.execute('SELECT name FROM system_prompts').fetchall()
        )


from .helpers import (                                        # noqa: E402
    bundled_prompt_filenames as _bundled_filenames,
    bundled_prompt_titles as _bundled_titles,
    read_bundled_prompt as _read_preset,
)


def _seed_custom_bundle(tmp_path, files):
    """Seed from a scratch bundle dir; *files* maps filename to JSON text."""
    bundle = tmp_path / 'default_prompts'
    bundle.mkdir()
    for filename, content in files.items():
        (bundle / filename).write_text(content, encoding='utf-8')

    original_dir = shared.BUNDLED_PROMPTS_DIR
    shared.BUNDLED_PROMPTS_DIR = str(bundle)
    try:
        defaults.seed_default_prompts()
    finally:
        shared.BUNDLED_PROMPTS_DIR = original_dir


def _preset_file(content='x'):
    return json.dumps({'content': content, 'post_history_content': ''})


class TestBundledPresets:
    def test_bundled_dir_ships_presets(self):
        assert os.path.isdir(shared.BUNDLED_PROMPTS_DIR)
        assert _bundled_filenames()

    def test_bundled_presets_hold_only_the_two_boxes(self):
        # The name, version included, is the filename; nothing else rides along.
        for filename in _bundled_filenames():
            preset = _read_preset(filename)
            assert set(preset) == {'content', 'post_history_content'}, filename
            assert preset['content'].strip(), filename
            assert preset['post_history_content'].strip(), filename
            # Plain text: Cozy adds the tags and places the card itself.
            text = (preset['content'], preset['post_history_content'])
            assert defaults.plain_prompt(*text) == (*text, True), filename

    def test_every_bundled_name_carries_a_version(self):
        # A revision ships as a new file beside the old one's name, which only
        # works while each name ends in the version it is.
        for title in _bundled_titles():
            assert defaults.VERSIONED_NAME_RE.match(title), title

    def test_the_bundled_default_is_a_standard_nanobear(self):
        # A fresh install activates the standard NanoBear carrying the greatest
        # version, so the bundle has to ship one — and the Author variant must
        # never be the only NanoBear in it.
        matches = [t for t in _bundled_titles() if defaults.STANDARD_NANOBEAR_RE.match(t)]
        assert matches
        assert not any(t.startswith('NanoBear Author') for t in matches)


class TestSeeding:
    def test_init_db_seeds_no_prompt_of_its_own(self):
        # The stock prompt used to be inserted inline by init_db(); it now
        # arrives from the bundle like every other preset.
        assert _prompt_names() == []

    def test_fresh_install_seeds_every_bundled_preset(self):
        defaults.seed_default_prompts()
        assert _prompt_names() == _bundled_titles()

    def test_fresh_install_starts_on_the_greatest_standard_nanobear(self):
        defaults.seed_default_prompts()
        expected = max(
            (t for t in _bundled_titles() if defaults.STANDARD_NANOBEAR_RE.match(t)),
            key=defaults.version_key,
        )
        assert _active_prompt_name() == expected

    def test_an_author_variant_never_becomes_the_default(self, tmp_path):
        # Zulu sorts last and the Author variant carries the highest version;
        # neither may take the default from the standard NanoBear.
        _seed_custom_bundle(tmp_path, {
            'NanoBear v2.1.json': _preset_file(),
            'NanoBear Author v9.0.json': _preset_file(),
            'Zulu v9.0.json': _preset_file(),
        })
        assert _active_prompt_name() == 'NanoBear v2.1'

    def test_among_several_standard_nanobears_the_greatest_version_wins(self, tmp_path):
        # Name order is deliberately the reverse of version order here: the
        # pick follows the version, not where the file sorts.
        _seed_custom_bundle(tmp_path, {
            'NanoBear Classic v3.0.json': _preset_file(),
            'NanoBear Zed v2.1.json': _preset_file(),
            'NanoBear Author v9.0.json': _preset_file(),
        })
        assert _active_prompt_name() == 'NanoBear Classic v3.0'

    def test_versions_compare_as_numbers_not_text(self, tmp_path):
        # "v2.10" sorts below "v2.2" as a filename, so it is read last-but-one;
        # comparing the halves as integers still makes it the greatest.
        _seed_custom_bundle(tmp_path, {
            'NanoBear v2.2.json': _preset_file(),
            'NanoBear v2.10.json': _preset_file(),
        })
        assert _active_prompt_name() == 'NanoBear v2.10'

    def test_with_no_standard_nanobear_the_greatest_title_wins(self, tmp_path):
        _seed_custom_bundle(tmp_path, {
            'Alpha v1.json': _preset_file(),
            'Zulu v1.json': _preset_file(),
        })
        assert _active_prompt_name() == 'Zulu v1'

    def test_a_new_version_reaches_an_install_that_already_has_the_old_one(self, tmp_path):
        # A release is a file named for the new version, and it lands beside
        # the edition the user already has rather than replacing it.
        defaults.seed_default_prompts()
        before = _prompt_names()

        bumped = {
            re.sub(r' v[\d.]+\.json$', ' v9.9.json', filename): json.dumps(_read_preset(filename))
            for filename in _bundled_filenames()
        }
        _seed_custom_bundle(tmp_path, bumped)

        after = _prompt_names()
        assert len(after) == len(before) * 2
        for title in before:
            assert title in after
            assert re.sub(r' v[\d.]+$', ' v9.9', title) in after, title

    def test_an_unbumped_file_changes_nothing_on_restart(self, tmp_path):
        # Editing content without renaming the file is not a release: the
        # name is already present, so the row the user has is left alone.
        defaults.seed_default_prompts()
        edited = {
            filename: json.dumps({**_read_preset(filename), 'content': 'rewritten'})
            for filename in _bundled_filenames()
        }
        _seed_custom_bundle(tmp_path, edited)

        with shared.get_db() as conn:
            contents = [
                r['content'] for r in
                conn.execute('SELECT content FROM system_prompts').fetchall()
            ]
        assert 'rewritten' not in contents
        assert len(contents) == len(_bundled_titles())

    def test_a_broken_last_title_falls_back_to_the_one_below_it(self, tmp_path):
        bundle = tmp_path / 'default_prompts'
        bundle.mkdir()
        (bundle / 'Alpha v1.json').write_text(
            json.dumps({'content': 'a', 'post_history_content': ''}),
            encoding='utf-8',
        )
        (bundle / 'Zulu v1.json').write_text('{not json', encoding='utf-8')

        original_dir = shared.BUNDLED_PROMPTS_DIR
        shared.BUNDLED_PROMPTS_DIR = str(bundle)
        try:
            defaults.seed_default_prompts()
        finally:
            shared.BUNDLED_PROMPTS_DIR = original_dir

        assert _active_prompt_name() == 'Alpha v1'

    def test_seeding_does_not_duplicate_on_restart(self):
        defaults.seed_default_prompts()
        before = _prompt_names()

        defaults.seed_default_prompts()
        assert _prompt_names() == before

    def test_a_deleted_preset_comes_back_on_the_next_start(self):
        # The directory is the source of truth: removing a preset for good
        # means deleting its file, not deleting the row.
        title = _bundled_titles()[0]
        defaults.seed_default_prompts()
        with shared.get_db() as conn:
            conn.execute('DELETE FROM system_prompts WHERE name=?', (title,))
        assert title not in _prompt_names()

        defaults.seed_default_prompts()
        assert title in _prompt_names()

    def test_a_preset_whose_file_is_gone_stays_deleted(self, tmp_path):
        gone = _bundled_titles()[0]
        defaults.seed_default_prompts()
        with shared.get_db() as conn:
            conn.execute('DELETE FROM system_prompts WHERE name=?', (gone,))

        kept = tmp_path / 'default_prompts'
        kept.mkdir()
        for filename in _bundled_filenames():
            if filename == gone + '.json':
                continue
            (kept / filename).write_text(
                json.dumps(_read_preset(filename)), encoding='utf-8'
            )

        original_dir = shared.BUNDLED_PROMPTS_DIR
        shared.BUNDLED_PROMPTS_DIR = str(kept)
        try:
            defaults.seed_default_prompts()
        finally:
            shared.BUNDLED_PROMPTS_DIR = original_dir

        assert gone not in _prompt_names()

    def test_an_edited_preset_is_never_overwritten(self):
        # Editing a bundled preset in place has to survive a restart, or the
        # restore-on-start behaviour would quietly undo the user's work.
        title = _bundled_titles()[0]
        defaults.seed_default_prompts()
        with shared.get_db() as conn:
            conn.execute(
                "UPDATE system_prompts SET content='my edit' WHERE name=?", (title,),
            )

        defaults.seed_default_prompts()
        with shared.get_db() as conn:
            rows = conn.execute(
                'SELECT content FROM system_prompts WHERE name=?', (title,),
            ).fetchall()
        assert [r['content'] for r in rows] == ['my edit']

    def test_an_existing_title_is_not_duplicated(self):
        # Someone who imported a preset by hand before upgrading keeps their
        # copy rather than ending up with two rows of the same title.
        with shared.get_db() as conn:
            conn.execute(
                'INSERT INTO system_prompts (name, content, post_history_content) '
                "VALUES ('BigBear - General', 'mine', 'mine')",
            )

        defaults.seed_default_prompts()
        with shared.get_db() as conn:
            rows = conn.execute(
                "SELECT content FROM system_prompts WHERE name='BigBear - General'"
            ).fetchall()
        assert [r['content'] for r in rows] == ['mine']

    def test_an_existing_install_keeps_its_active_prompt(self):
        # Gaining presets must not move a selection the user already has.
        with shared.get_db() as conn:
            conn.execute(
                'INSERT INTO system_prompts (name, content, post_history_content) '
                "VALUES ('Mine', 'mine', 'mine')",
            )

        defaults.seed_default_prompts()
        with shared.get_db() as conn:
            active = conn.execute(
                "SELECT value FROM settings WHERE key='active_system_prompt'"
            ).fetchone()
        assert active is None

    def test_a_newly_bundled_preset_reaches_an_existing_install(self, tmp_path):
        defaults.seed_default_prompts()
        assert 'Later Release v1' not in _prompt_names()

        later = tmp_path / 'default_prompts'
        later.mkdir()
        for filename in _bundled_filenames():
            (later / filename).write_text(
                json.dumps(_read_preset(filename)), encoding='utf-8'
            )
        (later / 'Later Release v1.json').write_text(
            json.dumps({'content': 'new', 'post_history_content': ''}),
            encoding='utf-8',
        )

        original_dir = shared.BUNDLED_PROMPTS_DIR
        shared.BUNDLED_PROMPTS_DIR = str(later)
        try:
            defaults.seed_default_prompts()
        finally:
            shared.BUNDLED_PROMPTS_DIR = original_dir

        assert _prompt_names() == sorted([*_bundled_titles(), 'Later Release v1'])

    def test_a_broken_preset_is_skipped_and_retried(self, tmp_path):
        broken = tmp_path / 'default_prompts'
        broken.mkdir()
        (broken / 'Good v1.json').write_text(
            json.dumps({'content': 'fine', 'post_history_content': ''}),
            encoding='utf-8',
        )
        (broken / 'Broken v1.json').write_text('{not json', encoding='utf-8')

        original_dir = shared.BUNDLED_PROMPTS_DIR
        shared.BUNDLED_PROMPTS_DIR = str(broken)
        try:
            defaults.seed_default_prompts()
            assert _prompt_names() == ['Good v1']

            (broken / 'Broken v1.json').write_text(
                json.dumps({'content': 'fixed', 'post_history_content': ''}),
                encoding='utf-8',
            )
            defaults.seed_default_prompts()
        finally:
            shared.BUNDLED_PROMPTS_DIR = original_dir

        assert _prompt_names() == ['Broken v1', 'Good v1']
