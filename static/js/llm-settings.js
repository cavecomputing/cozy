import { state, el } from './state.js';
import { loadSamplerSettings, updateContextSizeWarning, SAMPLER_FIELDS } from './sampler.js';
import { API } from './api.js';
import { showToast, withBusy, flashSettingsSavedTick } from './utils.js';
import { confirmDialog, promptDialog } from './confirm.js';
import { isClaudeEndpoint } from './endpoint-format.js';

const MODEL_SEARCH_DEBOUNCE_MS = 250;
const SETTINGS_SAVE_DEBOUNCE_MS = 500;
let settingsSaveTimer = null;
let pendingSettings = {};
let settingsDrainInFlight = null;
const modelPickers = {
    main: {
        input: 'apiModel',
        button: 'refreshModels',
        menu: 'modelPickerMenu',
        models: [],
        details: {},
        searchTimer: null,
        requestId: 0,
        loaded: false,
    },
    summary: {
        input: 'summaryModel',
        button: 'summaryRefreshModels',
        menu: 'summaryModelPickerMenu',
        models: [],
        details: {},
        searchTimer: null,
        requestId: 0,
        loaded: false,
    },
};

// ═══════════════════════════════════════════════════════════════════════════
// LLM SETTINGS
// ═══════════════════════════════════════════════════════════════════════════

export async function loadLLMSettings() {
    try {
        const s = await API.getSettings();
        applySettingsToUI(s);
        // Load sampler settings from the same response
        loadSamplerSettings(s);
        // Load presets
        await loadPresets();
        return s;
    } catch (e) { console.warn('Failed to load LLM settings:', e); }
}

export async function saveLLMSettings(fields) {
    try {
        await API.saveSettings(fields);
        // The General and Lorebooks toggles all land here, so this is where
        // those pages earn their tick.
        flashSettingsSavedTick();
    } catch (e) {
        console.warn('Failed to save LLM settings:', e);
        showToast('Could not save settings: ' + e.message);
    }
}

/** Queue API/sampler edits so typing produces one settings + preset update. */
export function queueLLMSettingsSave(fields) {
    Object.assign(pendingSettings, fields);
    clearTimeout(settingsSaveTimer);
    settingsSaveTimer = setTimeout(flushLLMSettingsSave, SETTINGS_SAVE_DEBOUNCE_MS);
}

/** Queue a main API key edit, including an explicit empty-string clear. */
export function queueMainApiKeySave(value) {
    const v = value == null ? '' : String(value);
    // A rendered mask is only a placeholder for the stored secret. Empty is a
    // real edit and must reach the backend so users can clear the key.
    if (v && (v.startsWith('\u2022\u2022') || v.includes('\u2026'))) return false;
    clearModelListCache();
    queueLLMSettingsSave({ api_key: v });
    return true;
}

async function drainLLMSettingsQueue() {
    // There is only ever one drain. Besides making the barrier deterministic,
    // this prevents an older failed snapshot from being restored behind a
    // newer same-field snapshot and then overwriting it on retry.
    let saved = false;
    while (Object.keys(pendingSettings).length > 0) {
        clearTimeout(settingsSaveTimer);
        settingsSaveTimer = null;

        const fields = pendingSettings;
        pendingSettings = {};
        const presetId = state.activePresetId ? String(state.activePresetId) : null;

        try {
            const presetSnapshot = presetId ? collectPresetSettings() : null;
            await API.saveSettings(fields);
            if (presetId) await API.updatePreset(presetId, presetSnapshot);
            saved = true;
        } catch (error) {
            // Newer edits accumulated while this snapshot was saving. They win
            // field-by-field when the failed snapshot is put back for retry.
            pendingSettings = { ...fields, ...pendingSettings };
            console.warn('Failed to autosave LLM settings:', error);
            showToast('Could not save settings: ' + error.message);
            return { ok: false, error, saved };
        }
    }
    return { ok: true, error: null, saved };
}

