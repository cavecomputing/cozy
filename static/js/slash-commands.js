import { state, el } from './state.js';
import { autoResize, showToast, Flyouts, toggleSidebar, openSettingsSection } from './utils.js';
import { createNewChat, exportChat, startChatRename } from './chats.js';
import { clearDraft } from './drafts.js';
import { regenerateLastAssistantMessage } from './messages.js';
import { jumpToContextBoundary, setContextMeterVisible } from './context-meter.js';
import { matchPresetByName } from './preset-match.js';
import { activatePreset, flushLLMSettingsSave } from './llm-settings.js';
import { selectSystemPrompt } from './system-prompts.js';
import { selectPersona, toggleScenePersona, versionsInUse } from './personas.js';
import { personaTargets } from './persona-families.js';
import { selectCharacter } from './characters.js';
import { summarizerConfigured } from './summaries.js';

const COMMANDS = [
    { name: '/retry',  description: 'Regenerate the last assistant message', run: retryLastAssistant },
    { name: '/new',    description: 'Start a new chat for this character', run: newChat },
    { name: '/rename', description: 'Rename the current chat', run: renameCurrentChat },
    { name: '/export', description: 'Export the current chat', run: exportCurrentChat },
    { name: '/jump',   description: 'Jump to where the context window starts', run: jumpToContext },
    { name: '/meter',  description: 'Show or hide the context token meter', run: toggleMeter },
    { name: '/sidebar', description: 'Hide or show the character sidebar', run: toggleSidebar },
    { name: '/context', description: 'Set max context tokens: /context <tokens>', run: setContextTokens },
    { name: '/auto-summary', description: 'Turn auto summaries on or off: /auto-summary [on|off]', run: setAutoSummary },
    { name: '/prompt', description: 'Switch prompt preset: /prompt <name>', run: switchPromptPreset },
    { name: '/api',    description: 'Switch API preset: /api <name>', run: switchApiPreset },
    { name: '/persona', description: 'Switch persona: /persona <name>, or +<name> / -<name> for who else is in the chat', run: switchPersona },
    { name: '/char',   description: 'Switch character: /char <name>', run: switchCharacter },
    { name: '/settings', description: 'Open settings: /settings [page]', run: openSettingsPage },
];

// The commands that take a name, and where the menu finds the names to offer.
const NAME_SOURCES = {
    '/prompt':  { list: () => state.systemPrompts, run: switchPromptPreset, description: 'Switch prompt preset' },
    '/api':     { list: () => state.apiPresets, run: switchApiPreset, description: 'Switch API preset' },
    '/persona': { list: personaTargetsFor, run: switchPersona, description: 'Switch persona' },
    '/char':    { list: availableCharacters, run: switchCharacter, description: 'Switch character' },
    '/auto-summary': { list: () => [{ name: 'on' }, { name: 'off' }], run: setAutoSummary, description: 'Auto summaries for this chat' },
    '/settings': { list: settingsPages, run: openSettingsPage, description: 'Open settings' },
};

let menuEl = null;
let activeIndex = 0;
let visibleCommands = COMMANDS;

export function initSlashCommands() {
    if (!el.inputWrapper) return;
    menuEl = document.createElement('div');
    menuEl.id = 'slash-command-menu';
    menuEl.className = 'slash-command-menu';
    menuEl.hidden = true;
    menuEl.setAttribute('role', 'listbox');
    menuEl.setAttribute('aria-label', 'Slash commands');
    el.inputWrapper.appendChild(menuEl);
    menuEl.addEventListener('mousedown', e => {
        const item = e.target.closest('.slash-command-item');
        if (!item) return;
        e.preventDefault();
        runCommand(visibleCommands[parseInt(item.dataset.index, 10)]);
    });
    // The click that follows this mousedown would otherwise reach the
    // document-level outside-click handlers and shut a flyout a command just
    // opened — /rename being the one that needs it.
    menuEl.addEventListener('click', e => e.stopPropagation());
}

export function updateSlashCommands() {
    if (!menuEl || !el.userInput) return;
    const value = el.userInput.value;
    if (!value.startsWith('/')) {
        closeSlashCommands();
        return;
    }
    const q = value.trim().toLowerCase();
    visibleCommands = presetSuggestions(value) ?? COMMANDS.filter(cmd => cmd.name.startsWith(q));
    if (visibleCommands.length === 0) {
        closeSlashCommands();
        return;
    }
    activeIndex = Math.min(activeIndex, visibleCommands.length - 1);
    renderMenu();
}

