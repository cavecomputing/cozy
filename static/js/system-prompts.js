import { state, el } from './state.js';
import { API } from './api.js';
import { saveLLMSettings } from './llm-settings.js';
import { cardPrompt } from './context-budget.js';
import { changedFields, downloadText, sanitize, showToast, flashSettingsSavedTick } from './utils.js';
import { confirmDialog, promptDialog } from './confirm.js';
import { previewChatPayload, previewRenderedPrompts } from './request-builder.js';
import { newestPreset, splitVersion } from './preset-match.js';

// ═══════════════════════════════════════════════════════════════════════════
// PROMPT PRESETS
// ═══════════════════════════════════════════════════════════════════════════
// A preset is two boxes of plain text, System and Post-History, and a type,
// roleplay or story, that picks the layout they are sent in. The layouts belong
// to context-analysis.js.

// The standard house prompt, "NanoBear" and "NanoBear v4.0". Any other word
// after NanoBear ("NanoBear Story v4.0") makes a variant, never the default.
// Mirrors STANDARD_NANOBEAR_RE in nanook/defaults.py.
const STANDARD_NANOBEAR_RE = /^NanoBear(?: v\d+\.\d+)?$/;

function defaultPromptId() {
    // The standard NanoBear whose name carries the greatest version, mirroring
    // what seed_default_prompts() activates on a fresh install.
    const matches = state.systemPrompts.filter(p => STANDARD_NANOBEAR_RE.test(p.name || ''));
    return (matches.length ? newestPreset(matches) : state.systemPrompts[0]).id;
}

function activePrompt() {
    return state.systemPrompts.find(p => p.id === state.activeSystemPromptId);
}

export function syncActivePromptFromEditors() {
    const p = activePrompt();
    if (!p) return null;
    if (el.syspromptContent) p.content = el.syspromptContent.value;
    if (el.postHistoryContent) p.post_history_content = el.postHistoryContent.value;
    if (el.promptType) p.type = el.promptType.value;
    return p;
}

/**
 * Put the name on an <option> as the parts the themed dropdown renders: the
 * name before its trailing " v<version>" as `label`, plain, and the version as
 * a `badge` pill. The option's own text stays the whole name, so the native
 * select, typeahead and screen readers read it as saved. A name with no
 * version gets no pill.
 */
function decorateOption(prompt) {
    const opt = el.syspromptSelect?.querySelector(`option[value="${prompt.id}"]`);
    if (!opt) return;
    const [title, version] = splitVersion(prompt.name);
    opt.dataset.label = title;
    opt.dataset.badge = version ? `v${version}` : '';
    opt.textContent = prompt.name;
}

// The preset's fields as the server last had them from this page. A save sends
// only one that differs, so an edit made on another device since is left alone.
let savedFields = {};

const readFields = () => ({
    content: el.syspromptContent?.value ?? '',
    post_history_content: el.postHistoryContent?.value ?? '',
    type: el.promptType?.value ?? 'roleplay',
});

function setEditorValues(prompt) {
    if (el.syspromptContent) el.syspromptContent.value = prompt ? prompt.content : '';
    if (el.postHistoryContent) {
        el.postHistoryContent.value = prompt ? (prompt.post_history_content || '') : '';
    }
    if (el.promptType) el.promptType.value = prompt ? prompt.type : 'roleplay';
    savedFields = readFields();
}

export async function savePromptFields() {
    if (!state.activeSystemPromptId) return;
    if (!syncActivePromptFromEditors()) return;
    const saved = savedFields;
    const changed = changedFields(saved, readFields());
    if (!Object.keys(changed).length) return;
    // Ahead of the answer, so a save that overlaps this one compares with it.
    Object.assign(saved, changed);
    try {
        await API.updateSystemPrompt(state.activeSystemPromptId, changed);
        flashSettingsSavedTick();
    } catch (e) {
        // Not saved after all, so the next save sends it again.
        for (const field of Object.keys(changed)) delete saved[field];
        console.warn('Failed to update prompt:', e);
    }
}

