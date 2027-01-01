"""Frontend send lifecycle guards against rapid repeated activation."""

from helpers import run_node_module


SEND_GUARD_SETUP = r"""
    import assert from 'node:assert/strict';
    import { state, el, llm } from './static/js/state.js';
    import { API } from './static/js/api.js';
    import { queueLLMSettingsSave } from './static/js/llm-settings.js';
    import { handleSend } from './static/js/send.js';

    // Sending without a model fires the "no API configured" error toast, so
    // the harness needs enough document for showToast to build into.
    function stubEl() {
        return {
            className: '', textContent: '', innerHTML: '', type: '',
            remove() {}, setAttribute() {}, appendChild() {},
            addEventListener() {},
            classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
        };
    }
    globalThis.document = {
        createElement: stubEl,
        getElementById: stubEl,
    };
    // updateComposerState checks the shell breakpoint to decide whether the
    // placeholder has room for the slash hint.
    globalThis.window = { matchMedia: () => ({ matches: false }) };
    Object.assign(el, {
        userInput: {
            value: 'hello there', disabled: false, placeholder: '',
            style: {}, scrollHeight: 20,
        },
        sendBtn: {
            disabled: false, innerHTML: '', title: '',
            setAttribute() {}, classList: { toggle() {} },
        },
    });
    state.activeCharacter = { id: 1, name: 'Mira' };
    state.activeChat = { id: 7, summary_enabled: false };
    state.chats = [state.activeChat];
    // Stop after settings preflight; the test is about the interval before the
    // composer is cleared and the abort controller exists.
    state.apiModel = '';
"""


def test_rapid_second_send_is_rejected_during_settings_preflight():
    """Two Enter keydowns cannot both wait behind the same settings save."""
    run_node_module(SEND_GUARD_SETUP + r"""
        let markSaveStarted;
        const saveStarted = new Promise(resolve => { markSaveStarted = resolve; });
        let releaseSave;
        const saveBlocked = new Promise(resolve => { releaseSave = resolve; });
        let saveCalls = 0;
        API.saveSettings = async () => {
            saveCalls += 1;
            markSaveStarted();
            await saveBlocked;
            return {};
        };
        queueLLMSettingsSave({ temperature: '0.7' });

        const first = handleSend();
        await saveStarted;
        assert.equal(llm.generationActive, true);
        assert.equal(el.sendBtn.disabled, true);

        // This is the second rapid Enter: it must return synchronously through
        // the guard rather than joining the preflight and continuing later.
        await handleSend();
        assert.equal(el.userInput.value, 'hello there');
        assert.equal(saveCalls, 1);
        assert.equal(llm.generationActive, true);

        releaseSave();
        await first;
        assert.equal(llm.generationActive, false);
        assert.equal(llm.abortController, null);
        assert.equal(el.sendBtn.disabled, false);
    """)


def test_active_generation_guard_does_not_replace_the_controller():
    """The Enter path cannot overwrite the controller owned by a live send."""
    run_node_module(SEND_GUARD_SETUP + r"""
        const controller = new AbortController();
        llm.generationActive = true;
        llm.abortController = controller;

        await handleSend();

        assert.equal(llm.abortController, controller);
        assert.equal(llm.generationActive, true);
        assert.equal(el.userInput.value, 'hello there');
    """)


def test_one_generation_at_a_time_and_one_ending_unseen_marks_the_tab():
    run_node_module(r"""
        import assert from 'node:assert/strict';
        import { state, el } from './static/js/state.js';
        import { beginGeneration, endGeneration, updateTabTitle } from './static/js/utils.js';

        // Letting go of the slot puts the Send button back.
        el.sendBtn = { setAttribute() {}, classList: { toggle() {} } };
        globalThis.document = { hidden: false, title: 'Nanook' };

        assert.equal(beginGeneration(), true);
        assert.equal(beginGeneration(), false);
        endGeneration();
        assert.equal(document.title, 'Nanook');

        // One that ends in a tab nobody is looking at marks the tab, until
        // the page is back in front and names its character again.
        state.activeCharacter = { name: 'Mira' };
        document.hidden = true;
        beginGeneration();
        endGeneration();
        assert.equal(document.title, '● Mira · Nanook');
        updateTabTitle();
        assert.equal(document.title, 'Mira · Nanook');
    """)


def test_loading_history_blocks_send_and_regeneration():
    run_node_module(SEND_GUARD_SETUP + r"""
        import { beginGeneration, updateComposerState } from './static/js/utils.js';
        state.loadingChat = new Promise(() => {});
        updateComposerState();
        assert.ok(el.userInput.disabled && el.sendBtn.disabled);
        await handleSend();
        assert.equal(beginGeneration(), false);
        assert.equal(el.userInput.value, 'hello there');
        state.loadingChat = null;
        updateComposerState();
        assert.ok(!el.userInput.disabled && !el.sendBtn.disabled);
    """)


def test_pending_draft_survives_a_cold_launch_until_acceptance_is_known():
    run_node_module(SEND_GUARD_SETUP + r"""
        import { checkPendingDraft, holdUnsent, restoreDraft } from './static/js/drafts.js';
        const store = new Map();
        el.chatHistory = { scrollHeight: 10, scrollTop: 0, clientHeight: 10 };
        globalThis.localStorage = {
            setItem: (k, v) => store.set(k,v), getItem: k => store.get(k) ?? null,
            removeItem: k => store.delete(k),
        };
        const id = 'b'.repeat(32);
        holdUnsent(7, 'Same words', id);
        localStorage.setItem('nanook/draft/7', 'New draft');
        restoreDraft();
        assert.equal(el.userInput.value, 'New draft');
        API.generationStatus = async () => { throw new Error('offline'); };
        await assert.rejects(checkPendingDraft(7), /offline/);
        assert.equal(localStorage.getItem('nanook/draft/7/pending'), id);
        API.generationStatus = async (chatId, generation) => {
            assert.deepEqual([chatId, generation], [7,id]);
            return { sent_id: 11 };
        };
        await checkPendingDraft(7);
        assert.equal(el.userInput.value, 'New draft');
        assert.equal(localStorage.getItem('nanook/draft/7/unsent'), null);
        holdUnsent(7, 'Same words', 'c'.repeat(32));
        API.generationStatus = async () => null;
        await checkPendingDraft(7);
        assert.equal(el.userInput.value, 'Same words\nNew draft');
        restoreDraft();
        assert.equal(el.userInput.value, 'Same words\nNew draft');
    """)