/** Persist queued edits immediately, preserving their active-preset target. */
export async function flushLLMSettingsSave({ strict = false } = {}) {
    clearTimeout(settingsSaveTimer);
    settingsSaveTimer = null;

    // Strict and debounced callers share the same drain and therefore observe
    // the same result. A background flush cannot consume an error and let a
    // simultaneous send continue with stale server settings.
    if (!settingsDrainInFlight) {
        const drain = drainLLMSettingsQueue();
        settingsDrainInFlight = drain;
        const clearDrain = () => {
            if (settingsDrainInFlight === drain) settingsDrainInFlight = null;
        };
        // Register both branches explicitly so cleanup never creates a second
        // unobserved rejected promise.
        void drain.then(clearDrain, clearDrain);
    }
    const result = await settingsDrainInFlight;
    if (!result.ok && strict) {
        throw new Error(`Settings could not be saved: ${result.error.message}`);
    }
    if (result.ok && result.saved) flashSettingsSavedTick();
    return result;
}

function pickerElements(profile) {
    const picker = modelPickers[profile];
    return {
        picker,
        input: el[picker.input],
        button: el[picker.button],
        menu: el[picker.menu],
    };
}

function setModelMenuOpen(profile, open) {
    const { input, button, menu } = pickerElements(profile);
    if (!menu) return;
    menu.hidden = !open;
    button?.setAttribute('aria-expanded', String(open));
    input?.setAttribute('aria-expanded', String(open));
}

function renderModelMenu(profile, models, emptyText = 'No models found') {
    const { input, menu } = pickerElements(profile);
    if (!menu) return;
    menu.innerHTML = '';
    if (!models || models.length === 0) {
        const empty = document.createElement('div');
        empty.className = 'model-picker-empty';
        empty.textContent = emptyText;
        menu.appendChild(empty);
        return;
    }
    const current = input?.value || '';
    models.forEach((m, i) => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'model-picker-item';
        btn.dataset.model = m;
        btn.textContent = m;
        btn.setAttribute('role', 'option');
        btn.id = `${profile}-model-picker-option-${i}`;
        if (m === current) btn.classList.add('active');
        menu.appendChild(btn);
    });
}

function closePicker(profile) {
    setModelMenuOpen(profile, false);
}

function selectPickerModel(profile, name) {
    const { input, picker } = pickerElements(profile);
    if (!input) return;
    input.value = name;
    if (profile === 'summary') {
        state.summaryApiModel = name;
        queueLLMSettingsSave({ summary_api_model: name });
    } else {
        state.apiModel = name;
        state.modelContextLength = picker.details[name] ?? null;
        queueLLMSettingsSave({ api_model: name });
        updateContextSizeWarning();
    }
    closePicker(profile);
}

function filterModels(profile, query) {
    const { picker } = pickerElements(profile);
    const q = query.trim().toLowerCase();
    if (!q) return picker.models;
    return picker.models.filter(m => m.toLowerCase().includes(q));
}

async function loadModels(profile) {
    const { picker, input } = pickerElements(profile);
    const requestId = ++picker.requestId;
    const body = await API.getModels(profile);
    if (requestId !== picker.requestId) return false;
    picker.models = body.models || [];
    picker.details = body.model_details || {};
    picker.loaded = true;
    if (profile === 'main') {
        state.modelDetails = picker.details;
        state.modelContextLength = picker.details[input?.value || ''] ?? null;
        updateContextSizeWarning();
    }
    return true;
}

// The menu for a name being typed. With nothing to offer it stays shut: a menu
// that only said so sat over whatever is under the box, which in the first-run
// setup is the Connect button the typed name was for. So does a menu whose one
// entry is the whole name already typed.
function openModelSearchResults(profile, query) {
    const matches = filterModels(profile, query);
    if (!matches.length || (matches.length === 1 && matches[0] === query.trim())) return closePicker(profile);
    renderModelMenu(profile, matches);
    setModelMenuOpen(profile, true);
}