export async function loadSystemPrompts(existingSettings = null) {
    try {
        state.systemPrompts = await API.getSystemPrompts();
        const settings = existingSettings || await API.getSettings();
        state.activeSystemPromptId = settings.active_system_prompt
            ? Number(settings.active_system_prompt) : null;

        if (!el.syspromptSelect) return;
        el.syspromptSelect.innerHTML = '';
        if (state.systemPrompts.length === 0) {
            const opt = document.createElement('option');
            opt.value = '';
            opt.disabled = true;
            opt.selected = true;
            opt.textContent = 'No prompts - create one';
            el.syspromptSelect.appendChild(opt);
            setEditorValues(null);
            return;
        }
        state.systemPrompts.forEach(p => {
            const opt = document.createElement('option');
            opt.value = p.id;
            opt.selected = p.id === state.activeSystemPromptId;
            el.syspromptSelect.appendChild(opt);
            decorateOption(p);
        });
        if (!state.activeSystemPromptId || !state.systemPrompts.find(p => p.id === state.activeSystemPromptId)) {
            state.activeSystemPromptId = defaultPromptId();
            el.syspromptSelect.value = state.activeSystemPromptId;
            saveLLMSettings({ active_system_prompt: String(state.activeSystemPromptId) });
        }
        setEditorValues(activePrompt());
    } catch (e) { console.warn('Failed to load system prompts:', e); }
}

export function selectSystemPrompt(id) {
    state.activeSystemPromptId = Number(id);
    saveLLMSettings({ active_system_prompt: String(id) });
    setEditorValues(activePrompt());
}

export async function createSystemPrompt() {
    const name = await promptDialog({ title: 'New prompt', version: '', confirmLabel: 'Create' });
    if (!name || !name.trim()) return;
    // A new prompt starts as a copy of the selected one, editors included, so
    // a prompt you have been working on can be forked without retyping it.
    const source = syncActivePromptFromEditors();
    try {
        const created = await API.createSystemPrompt({
            name: name.trim(),
            ...(source ? {
                content: source.content || '',
                post_history_content: source.post_history_content || '',
                type: source.type,
            } : {}),
        });
        await loadSystemPrompts();
        selectSystemPrompt(created.id);
        if (el.syspromptSelect) el.syspromptSelect.value = created.id;
        showToast('Prompt created', 'success');
    } catch (e) {
        showToast('Could not create prompt: ' + e.message);
        console.warn('Failed to create system prompt:', e);
    }
}

export async function renameSystemPrompt() {
    if (!state.activeSystemPromptId) return;
    const active = activePrompt();
    const [title, version] = splitVersion(active?.name || '');
    const name = await promptDialog({
        title: 'Rename prompt', value: title, version, confirmLabel: 'Rename',
    });
    if (!name || !name.trim() || name.trim() === active?.name) return;
    try {
        await API.updateSystemPrompt(state.activeSystemPromptId, { name: name.trim() });
        await loadSystemPrompts();
        showToast('Prompt renamed', 'success');
    } catch (e) {
        showToast('Could not rename prompt: ' + e.message);
        console.warn('Failed to rename system prompt:', e);
    }
}

export async function deleteSystemPrompt() {
    if (!state.activeSystemPromptId) return;
    const active = activePrompt();
    if (!(await confirmDialog({ title: `Delete prompt "${active?.name || 'this prompt'}"?` }))) return;
    try {
        await API.deleteSystemPrompt(state.activeSystemPromptId);
        state.activeSystemPromptId = null;
        await loadSystemPrompts();
        showToast('Prompt deleted', 'success');
    } catch (e) {
        showToast('Could not delete prompt: ' + e.message);
        console.warn('Failed to delete system prompt:', e);
    }
}

// ── Import / export ───────────────────────────────────────────────────────

export function importSystemPrompt() {
    el.syspromptImportFile?.click();
}

export async function handleSystemPromptImportFile(e) {
    const file = e.target.files?.[0];
    if (!file) return;
    e.target.value = '';
    try {
        const created = await API.importSystemPrompt(file);
        await loadSystemPrompts();
        selectSystemPrompt(created.id);
        if (el.syspromptSelect) el.syspromptSelect.value = created.id;
        showToast('Prompt imported', 'success');
    } catch (err) {
        showToast('Could not import: ' + err.message);
    }
}

export async function exportSystemPrompt() {
    if (!state.activeSystemPromptId) {
        showToast('No prompt selected', 'warning');
        return;
    }
    // Persist any unsaved editor edits so the export reflects both the
    // System and Post-History text currently on screen.
    await savePromptFields();
    window.location.href = `/api/system-prompts/${state.activeSystemPromptId}/export`;
}

export function previewSystemPrompt() {
    syncActivePromptFromEditors();

    const payload = previewChatPayload();
    if (el.promptPreviewContent) {
        el.promptPreviewContent.textContent = JSON.stringify(payload, null, 2);
    }
}

