from helpers import run_node_module

# Matt has three versions and is the default, Sam has two, Nell has never had one.
PERSONAS = r"""
    const personas = [
        { id: 1, family_id: 1, name: 'Matt', version_name: 'Original', tagline: 'Sailor', is_default: 1 },
        { id: 2, family_id: 2, name: 'Sam Reyes', version_name: 'Original', tagline: '' },
        { id: 3, family_id: 3, name: 'Nell', version_name: '', tagline: 'Archivist' },
        { id: 9, family_id: 1, name: 'Matt', version_name: 'Fantasy', tagline: 'Knight' },
        { id: 8, family_id: 1, name: 'Matt', version_name: 'Sci-fi', tagline: 'Medic' },
        { id: 11, family_id: 2, name: 'Sam Reyes', version_name: 'Noir', tagline: 'Courier' },
    ];
"""


def test_versions_are_one_family_in_the_menus_order():
    run_node_module(PERSONAS + r"""
        import assert from 'node:assert/strict';
        import { personaFamilies } from './static/js/persona-families.js';

        // A family sits where its first persona does, its versions oldest first.
        assert.deepEqual(personaFamilies(personas).map(versions => versions.map(v => v.id)),
            [[1, 8, 9], [2, 11], [3]]);
    """)


def test_a_row_stands_for_the_first_version_in_use_or_the_first():
    run_node_module(PERSONAS + r"""
        import assert from 'node:assert/strict';
        import { personaFamilies, shownVersion, versionLine } from './static/js/persona-families.js';

        const [matt, sam, nell] = personaFamilies(personas);
        // In use, likeliest first: the speaker, those in the chat, the last spoken as.
        assert.equal(shownVersion(matt, [9, 8]).id, 9);
        assert.equal(shownVersion(matt, [3, 11, 8, 9]).id, 8);
        assert.equal(shownVersion(matt, [undefined, 3]).id, 1);
        assert.equal(shownVersion(matt, []).id, 1);

        // The line under a name says which version, for a persona that has several.
        assert.equal(versionLine(matt[2], matt), 'Fantasy');
        assert.equal(versionLine(matt[2], matt, 'with Sam'), 'Fantasy · with Sam');
        assert.equal(versionLine(sam[0], sam, ''), 'Original');
        assert.equal(versionLine(nell[0], nell), 'Archivist');
    """)


def test_persona_command_names_personas_and_then_their_versions():
    run_node_module(PERSONAS + r"""
        import assert from 'node:assert/strict';
        import { personaTargets } from './static/js/persona-families.js';
        import { matchPresetByName } from './static/js/preset-match.js';

        const names = typed => personaTargets(personas, [9, 11], typed).map(t => t.name);
        const pick = typed => matchPresetByName(personaTargets(personas, [9, 11], typed), typed).preset?.persona.id;

        // A bare /persona, or the start of a name, offers one line per persona.
        assert.deepEqual(names(''), ['Matt', 'Sam Reyes', 'Nell']);
        assert.deepEqual(names('ma'), ['Matt', 'Sam Reyes', 'Nell']);
        // Once a persona's name is typed, its versions follow.
        assert.deepEqual(names('Matt '), ['Matt', 'Sam Reyes', 'Nell', 'Matt Original', 'Matt Sci-fi', 'Matt Fantasy']);
        assert.deepEqual(names('sam reyes n').slice(3), ['Sam Reyes Original', 'Sam Reyes Noir']);

        // A persona's name is the version its row shows: the speaker's, or the one in the chat.
        assert.equal(pick('matt'), 9);
        assert.equal(pick('ma'), 9);
        assert.equal(pick('sam'), 11);
        assert.equal(pick('nell'), 3);
        // A version by its name, or the start of it.
        assert.equal(pick('Matt Sci-fi'), 8);
        assert.equal(pick('matt o'), 1);
        assert.equal(pick('sam reyes orig'), 2);
        assert.equal(pick('matt x'), undefined);
    """)
