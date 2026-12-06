from helpers import run_node_module


def test_preset_match_prefers_case_insensitive_exact_match():
    run_node_module(r"""
        import assert from 'node:assert/strict';
        import { matchPresetByName } from './static/js/preset-match.js';

        const presets = [{ id: 1, name: 'NanoBear Classic' }, { id: 2, name: 'nanobear' }];
        // Exact (case-insensitive) beats the prefix matches around it.
        assert.equal(matchPresetByName(presets, 'NANOBEAR').preset.id, 2);
        assert.equal(matchPresetByName(presets, '  nanobear classic ').preset.id, 1);
    """)


def test_preset_match_accepts_a_unique_prefix():
    run_node_module(r"""
        import assert from 'node:assert/strict';
        import { matchPresetByName } from './static/js/preset-match.js';

        const presets = [{ id: 1, name: 'NanoBear Classic' }, { id: 2, name: 'Sasha' }];
        assert.equal(matchPresetByName(presets, 'nano').preset.id, 1);
        assert.equal(matchPresetByName(presets, 'SASH').preset.id, 2);
    """)


def test_preset_match_reports_unknown_ambiguous_and_missing():
    run_node_module(r"""
        import assert from 'node:assert/strict';
        import { matchPresetByName } from './static/js/preset-match.js';

        const presets = [{ id: 1, name: 'NanoBear Classic' }, { id: 2, name: 'NanoBear Lite' }];
        // Unknown names offer the whole list for the toast.
        const unknown = matchPresetByName(presets, 'sasha');
        assert.equal(unknown.preset, undefined);
        assert.equal(unknown.error, 'unknown');
        assert.deepEqual(unknown.candidates, ['NanoBear Classic', 'NanoBear Lite']);

        // An ambiguous prefix offers just the contenders.
        const ambiguous = matchPresetByName(presets, 'nano');
        assert.equal(ambiguous.preset, undefined);
        assert.equal(ambiguous.error, 'ambiguous');
        assert.deepEqual(ambiguous.candidates, ['NanoBear Classic', 'NanoBear Lite']);

        // A blank query offers the whole list alongside the current preset.
        const missing = matchPresetByName(presets, '   ');
        assert.equal(missing.error, 'missing');
        assert.deepEqual(missing.candidates, ['NanoBear Classic', 'NanoBear Lite']);

        // Malformed entries never match and never leak into offers.
        const skew = matchPresetByName([{ id: 1 }, { id: 2, name: null }], 'x');
        assert.equal(skew.error, 'unknown');
        assert.deepEqual(skew.candidates, []);
    """)


def test_preset_match_picks_the_newest_edition_by_default():
    run_node_module(r"""
        import assert from 'node:assert/strict';
        import { matchPresetByName } from './static/js/preset-match.js';

        // Deliberately not in the order /api/system-prompts returns: the pick
        // must come from the version, not from the position in the list.
        const presets = [
            { id: 1, name: 'NanoBear v2.1' },
            { id: 2, name: 'NanoBear v2.10' },
            { id: 3, name: 'NanoBear v2.2' },
            { id: 4, name: 'NanoBear Story v9.0' },
        ];
        // The name without its version: the newest wins, "v2.10" over "v2.2",
        // and never the Story variant.
        assert.equal(matchPresetByName(presets, 'NanoBear').preset.id, 2);
        // Several editions of one name are not an ambiguous prefix.
        assert.equal(matchPresetByName(presets, 'nanobear v').preset.id, 2);
        // Two names under one prefix are.
        assert.equal(matchPresetByName(presets, 'nano').error, 'ambiguous');
    """)


def test_preset_match_takes_a_whole_name_with_its_version():
    run_node_module(r"""
        import assert from 'node:assert/strict';
        import { matchPresetByName } from './static/js/preset-match.js';

        const presets = [
            { id: 1, name: 'NanoBear v2.1' },
            { id: 2, name: 'NanoBear v2.2' },
            { id: 3, name: 'NanoBear Author v2.1' },
            { id: 4, name: 'Grimdark 2.0' },
        ];
        assert.equal(matchPresetByName(presets, 'NanoBear v2.1').preset.id, 1);
        assert.equal(matchPresetByName(presets, 'nanobear author v2.1').preset.id, 3);
        // A number without the "v" is part of the name.
        assert.equal(matchPresetByName(presets, 'Grimdark 2.0').preset.id, 4);
        assert.equal(matchPresetByName(presets, 'NanoBear v9.9').error, 'unknown');
    """)


def test_split_version_reads_only_a_trailing_v_number():
    run_node_module(r"""
        import assert from 'node:assert/strict';
        import { splitVersion } from './static/js/preset-match.js';

        assert.deepEqual(splitVersion('NanoBear v3.0'), ['NanoBear', '3.0']);
        assert.deepEqual(splitVersion('My long preset name v12.04'), ['My long preset name', '12.04']);
        assert.deepEqual(splitVersion('Bear v12'), ['Bear v12', '']);
        assert.deepEqual(splitVersion('NanoBear'), ['NanoBear', '']);
        assert.deepEqual(splitVersion('Grimdark 2.0'), ['Grimdark 2.0', '']);
        assert.deepEqual(splitVersion('Bear v2.1.3'), ['Bear v2.1.3', '']);
        assert.deepEqual(splitVersion('v3'), ['v3', '']);
    """)


def test_a_version_is_major_dot_minor_in_digits():
    run_node_module(r"""
        import assert from 'node:assert/strict';
        import { VERSION_RE } from './static/js/preset-match.js';

        for (const good of ['1.0', '4.0', '2.10', '12.04']) assert.ok(VERSION_RE.test(good), good);
        for (const bad of ['1', 'v1.0', '1.0.1', '1.', '.1', '1.0a', '1,0', ' 1.0']) {
            assert.ok(!VERSION_RE.test(bad), bad);
        }
    """)


def test_api_presets_without_versions_keep_their_listed_order():
    run_node_module(r"""
        import assert from 'node:assert/strict';
        import { matchPresetByName } from './static/js/preset-match.js';

        // API presets carry no version, so a tie must resolve to the first entry.
        const presets = [{ id: 1, name: 'Local' }, { id: 2, name: 'Local' }];
        assert.equal(matchPresetByName(presets, 'Local').preset.id, 1);
        assert.equal(matchPresetByName(presets, 'Loc').preset.id, 1);
    """)


def test_newest_preset_is_exported_for_the_default_prompt_pick():
    run_node_module(r"""
        import assert from 'node:assert/strict';
        import { newestPreset } from './static/js/preset-match.js';

        // system-prompts.js picks the fallback default with this, mirroring
        // what seed_default_prompts() activates on a fresh install.
        assert.equal(newestPreset([
            { id: 1, name: 'NanoBear v2.2' },
            { id: 2, name: 'NanoBear v2.10' },
        ]).id, 2);
        // No versions anywhere: the first entry stands.
        assert.equal(newestPreset([{ id: 5, name: 'A' }, { id: 6, name: 'B' }]).id, 5);
    """)