/**
 * Name suggestions once a command token and a space are typed, e.g.
 * "/api loc" → the matching API presets. Each entry carries its full name
 * as `args` so picking it runs the switch without re-parsing the partial
 * text. Anything else (bare "/prompt", unknown command) is not ours: null
 * lets the caller fall back to the plain command list.
 */
function presetSuggestions(value) {
    const m = value.match(/^(\/\S+)\s([\s\S]*)$/);
    const key = m?.[1].toLowerCase();
    const source = NAME_SOURCES[key];
    if (!source) return null;
    // "/persona +Ne" and "-Ne" are offered the names too, keeping the sign.
    const typed = m[2].trim();
    const sign = key === '/persona' && /^[+-]/.test(typed) ? typed[0] : '';
    const partial = typed.slice(sign.length).toLowerCase();
    // A name is itself a valid query, version and all, so each edition of a
    // prompt gets its own row that selects that edition.
    return source.list(partial)
        .map(p => p?.name)
        .filter(name => typeof name === 'string' && name.toLowerCase().startsWith(partial))
        .slice(0, 8)
        .map(name => ({
            name: `${key} ${sign}${name}`,
            description: { '+': 'Bring into this chat', '-': 'Take out of this chat' }[sign] || source.description,
            args: sign + name,
            run: source.run,
        }));
}

export function closeSlashCommands() {
    if (menuEl) menuEl.hidden = true;
}

export function handleSlashKeydown(e) {
    if (!menuEl || menuEl.hidden) return false;
    if (e.key === 'ArrowDown') {
        e.preventDefault();
        activeIndex = (activeIndex + 1) % visibleCommands.length;
        renderMenu();
        return true;
    }
    if (e.key === 'ArrowUp') {
        e.preventDefault();
        activeIndex = (activeIndex - 1 + visibleCommands.length) % visibleCommands.length;
        renderMenu();
        return true;
    }
    if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        runCommand(visibleCommands[activeIndex]);
        return true;
    }
    if (e.key === 'Tab' && !e.shiftKey) {
        e.preventDefault();
        completeCommand(visibleCommands[activeIndex]);
        return true;
    }
    if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        closeSlashCommands();
        return true;
    }
    return false;
}

export function executeSlashCommand(rawText) {
    const text = rawText.trim();
    const token = text.split(/\s+/, 1)[0].toLowerCase();
    const command = COMMANDS.find(cmd => cmd.name === token);
    if (!command) return false;
    runCommand(command, text.slice(token.length));
    return true;
}

function renderMenu() {
    if (el.chatFlyout) {
        el.chatFlyout.hidden = true;
        el.chatFlyoutBtn?.setAttribute('aria-expanded', 'false');
    }
    if (el.memoryFlyout) {
        el.memoryFlyout.hidden = true;
        el.memoryFlyoutBtn?.setAttribute('aria-expanded', 'false');
    }
    menuEl.innerHTML = '';
    visibleCommands.forEach((cmd, index) => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = `slash-command-item${index === activeIndex ? ' active' : ''}`;
        button.dataset.index = String(index);
        button.setAttribute('role', 'option');
        button.setAttribute('aria-selected', String(index === activeIndex));
        const name = document.createElement('span');
        name.className = 'slash-command-name';
        name.textContent = cmd.name;
        const description = document.createElement('span');
        description.className = 'slash-command-description';
        description.textContent = cmd.description;
        button.append(name, description);
        menuEl.appendChild(button);
    });
    menuEl.hidden = false;
}

function resetComposer() {
    if (!el.userInput) return;
    el.userInput.value = '';
    autoResize(el.userInput);
    clearDraft();
    closeSlashCommands();
}

/**
 * Fill the composer with the highlighted row without running it. A command
 * that takes a name gets its space too, so the names are offered straight away.
 */
function completeCommand(command) {
    el.userInput.value = command.name + (NAME_SOURCES[command.name] ? ' ' : '');
    activeIndex = 0;
    // The input handler re-filters the menu, resizes the box and saves the draft.
    el.userInput.dispatchEvent(new Event('input'));
}

function runCommand(command, args) {
    if (!command) return;
    // Suggestion entries carry their full preset name; plain menu selections
    // take whatever was typed after the command token before resetComposer().
    if (args === undefined) args = command.args ?? (el.userInput?.value || '').slice(command.name.length);
    resetComposer();
    command.run(args);
}