async function fetchPickerModels(profile, { force = false, filter = '' } = {}) {
    const { picker, input, button, menu } = pickerElements(profile);
    if (!button || !input || !menu) return;
    if (!force && !filter && !menu.hidden) {
        closePicker(profile);
        return;
    }

    button.classList.add('spinning');
    try {
        await flushLLMSettingsSave({ strict: true });
        if (force || !picker.loaded) await loadModels(profile);
        if (filter) {
            openModelSearchResults(profile, filter);
        } else {
            renderModelMenu(profile, picker.models);
            setModelMenuOpen(profile, true);
        }
    } catch (e) {
        // Browse asked for the list, so it is told why there is none. A name
        // being typed did not: it only goes without suggestions.
        if (filter) return closePicker(profile);
        renderModelMenu(profile, [], 'Could not list models: ' + e.message);
        setModelMenuOpen(profile, true);
    } finally {
        button.classList.remove('spinning');
    }
}

function searchPickerModels(profile) {
    const { picker, input, menu } = pickerElements(profile);
    if (!input || !menu) return;
    clearTimeout(picker.searchTimer);
    const query = input.value;
    picker.searchTimer = setTimeout(async () => {
        const trimmed = query.trim();
        if (!trimmed) {
            closePicker(profile);
            return;
        }

        if (picker.loaded) {
            openModelSearchResults(profile, query);
            return;
        }

        await fetchPickerModels(profile, { filter: query });
    }, MODEL_SEARCH_DEBOUNCE_MS);
}

function clearPickerCache(profile) {
    const { picker } = pickerElements(profile);
    picker.requestId += 1;
    picker.loaded = false;
    picker.models = [];
    picker.details = {};
    closePicker(profile);
    if (profile === 'main') {
        state.modelDetails = {};
        state.modelContextLength = null;
    }
}

export const fetchModels = options => fetchPickerModels('main', options);
export const browseModels = () => fetchModels({ force: true });
export const browseSummaryModels = () => fetchPickerModels('summary', { force: true });
export const searchModelsFromInput = () => searchPickerModels('main');
export const searchSummaryModelsFromInput = () => searchPickerModels('summary');
export const closeModelMenu = () => closePicker('main');
export const closeSummaryModelMenu = () => closePicker('summary');
export const selectModelFromMenu = name => selectPickerModel('main', name);
export const selectSummaryModelFromMenu = name => selectPickerModel('summary', name);
export const clearModelListCache = () => clearPickerCache('main');
export const clearSummaryModelListCache = () => clearPickerCache('summary');

export async function testLLMConnection() {
    if (!el.testApi) return;
    try {
        await withBusy(el.testApi, 'Testing…', async () => {
            await flushLLMSettingsSave({ strict: true });
            const body = await API.testLLM();
            const reply = String(body.reply ?? '');
            showToast(reply.length > 120 ? `Connected · ${reply.slice(0, 120)}…` : `Connected · ${reply}`, 'success');
        });
    } catch (e) {
        showToast(e.message || 'Failed', 'error');
    }
}

// ═══════════════════════════════════════════════════════════════════════════
// API PRESETS
// ═══════════════════════════════════════════════════════════════════════════

function updatePresetButtonStates() {
    // Rename and Delete appear once there is a preset for them to act on.
    const hasActive = !!el.apiPreset?.value;
    if (el.presetDelete) el.presetDelete.hidden = !hasActive;
    if (el.presetRename) el.presetRename.hidden = !hasActive;
}

