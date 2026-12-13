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


CHAT = PERSONAS + r"""
    import assert from 'node:assert/strict';
    import { state, el } from './static/js/state.js';
    import { API } from './static/js/api.js';
    import {
        getChatsWithSelections, selectPersona, selectVersion, restoreChatPersonas, toggleScenePersona, showSavedPersona,
    } from './static/js/personas.js';

    globalThis.localStorage = { setItem() {} };
    globalThis.document = { documentElement: { classList: { contains: () => false } } };
    el.chatHistory = { querySelectorAll: () => [], querySelector: () => null };
    state.personas = personas;
    const [matt, sam, nell, fantasy, sci, noir] = personas;
    const open = chat => {
        state.activeChat = chat;
        restoreChatPersonas(chat);
    };
    const writes = [];
    API.updateChat = async (id, fields) => { writes.push({ id, ...fields }); };
"""


def test_chat_switch_during_slow_save_preserves_the_latest_speaker_and_guests():
    run_node_module(CHAT + r"""
        let release;
        API.updateChat = async (id, fields) => {
            writes.push({ id, ...fields });
            if (writes.length === 1) await new Promise(resolve => { release = resolve; });
        };
        const a = { id: 21, persona_id: matt.id, scene_persona_ids: [] };
        open({ ...a });
        toggleScenePersona(sam);
        toggleScenePersona(noir);
        selectPersona(fantasy);
        selectPersona(sci);
        open({ id: 22, persona_id: nell.id, scene_persona_ids: [] });
        toggleScenePersona(matt);
        await new Promise(setImmediate);
        assert.deepEqual(writes, [
            { id: 21, persona_id: matt.id, scene_persona_ids: [sam.id] },
            { id: 22, persona_id: nell.id, scene_persona_ids: [matt.id] },
        ]);

        // The list fetched before the first write completed is stale.
        API.getChats = async () => [{ ...a }];
        const [cached] = await getChatsWithSelections(1);
        open(cached);
        assert.equal(state.activePersona.id, sci.id);
        assert.deepEqual(state.activeChat.scene_persona_ids, [noir.id]);
        let deliver;
        API.getChats = () => new Promise(resolve => { deliver = resolve; });
        const loading = getChatsWithSelections(1);
        release();
        await new Promise(setImmediate);
        assert.deepEqual(writes.at(-1), { id: 21, persona_id: sci.id, scene_persona_ids: [noir.id] });
        deliver([{ ...a }]);
        assert.deepEqual(await loading, [writes.at(-1)]);
    """)


def test_creating_a_persona_selects_it_only_in_the_chat_that_created_it():
    run_node_module(CHAT + r"""
        API.getPersonas = async () => personas;
        open({ id: 21, persona_id: matt.id, scene_persona_ids: [noir.id] });
        await showSavedPersona(nell.id, 21);
        assert.equal(state.activePersona.id, nell.id);
        assert.deepEqual(writes, [{ id: 21, persona_id: nell.id, scene_persona_ids: [noir.id, matt.id] }]);

        // A version edit and a create that finishes in another chat leave its speaker alone.
        await showSavedPersona();
        const saving = showSavedPersona(sam.id, 21);
        open({ id: 22, persona_id: fantasy.id, scene_persona_ids: [] });
        await saving;
        assert.equal(state.activePersona.id, fantasy.id);
        assert.equal(writes.length, 1);
    """)


def test_version_choice_keeps_the_speaker_and_chat_membership():
    run_node_module(CHAT + r"""
        open({ id: 21, persona_id: matt.id, scene_persona_ids: [] });
        selectVersion(noir);
        assert.equal(state.lastVersions[sam.family_id], noir.id);
        assert.deepEqual(writes, []);

        toggleScenePersona(noir);
        selectVersion(sam);
        selectVersion(sam);
        assert.equal(state.activePersona, matt);
        assert.deepEqual(state.activeChat.scene_persona_ids, [sam.id]);

        selectVersion(fantasy);
        assert.equal(state.activePersona, fantasy);
        assert.deepEqual(state.activeChat.scene_persona_ids, [sam.id]);
    """)


def test_late_note_save_cannot_restore_an_older_scene():
    run_node_module(CHAT + r"""
        import { applyChatFields } from './static/js/state.js';
        open({ id: 21, persona_id: matt.id, scene_persona_ids: [] });
        const old = { ...state.activeChat, author_note: 'Midnight' };
        toggleScenePersona(sam);
        selectPersona(fantasy);
        applyChatFields(old, 'author_note');
        assert.equal(state.activeChat.author_note, 'Midnight');
        assert.equal(state.activeChat.persona_id, fantasy.id);
        assert.deepEqual(state.activeChat.scene_persona_ids, [sam.id]);
    """)


def test_rename_updates_history_for_all_live_versions_only():
    run_node_module(CHAT + r"""
        open({ id: 21, persona_id: matt.id, scene_persona_ids: [sam.id] });
        state.contextMaxTokens = 0;
        state.messages = [matt.id, fantasy.id, 999].map(id => ({
            role: 'user', text: 'Hi', persona: { id, name: 'Matt' },
        }));
        API.getPersonas = async () => personas.map(p => p.family_id === matt.family_id
            ? { ...p, name: 'Kai' } : p);
        await showSavedPersona(null, 21);
        assert.deepEqual(state.messages.map(m => m.persona.name), ['Kai', 'Kai', 'Matt']);
    """)