function retryLastAssistant() {
    regenerateLastAssistantMessage();
}

async function newChat() {
    if (!state.activeCharacter) return showToast('Select a character first', 'warning');
    await createNewChat(true, false);
}

function exportCurrentChat() {
    if (!state.activeChat) return showToast('Select a chat first', 'warning');
    exportChat(state.activeChat.id);
}

function renameCurrentChat() {
    if (!state.activeChat) return showToast('Select a chat first', 'warning');
    // The rename input is an inline swap inside the chat list, so the flyout
    // holding that list has to be open for it to be visible at all.
    Flyouts.closeAllExcept('chat');
    el.chatFlyout.hidden = false;
    el.chatFlyoutBtn?.setAttribute('aria-expanded', 'true');
    const li = el.flyoutChatList?.querySelector(`.chat-item[data-chat-id="${state.activeChat.id}"]`);
    if (li) startChatRename(li, state.activeChat);
}

function jumpToContext() {
    if (!jumpToContextBoundary()) showToast('The whole chat fits in the context window', 'info');
}

function toggleMeter() {
    const visible = !state.showContextTokenMeter;
    setContextMeterVisible(visible);
    showToast(visible ? 'Context token meter shown' : 'Context token meter hidden', 'info');
}

function contextLabel(tokens) {
    return tokens > 0 ? `${tokens.toLocaleString()} tokens` : 'unlimited';
}

/**
 * Write the number into Settings → API's Max context tokens and let that
 * field's own input handler save it to the active API preset and refresh the
 * warning and meter. "16k" is accepted as shorthand for 16384.
 */
async function setContextTokens(args) {
    const typed = String(args).trim();
    const modelWindow = state.modelContextLength;
    if (!typed) {
        const current = parseInt(el.settingsContextTokens?.value || state.contextMaxTokens, 10) || 0;
        const model = modelWindow ? ` The model's window is ~${modelWindow.toLocaleString()}.` : '';
        return showToast(`Max context: ${contextLabel(current)}.${model}`, 'info');
    }
    const m = typed.match(/^(\d+)(k?)$/i);
    if (!m) return showToast('Give a number of tokens, such as /context 16384 or /context 16k', 'warning');
    const tokens = parseInt(m[1], 10) * (m[2] ? 1024 : 1);
    el.settingsContextTokens.value = String(tokens);
    el.settingsContextTokens.dispatchEvent(new Event('input'));
    // A failed save has already toasted.
    if (!(await flushLLMSettingsSave()).ok) return;
    if (modelWindow && tokens > modelWindow * 0.9) {
        return showToast(`Max context: ${contextLabel(tokens)}. This may exceed the model's window (~${modelWindow.toLocaleString()}).`, 'warning');
    }
    showToast(`Max context: ${contextLabel(tokens)}`, 'success');
}

/**
 * Flip the memory flyout's per-chat toggle and let its change handler do the
 * rest, backfill included. With no argument it toggles, as /meter does.
 */
function setAutoSummary(args) {
    const chat = state.activeChat;
    if (!chat) return showToast('Select a chat first', 'warning');
    const word = String(args).trim().toLowerCase();
    if (word && word !== 'on' && word !== 'off') return showToast('Use /auto-summary on or /auto-summary off', 'warning');
    const on = word ? word === 'on' : !chat.summary_enabled;
    if (on === !!chat.summary_enabled) return showToast(`Auto summaries are already ${word} for this chat`, 'info');
    el.summaryToggle.checked = on;
    el.summaryToggle.dispatchEvent(new Event('change'));
    if (on && !summarizerConfigured()) {
        return showToast('Auto summaries on for this chat, but no summarizer is set up yet: see Settings → Summaries', 'warning');
    }
    showToast(`Auto summaries ${on ? 'on' : 'off'} for this chat`, 'success');
}

/** Keep the not-found toast readable no matter how many presets exist. */
function candidateNames(candidates) {
    return candidates.length > 6 ? `${candidates.slice(0, 6).join(', ')}, …` : candidates.join(', ');
}

/** Match `raw` against `list` and toast a helpful message when none is chosen. */
function resolveTarget(list, raw, { empty, currentLabel, currentName, kind, plural }) {
    const { preset, error, candidates } = matchPresetByName(list, raw);
    if (preset) return preset;
    if (candidates.length === 0) { showToast(empty, 'warning'); return null; }
    if (error === 'missing') {
        showToast(`Current ${currentLabel}: ${currentName || 'none'}. Available: ${candidateNames(candidates)}`, 'info');
    } else if (error === 'ambiguous') {
        showToast(`Multiple ${plural} match "${String(raw).trim()}": ${candidateNames(candidates)}`, 'warning');
    } else {
        showToast(`No ${kind} matches "${String(raw).trim()}". Available: ${candidateNames(candidates)}`, 'warning');
    }
    return null;
}