function renderPresetDropdown() {
    if (!el.apiPreset) return;
    const selected = el.apiPreset.value || (state.activePresetId ? String(state.activePresetId) : '');
    const selectedExists = state.apiPresets.some(p => String(p.id) === selected);
    el.apiPreset.innerHTML = '';

    // The picker appears once there is a preset to pick; until then it would
    // only say "(no presets)". Its placeholder labels "nothing selected" and
    // stays out of the menu so nobody can re-select nothing.
    el.apiPreset.hidden = state.apiPresets.length === 0;
    const placeholder = document.createElement('option');
    placeholder.value = '';
    placeholder.disabled = true;
    placeholder.textContent = 'Select preset…';
    placeholder.hidden = true;
    placeholder.selected = !selectedExists;
    el.apiPreset.appendChild(placeholder);

    for (const p of state.apiPresets) {
        const opt = document.createElement('option');
        opt.value = p.id;
        opt.textContent = p.name;
        opt.selected = String(p.id) === selected && selectedExists;
        el.apiPreset.appendChild(opt);
    }
    updatePresetButtonStates();
}

async function loadPresets() {
    try {
        state.apiPresets = await API.getPresets();
        renderPresetDropdown();
    } catch (e) { console.warn('Failed to load presets:', e); }
}

function applySettingsToUI(s) {
    const apiEndpoint = s.api_endpoint || '';
    const apiKeySet = s.api_key_set || false;
    state.apiModel    = s.api_model || '';
    state.activePresetId = s.active_api_preset || null;
    if (el.apiEndpoint) el.apiEndpoint.value = apiEndpoint;
    showEndpointFormat();
    if (el.apiKey) {
        el.apiKey.value = apiKeySet ? '\u2022\u2022\u2022\u2022\u2022\u2022\u2022\u2022' : '';
        el.apiKey.placeholder = apiKeySet ? 'Key saved (edit to change)' : 'sk-...';
    }
    if (el.apiModel) el.apiModel.value = state.apiModel;
    state.showContextTokenMeter = s.show_context_token_meter === '1';
    if (el.settingsContextMeterToggle) el.settingsContextMeterToggle.checked = state.showContextTokenMeter;
    state.useCharacterPrompts = s.use_character_prompts === '1';
    if (el.useCharacterPrompts) el.useCharacterPrompts.checked = state.useCharacterPrompts;
    state.extraRequestParams = s.extra_request_params || '';
    if (el.extraParams) {
        el.extraParams.value = state.extraRequestParams;
        markExtraParams();
    }
    // Auto Summaries config
    state.summaryApiEndpoint = s.summary_api_endpoint || '';
    state.summaryApiKeySet   = s.summary_api_key_set || false;
    state.summaryApiModel    = s.summary_api_model || '';
    state.summaryCapPct      = s.summary_cap_pct || '10';
    if (el.summaryEndpoint) el.summaryEndpoint.value = state.summaryApiEndpoint;
    if (el.summaryKey) {
        el.summaryKey.value = state.summaryApiKeySet ? '••••••••' : '';
        el.summaryKey.placeholder = state.summaryApiKeySet ? 'Key saved (edit to change)' : 'sk-...';
    }
    if (el.summaryModel) el.summaryModel.value = state.summaryApiModel;
    if (el.summaryCapInput) el.summaryCapInput.value = state.summaryCapPct;
    state.modelContextLength = state.modelDetails[state.apiModel] ?? null;
}

/**
 * Marks the Extra request parameters box when what it holds will not be sent:
 * buildChatPayload() merges a JSON object and leaves anything else out.
 */
export function markExtraParams() {
    let sendable;
    try {
        const extra = JSON.parse(el.extraParams.value);
        sendable = !!extra && typeof extra === 'object' && !Array.isArray(extra);
    } catch {
        sendable = !el.extraParams.value.trim();
    }
    el.extraParams.setAttribute('aria-invalid', String(!sendable));
}

/** Say on the API page when the endpoint gets Claude's format, which sends no samplers. */
export function showEndpointFormat() {
    const claude = isClaudeEndpoint(el.apiEndpoint?.value);
    if (el.apiEndpointHint) el.apiEndpointHint.textContent = claude ? 'Claude Messages API' : 'OpenAI-compatible';
    el.samplerCard?.classList.toggle('samplers-unsent', claude);
}