/** Download the request preview as shown, formatted JSON. */
export function exportPreviewPayload() {
    downloadText(el.promptPreviewContent.textContent, 'request-preview.json', 'application/json');
}

// ── Prompt preview ─────────────────────────────────────────────────────────
// The two boxes in the layout Nanook sends them in, as the request builder's own
// analysis pass rendered them; nothing is resolved a second time here. Scoped
// to the layout on purpose: the [Start] alternation shim assembly may add has
// no counterpart in the editor, and belongs to the whole-request preview behind
// the API page's eye.

// Run over already-escaped text, so a literal tag in the prompt reads as one.
const RENDERED_TAG = /&lt;\/?[A-Za-z][\w.:-]*(?:\s[^&]*?)?&gt;/g;

function prettifyPrompt(text) {
    return sanitize(text)
        .replace(RENDERED_TAG, tag => `<span class="prompt-rendered-tag">${tag}</span>`);
}

function renderedBlock(title, caption, text, emptyNote) {
    const body = text
        ? `<pre class="prompt-preview-content">${prettifyPrompt(text)}</pre>`
        : `<p class="prompt-rendered-empty">${emptyNote}</p>`;
    return `<section class="prompt-rendered-block">
        <h5 class="prompt-rendered-block-title">${title}<span>${caption}</span></h5>
        ${body}
    </section>`;
}

export function previewFilledPrompt() {
    syncActivePromptFromEditors();
    const { system, postHistory } = previewRenderedPrompts();
    el.promptRenderedBody.innerHTML =
        renderedBlock('System', 'sent before the chat', system,
            'Nothing. The System box and every part after it are empty.')
        + renderedBlock('Post-History', 'sent after the chat', postHistory,
            'Nothing. The Post-History box is empty.');
}

/** Download both boxes as the preview shows them, as plain text. */
export function exportFilledPrompt() {
    const { system, postHistory } = previewRenderedPrompts();
    const text = `System, sent before the chat:\n\n${system || '(empty)'}\n\n`
        + `Post-History, sent after the chat:\n\n${postHistory || '(empty)'}\n`;
    downloadText(text, 'prompt-preview.txt', 'text/plain');
}

export function switchPromptBuilderMode(mode) {
    const selected = mode === 'post-history' ? 'post-history' : 'system';
    document.querySelectorAll('[data-prompt-builder-tab]').forEach(btn => {
        const active = btn.dataset.promptBuilderTab === selected;
        btn.classList.toggle('active', active);
        btn.setAttribute('aria-selected', String(active));
    });
    showPromptBoxes();
}

// What the card calls each box's prompt, and how the line saying it has none ends.
const CARD_PROMPTS = {
    system: ['system_prompt', 'system prompt', 'so yours is sent.'],
    'post-history': ['post_history_instructions', 'post-history instructions', 'so yours are sent.'],
};

/**
 * Show the open tab's box as the open chat sends it: the user's own text, or
 * the card's, read-only under a warning, while Use character prompts has the
 * card's sent instead. The user's box is only hidden then, never written to,
 * so its text is there again when the switch goes off.
 */
export function showPromptBoxes() {
    const tab = el.promptBuilderTabs?.querySelector('.active')?.dataset.promptBuilderTab || 'system';
    const [field, called, yoursSent] = CARD_PROMPTS[tab];
    const character = state.useCharacterPrompts ? state.activeCharacter : null;
    const cardText = cardPrompt(field);
    document.querySelectorAll('[data-prompt-box]').forEach(node => {
        const replaced = node.matches('textarea') ? cardText : character;
        node.hidden = node.dataset.promptBox !== tab || Boolean(replaced);
    });
    el.promptCardCallout.hidden = el.promptCardText.hidden = !cardText;
    el.promptCardNone.hidden = !character || Boolean(cardText);
    if (!character) return;
    el.promptCardCallout.querySelector('strong').textContent = `${character.name}'s card replaces this prompt.`;
    el.promptCardCallout.querySelector('span').textContent =
        `Use character prompts is on, so the card's ${called} below ${tab === 'system' ? 'is' : 'are'} sent instead of yours. `
        + `Edit ${tab === 'system' ? 'it' : 'them'} in ${character.name}'s character editor. Your text is kept for when you turn the switch off.`;
    el.promptCardText.value = cardText;
    el.promptCardNone.textContent = `${character.name}'s card has no ${called}, ${yoursSent}`;
}