function switchPromptPreset(args) {
    const active = state.systemPrompts.find(p => p.id === state.activeSystemPromptId);
    const preset = resolveTarget(state.systemPrompts, args, {
        empty: 'No prompt presets yet. Create one in Settings → Prompt',
        currentLabel: 'prompt',
        currentName: active?.name,
        kind: 'prompt preset',
        plural: 'prompt presets',
    });
    if (!preset) return;
    selectSystemPrompt(preset.id);
    if (el.syspromptSelect) el.syspromptSelect.value = String(preset.id);
    showToast(`Prompt preset: ${preset.name}`, 'success');
}

async function switchApiPreset(args) {
    const active = state.apiPresets.find(p => String(p.id) === String(state.activeConnectionId));
    const preset = resolveTarget(state.apiPresets, args, {
        empty: 'No API presets yet. Create one in Settings → API',
        currentLabel: 'API preset',
        currentName: active?.name,
        kind: 'API preset',
        plural: 'API presets',
    });
    if (!preset) return;
    await activatePreset(String(preset.id));
    // activatePreset toasts on failure, so confirm only a real switch.
    if (String(state.activeConnectionId) === String(preset.id)) {
        showToast(`API preset: ${preset.name}`, 'success');
    }
}

/** The names /persona takes once `typed` is typed: personas, and the versions of one that has several. */
function personaTargetsFor(typed) {
    return personaTargets(state.personas, versionsInUse(), typed);
}

function switchPersona(args) {
    // "+Nell" brings a persona into the chat beside you, "-Nell" takes them out.
    const sign = /^\s*([+-])/.exec(args || '')?.[1];
    const query = sign ? args.trim().slice(1) : args;
    const target = resolveTarget(personaTargetsFor(query), query, {
        empty: 'No personas yet. Create one from the persona menu',
        currentLabel: 'persona',
        currentName: state.activePersona?.name,
        kind: 'persona',
        plural: 'personas',
    });
    if (!target) return;
    const { name, persona } = target;
    if (sign) {
        if (!state.activeChat) return showToast('Open a chat first', 'warning');
        if (persona.family_id === state.activePersona?.family_id) return showToast(`${persona.name} is speaking, so is in this chat already`, 'info');
        const inChat = (state.activeChat.scene_persona_ids || []).includes(persona.id);
        if (inChat !== (sign === '+')) toggleScenePersona(persona);
        return showToast(`${name} ${sign === '+' ? 'is in' : 'left'} this chat`, 'success');
    }
    selectPersona(persona);
    showToast(`Persona: ${name}`, 'success');
}

/** Cards whose PNG has gone missing can't be opened, so they are never offered. */
function availableCharacters() {
    return state.characters.filter(c => !c.missing);
}

async function switchCharacter(args) {
    const preset = resolveTarget(availableCharacters(), args, {
        empty: 'No characters yet. Create or import one first',
        currentLabel: 'character',
        currentName: state.activeCharacter?.name,
        kind: 'character',
        plural: 'characters',
    });
    if (!preset) return;
    // Re-selecting reloads the chat and would cut off a reply mid-stream.
    if (preset.id === state.activeCharacter?.id) return showToast(`Already chatting with ${preset.name}`, 'info');
    await selectCharacter(preset.id);
}

/** The settings nav's own pages. */
function settingsPages() {
    return [...el.settingsNav.querySelectorAll('.settings-nav-item')]
        .map(button => ({ name: button.querySelector('span').textContent, button }));
}

/**
 * Open Settings, then click the named page's nav item so it opens exactly as
 * a tap would, drilling into the page on phones.
 */
function openSettingsPage(args) {
    const typed = String(args).trim();
    const { preset: page, error, candidates } = matchPresetByName(settingsPages(), typed);
    if (typed && !page) {
        return showToast(
            error === 'ambiguous'
                ? `Multiple settings pages match "${typed}": ${candidates.join(', ')}`
                : `No settings page matches "${typed}". Pages: ${candidates.join(', ')}`,
            'warning'
        );
    }
    openSettingsSection(page?.button.dataset.section ?? null);
}