// Mirror _api_origin in llm.py. The server always decides which key to send.
function sharesMainOrigin() {
    const main = el.apiEndpoint?.value.trim();
    const endpoint = el.summaryEndpoint?.value.trim() || main;
    if (!URL.canParse(main) || !URL.canParse(endpoint)) return false;
    const url = new URL(endpoint);
    return ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password
        && url.origin === new URL(main).origin;
}

export function showSummaryFallbacks() {
    if (el.summaryEndpoint) el.summaryEndpoint.placeholder = el.apiEndpoint?.value.trim() || 'https://api.openai.com/v1';
    if (el.summaryModel) el.summaryModel.placeholder = el.apiModel?.value.trim() || 'model-name';
    if (el.summaryKey && !state.summaryApiKeySet) {
        el.summaryKey.placeholder = el.apiKey?.value && sharesMainOrigin()
            ? 'Using main API key' : 'Optional API key';
    }
}

export async function activatePreset(id) {
    if (!id) { updatePresetButtonStates(); return; }
    try {
        await flushLLMSettingsSave({ strict: true });
        const s = await API.activatePreset(id);
        clearModelListCache();
        applySettingsToUI(s);
        loadSamplerSettings(s);
        updateContextSizeWarning();
        state.activePresetId = id;
        if (el.apiPreset) el.apiPreset.value = String(id);
        updatePresetButtonStates();
    } catch (e) {
        showToast('Could not activate preset: ' + e.message);
        console.warn(e);
    }
}

/** Snapshot the page's sampler/extra state so it can be bundled into
 *  a preset alongside the connection fields. */
function collectPresetSettings() {
    const out = {
        api_endpoint: el.apiEndpoint?.value || '',
        api_key: el.apiKey?.value || '',
        api_model: el.apiModel?.value || '',
        context_max_tokens: el.settingsContextTokens?.value || '32768',
    };
    for (const [key, elName] of Object.entries(SAMPLER_FIELDS)) {
        if (el[elName]) out[key] = el[elName].value;
    }
    out.active_samplers = [...state.activeSamplers].join(',');
    out.extra_request_params = el.extraParams?.value || '';
    return out;
}

export async function createNewPreset() {
    const name = await promptDialog({ title: 'Save as preset', confirmLabel: 'Save' });
    if (!name || !name.trim()) return;
    try {
        await flushLLMSettingsSave({ strict: true });
        const created = await API.createPreset({
            name: name.trim(),
            ...collectPresetSettings(),
        });
        await loadPresets();
        if (created?.id && el.apiPreset) {
            await activatePreset(String(created.id));
        }
        showToast('Preset saved', 'success');
    } catch (e) {
        showToast(e?.message || 'Could not create preset');
        console.warn(e);
    }
}

export async function renamePreset() {
    const id = el.apiPreset?.value;
    if (!id) return;
    const preset = state.apiPresets.find(p => String(p.id) === id);
    const name = await promptDialog({
        title: 'Rename preset', value: preset?.name || '', confirmLabel: 'Rename',
    });
    if (!name || !name.trim() || name.trim() === preset?.name) return;
    try {
        await flushLLMSettingsSave({ strict: true });
        await API.updatePreset(id, { name: name.trim() });
        await loadPresets();
        showToast('Preset renamed', 'success');
    } catch (e) {
        showToast(e?.message || 'Could not rename preset');
        console.warn(e);
    }
}

export async function deletePreset() {
    const id = el.apiPreset?.value;
    if (!id) return;
    const preset = state.apiPresets.find(p => String(p.id) === id);
    if (!(await confirmDialog({ title: `Delete preset "${preset?.name || id}"?` }))) return;
    try {
        await flushLLMSettingsSave({ strict: true });
        await API.deletePreset(id);
        state.activePresetId = null;
        await loadPresets();
        showToast('Preset deleted', 'success');
    } catch (e) {
        showToast('Could not delete preset: ' + e.message);
        console.warn(e);
    }
}
