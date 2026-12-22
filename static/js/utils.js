import { state, el, llm, SEND_SVG, STOP_SVG } from './state.js';
import { API } from './api.js';

// ═══════════════════════════════════════════════════════════════════════════
// UTILITY
// ═══════════════════════════════════════════════════════════════════════════

/**
 * The shell breakpoint: a phone-narrow window, or a touch screen too short for
 * the desktop shell, as a phone on its side is. There the sidebar, the modals
 * and the composer flyouts all switch to their mobile arrangement. The media
 * attribute that loads mobile.css in index.html and login.html repeats it.
 */
export const MOBILE_SHELL_QUERY = '(max-width: 768px), (max-height: 500px) and (hover: none)';
export function autoResize(textarea) {
    // The 'auto' pass briefly lengthens the chat, clamping scrollTop.
    keepChatBottom(() => {
        textarea.style.height = 'auto';
        textarea.style.height = `${textarea.scrollHeight}px`;
    });
}

/**
 * Run a change that shortens or lengthens the chat from below, such as the
 * composer growing or the keyboard coming up, keeping the gap to the chat's
 * bottom, so the newest messages ride up with the composer.
 */
export function keepChatBottom(change) {
    const chat = el.chatHistory;
    const fromBottom = chat.scrollHeight - chat.scrollTop - chat.clientHeight;
    change();
    const scrollTop = chat.scrollHeight - chat.clientHeight - fromBottom;
    if (Math.abs(chat.scrollTop - scrollTop) >= 1) chat.scrollTop = scrollTop;
}

export function sanitize(text) {
    const d = document.createElement('div');
    d.textContent = text;
    return d.innerHTML;
}

/** The fields of `after` that differ from `before`. A save sends these alone,
 *  so it leaves the others as the server has them now. */
export function changedFields(before, after) {
    return Object.fromEntries(Object.entries(after)
        .filter(([key, value]) => JSON.stringify(value) !== JSON.stringify(before[key])));
}

export function getInitials(name) {
    return (name || '?').trim().substring(0, 2).toUpperCase();
}

export function downloadUrl(url, filename) {
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
}

/** Trigger a browser download for an in-memory text or JSON string. */
export function downloadText(text, filename, type = 'text/plain') {
    const url = URL.createObjectURL(new Blob([text], { type }));
    downloadUrl(url, filename);
    URL.revokeObjectURL(url);
}

export function sanitizeFilename(name) {
    return (name || '').replace(/[\\/:*?"<>|]/g, '_');
}

/** Matches the chatStamp() default name given to new chats. */
export const DEFAULT_CHAT_NAME_RE = /^\d{4}-\d{2}-\d{2}:\d{2}-\d{2}-\d{2}$/;

/** User-facing chat name: the stored name, with a fallback for unnamed chats. */
export function displayChatName(chat) {
    const name = (chat?.name || '').trim();
    if (!name) return 'New chat';
    // An unrenamed chat keeps chatStamp()'s name on disk and shows it as a date.
    if (DEFAULT_CHAT_NAME_RE.test(name)) {
        const [year, month, day, hour, minute] = name.split(/[-:]/).map(Number);
        const format = year === new Date().getFullYear() ? STAMP_FORMATS.dayTime : STAMP_FORMATS.full;
        return format.format(new Date(year, month - 1, day, hour, minute));
    }
    return name;
}

// Built once: a formatter per message cost a long chat about 13 ms to open.
const STAMP_FORMATS = {
    time: new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' }),
    dayTime: new Intl.DateTimeFormat(undefined, {
        month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
    }),
    date: new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', year: 'numeric' }),
    full: new Intl.DateTimeFormat(undefined, {
        month: 'short', day: 'numeric', year: 'numeric', hour: 'numeric', minute: '2-digit',
    }),
};

/**
 * A database timestamp (UTC, no zone marker) as a Date, or now when there is
 * none. SQLite writes a space between the date and the time; the T makes it
 * the one format every engine has to parse.
 */
export function parseDbStamp(utc) {
    return utc ? new Date(utc.replace(' ', 'T') + 'Z') : new Date();
}

/** The whole local date and time, for a tooltip behind a shortStamp(). */
export function fullStamp(date) {
    return STAMP_FORMATS.full.format(date);
}

/** A date as briefly as still says which day: the time today, no year this year, no time before. */
export function shortStamp(date, now = new Date()) {
    if (date.getFullYear() !== now.getFullYear()) return STAMP_FORMATS.date.format(date);
    if (date.toDateString() !== now.toDateString()) return STAMP_FORMATS.dayTime.format(date);
    return STAMP_FORMATS.time.format(date);
}

const relativeTime = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' });
// "5h ago" for the Recent menu, where a long name has to share the row.
const narrowRelativeTime = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto', style: 'narrow' });
// Each unit, and how many of it make the next one up.
const RELATIVE_UNITS = [[60, 'second'], [60, 'minute'], [24, 'hour'], [7, 'day'], [4.35, 'week'], [12, 'month'], [Infinity, 'year']];

/** How long ago a date was, in the largest unit that fits: "3 hours ago", "yesterday",
 *  or "3h ago" when `narrow`. */
export function timeAgo(date, now = new Date(), narrow = false) {
    // Never "in 3 seconds": a server clock a little ahead is not the future.
    let amount = Math.min(0, date - now) / 1000;
    for (const [size, unit] of RELATIVE_UNITS) {
        if (Math.abs(amount) < size) return (narrow ? narrowRelativeTime : relativeTime).format(Math.trunc(amount), unit);
        amount /= size;
    }
}

/** Local timestamp used to name new chats: "2026-03-22:20-06-42" */
export function chatStamp() {
    const now = new Date();
    const yyyy = String(now.getFullYear());
    const MM   = String(now.getMonth() + 1).padStart(2, '0');
    const dd   = String(now.getDate()).padStart(2, '0');
    const hh   = String(now.getHours()).padStart(2, '0');
    const mm   = String(now.getMinutes()).padStart(2, '0');
    const ss   = String(now.getSeconds()).padStart(2, '0');
    return `${yyyy}-${MM}-${dd}:${hh}-${mm}-${ss}`;
}

/**
 * Fill in the SillyTavern-style variables a card, a persona or a message may
 * carry: the two names, a few card fields, the time and a random pick.
 * @param {string} text
 * @param {object} context — { user, char, personality, scenario, description,
 *                             persona, mesExamples }; a field left out fills
 *                             its variable with nothing
 * @returns {string} the resolved string
 */
export function resolveTemplateVariables(text, context) {
    if (!text) return '';
    // Values go in through functions: a replacement string reads "$&", "$'"
    // and "$$" in a card or message as patterns, and "$'" pasted the rest of
    // the prompt in its place.
    return text
        .replace(/\{\{user\}\}/gi,           () => context.user || '')
        .replace(/\{\{char\}\}/gi,           () => context.char || '')
        .replace(/\{\{personality\}\}/gi,    () => context.personality || '')
        .replace(/\{\{scenario\}\}/gi,       () => context.scenario || '')
        .replace(/\{\{description\}\}/gi,    () => context.description || '')
        .replace(/\{\{persona\}\}/gi,        () => context.persona || '')
        .replace(/\{\{mesExamples\}\}/gi,    () => context.mesExamples || '')
        .replace(/\{\{time\}\}/gi,           () => new Date().toLocaleTimeString())
        .replace(/\{\{date\}\}/gi,           () => new Date().toLocaleDateString())
        // SillyTavern's macro for the time since the last message. Cozy keeps
        // no such clock, so it reads as 0 rather than reaching the model as
        // braces, which is what a variable not listed here does.
        .replace(/\{\{idle_duration\}\}/gi,  () => '0')
        .replace(/\{\{random:([^}]+)\}\}/gi, (_, choices) => {
            const arr = choices.split(',').map(s => s.trim());
            return arr[Math.floor(Math.random() * arr.length)] || '';
        })
        .replace(/\n{3,}/g, '\n\n')
        .trim();
}

// ═══════════════════════════════════════════════════════════════════════════
// TOAST NOTIFICATIONS
// ═══════════════════════════════════════════════════════════════════════════
const toastKinds = {
    error:   { label: 'Error',   path: 'M12 3a9 9 0 1 0 0 18 9 9 0 1 0 0-18 M12 8v5m0 3v.1' },
    warning: { label: 'Warning', path: 'M10.3 4a2 2 0 0 1 3.4 0l8 14a2 2 0 0 1-1.7 3H4a2 2 0 0 1-1.7-3z M12 10v4m0 3v.1' },
    success: { label: 'Success', path: 'M4 12l5 5L20 6' },
    info:    { label: 'Info',    path: 'M12 3a9 9 0 1 0 0 18 9 9 0 1 0 0-18 M12 11v5m0-9v.1' },
};

export function showToast(message, type = 'error', duration = 5000, action = null) {
    const container = document.getElementById('toast-container');
    const toast = document.createElement('div');
    toast.className = `toast ${type}`;
    toast.setAttribute('role', type === 'error' || type === 'warning' ? 'alert' : 'status');
    const { label, path } = toastKinds[type];
    toast.innerHTML = `
        <div class="toast-heading">
            <svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" fill="none"
                 stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                <path d="${path}"/>
            </svg>
            ${label}
        </div>`;
    const body = document.createElement('div');
    body.textContent = message;
    toast.appendChild(body);
    if (action) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'toast-action';
        btn.textContent = action.label;
        btn.addEventListener('click', () => action.onClick());
        toast.appendChild(btn);
    }
    // A click anywhere on the toast dismisses it, so it has no close button.
    // Keyboard and screen reader users need none either: the toast is read
    // out as it comes, covers nothing that focus can't reach, and leaves on
    // its own timer. The click stops there so that
    // document-level outside-click closers (settings flyout, popovers) don't
    // read it as a click away from the panel the toast sits over — or from
    // the one an action button just opened.
    toast.onclick = e => {
        e.stopPropagation();
        toast.remove();
    };
    // The press leaves focus where it is. Taking it from a field being typed
    // in would drop a phone's keyboard, and close the full-screen editor.
    toast.onmousedown = e => e.preventDefault();
    container.appendChild(toast);
    // Its time is time on screen. Counted from now, a failure raised while the
    // tab was hidden was gone before anyone came back to read it.
    const expire = () => setTimeout(() => { toast.remove(); }, duration);
    if (document.hidden) document.addEventListener('visibilitychange', expire, { once: true });
    else expire();
    return toast;
}

let savedTickTimer = null;

/**
 * Flash the "Saved" tick in the settings footer after an autosave.
 *
 * Every settings page saves silently as you edit, so the tick is the only
 * confirmation any of them gives. It lives in the footer the pages share, so
 * one copy serves all of them; call it wherever a page's own autosave succeeds.
 */
export function flashSettingsSavedTick() {
    if (!el.settingsSavedTick) return;
    el.settingsSavedTick.textContent = 'Saved';
    el.settingsSavedTick.classList.add('visible');
    clearTimeout(savedTickTimer);
    savedTickTimer = setTimeout(() => el.settingsSavedTick?.classList.remove('visible'), 1600);
}

/**
 * Run `work` with `btn` showing that it is busy, and put the button back
 * afterwards whether the work succeeded or threw.
 *
 * Three shapes of button, one call: a text button swaps its own label for
 * `busyLabel`, an icon button with a `.settings-action-label` swaps that
 * instead, and an icon-only button spins its glyph. Every one of them is
 * disabled and marked `aria-busy` for the duration, so a screen reader is
 * told the same thing the spinner says.
 *
 * The button's prior disabled state is restored rather than assumed false —
 * some buttons are disabled by their own state machine and must stay that way.
 */
export async function withBusy(btn, busyLabel, work) {
    if (!btn) return work();
    // Every touch of the button is optional. The indicator is cosmetic, so it
    // must never be the reason the work it wraps fails — a button missing a
    // label span, or a partial element, degrades to a quieter state instead.
    const label = btn.querySelector?.('.settings-action-label')
        || (btn.children?.length === 0 ? btn : null);
    const original = label ? label.textContent : null;
    const wasDisabled = btn.disabled;
    const swapsLabel = Boolean(label && busyLabel);

    btn.disabled = true;
    btn.setAttribute?.('aria-busy', 'true');
    if (swapsLabel) label.textContent = busyLabel;
    else btn.classList?.add('spinning');

    try {
        return await work();
    } finally {
        btn.disabled = wasDisabled;
        btn.removeAttribute?.('aria-busy');
        if (swapsLabel) label.textContent = original;
        else btn.classList?.remove('spinning');
    }
}

let apiNotice = null;

export function showApiNotice() {
    apiNotice?.remove();
    apiNotice = showToast(
        'No API configured. Connect an endpoint and choose a model to start chatting.',
        'warning',
        5000,
        { label: 'Open API Settings', onClick: () => openSettingsSection('api') },
    );
}

/** Take the no-API notice down once Settings, the place it points to, is open. */
export function dismissApiNotice() {
    apiNotice?.remove();
    apiNotice = null;
}

/** Open Settings (closing other flyouts cleanly) and navigate to `section`. */
export function openSettingsSection(section = null) {
    Flyouts.closeAllExcept('settings');
    if (section) state.settingsSection = section;
    if (el.settingsFlyout?.hidden !== false) el.settingsBtn?.click();
    if (section) document.querySelector(`.settings-nav-item[data-section="${section}"]`)?.click();
}

export function scrollToBottom() {
    el.chatHistory.scrollTop = el.chatHistory.scrollHeight;
    state.autoScroll = true;
}

export function maybeScrollToBottom() {
    if (state.autoScroll) scrollToBottom();
}

/**
 * Show the jump button while the chat sits well above its bottom. A reply
 * being followed trails its newest lines by a little as it glides, so the
 * button waits while one is under way and followed.
 */
export function updateScrollButton() {
    const chat = el.chatHistory;
    const fromBottom = chat.scrollHeight - chat.scrollTop - chat.clientHeight;
    el.scrollToBottomBtn?.classList.toggle('visible',
        fromBottom >= 60 && !(state.autoScroll && llm.abortController));
}

// A streaming reply's follow eases the view down to the new bottom instead of
// jumping there on every draw: each frame covers a share of the way left, so
// the chat glides at the pace the text arrives. The positions it writes are
// kept, since a scroll event can arrive after the reader has taken over and
// report one of them; the scroll listener must not count those as the reader's.
const GLIDE_MS = 60;   // time constant: about two thirds of the way in this long
const glideWrites = [];
let glideFrame = 0;
let glideAt = 0;

export function glideToBottom() {
    if (!state.autoScroll) return;
    if (globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches) {
        scrollToBottom();
        return;
    }
    if (glideFrame) return;
    glideAt = performance.now();
    glideFrame = requestAnimationFrame(glide);
}

function glide(now) {
    glideFrame = 0;
    const chat = el.chatHistory;
    const gap = chat.scrollHeight - chat.clientHeight - chat.scrollTop;
    if (!state.autoScroll || !(gap >= 1)) return;
    const step = gap * (1 - Math.exp(-Math.max(0, now - glideAt) / GLIDE_MS));
    glideAt = now;
    chat.scrollTop += gap - step < 1 ? gap : Math.max(1, step);
    glideWrites.push(chat.scrollTop);
    if (glideWrites.length > 8) glideWrites.shift();
    glideFrame = requestAnimationFrame(glide);
}

/** Whether the chat sits where the glide last put it, rather than where the reader did. */
export function atGlidePosition(scrollTop) {
    return glideWrites.some(top => Math.abs(top - scrollTop) < 1);
}

/**
 * End the generation in flight at the user's request. A reply the server has
 * been asked for is the server's to stop: it keeps what has arrived, and the
 * stream this page is reading ends with that. Before then only this page is
 * waiting, on a memory update or a save, and it stops waiting.
 */
export function stopGeneration() {
    if (!llm.abortController) return;
    llm.stopRequested = true;
    if (llm.replyChatId) {
        API.stopReply(llm.replyChatId, llm.generationId).catch(err => showToast('Could not stop the reply: ' + err.message));
    } else {
        llm.abortController.abort();
    }
}

/** Claim the single generation slot before an async preflight can yield. */
export function beginGeneration() {
    if (state.loadingChat || llm.generationActive) return false;
    llm.generationActive = true;
    llm.failureShownFor = null;
    return true;
}

/**
 * Name the open character on the tab, so that two Cozy tabs can be told
 * apart, behind a dot while a reply that ended with the tab hidden is `unseen`.
 */
export function updateTabTitle(unseen = false) {
    const name = state.activeCharacter?.name;
    document.title = `${unseen ? '● ' : ''}${name ? `${name} · ` : ''}Cozy`;
}

/** Release the generation slot on every success, failure and abort path. */
export function endGeneration() {
    if (document.hidden) updateTabTitle(true);
    llm.abortController = null;
    llm.stopRequested = false;
    llm.replyChatId = null;
    llm.generationId = null;
    llm.generationActive = false;
    setSendButtonMode('send');
    updateComposerState();
}

export function setSendButtonMode(mode) {
    const isStop = mode === 'stop';
    el.sendBtn.innerHTML = isStop ? STOP_SVG : SEND_SVG;
    el.sendBtn.title = isStop ? 'Stop generation' : 'Send message';
    el.sendBtn.setAttribute('aria-label', el.sendBtn.title);
    el.sendBtn.classList.toggle('stop-mode', isStop);
}

function activeChatLabel() {
    return displayChatName(state.activeChat);
}

function activeLorebookLabel() {
    const chat = state.activeChat;
    if (!chat) return 'Book';
    if (chat.active_lorebook_embedded) {
        const charName = state.activeCharacter?.name || 'Character';
        return `${charName}'s book`;
    }
    if (chat.active_lorebook_id != null) {
        const book = state.lorebooks.find(b => b.id === chat.active_lorebook_id);
        return book?.name || 'Missing book';
    }
    return 'None';
}

function updateComposerContextControls(hasChat, hasCharacter) {
    if (el.chatFlyoutBtn) {
        const label = hasChat ? activeChatLabel() : 'Chats';
        el.chatFlyoutBtn.disabled = !hasChat;
        el.chatFlyoutBtn.title = hasChat ? `Chats: ${label}` : 'Select a character to manage chats';
        el.chatFlyoutBtn.setAttribute(
            'aria-label',
            hasChat ? `Open chats. Current chat: ${label}` : 'Select a character to manage chats'
        );
        if (!hasChat) Flyouts.close('chat');
    }

    if (el.memoryFlyoutBtn) {
        const label = hasChat ? activeLorebookLabel() : 'Memory';
        el.memoryFlyoutBtn.disabled = !hasChat;
        el.memoryFlyoutBtn.title = hasChat
            ? `Memory: Author's Note, Auto Summary & lorebook (${label})`
            : (hasCharacter ? 'Create or select a chat to use memory' : 'Select a character to use memory');
        el.memoryFlyoutBtn.setAttribute('aria-label', el.memoryFlyoutBtn.title);
        if (!hasChat) Flyouts.close('memory');
    }
}

/**
 * Put the cursor in the composer, ready to type. Not on a touch device, where
 * focusing throws up the keyboard over the conversation before it was asked
 * for. Returns whether it did.
 */
export function focusComposer() {
    if (el.userInput.disabled || window.matchMedia('(pointer: coarse)').matches) return false;
    el.userInput.focus({ preventScroll: true });
    return true;
}

export function updateComposerState() {
    if (!el.userInput || !el.sendBtn) return;
    const hasChat = !!state.activeCharacter && !!state.activeChat;
    const hasCharacter = !!state.activeCharacter;
    el.inputContainer?.classList.toggle('composer-no-character', !hasCharacter);
    el.userInput.disabled = !hasChat || !!state.loadingChat;
    if (hasChat) {
        const name = state.activeCharacter?.name || 'this character';
        // The composer is barely 200px wide on a phone, where the slash hint
        // wraps to a line the one-row textarea has no height to show.
        const hint = window.matchMedia(MOBILE_SHELL_QUERY).matches ? '' : ' (type / for commands)';
        el.userInput.placeholder = llm.abortController
            ? 'Generating response...'
            : `Message ${name}...${hint}`;
    } else if (state.activeCharacter) {
        el.userInput.placeholder = 'Create or select a chat to start messaging';
    } else {
        el.userInput.placeholder = state.characters.length === 0
            ? 'Create a character to start chatting'
            : 'Select a character to start chatting';
    }
    if (!llm.abortController) el.sendBtn.disabled = el.userInput.disabled;
    updateComposerContextControls(hasChat, hasCharacter);
}

export function showEmptyState(title, text, showCreate = false) {
    if (!el.emptyState) return;
    if (el.emptyStateTitle) el.emptyStateTitle.textContent = title;
    if (el.emptyStateText) el.emptyStateText.textContent = text;
    // A class rather than the button's hidden: on the phone the composer
    // goes too, and a rule asking whether the button somewhere inside the
    // chat is hidden had Safari search the whole chat at every hidden change.
    el.mainContent.classList.toggle('library-empty', showCreate);
    el.emptyState.hidden = false;
}

export function hideEmptyState() {
    if (!el.emptyState) return;
    el.emptyState.hidden = true;
    el.mainContent.classList.remove('library-empty');
}

const nameCollator = new Intl.Collator(undefined, { sensitivity: 'base', numeric: true });

/**
 * Sidebar order: archived last, pinned first, then by name the way a person
 * alphabetises — case and accents ignored, "Bot 2" before "Bot 10". Equal
 * names fall back to id so the order never depends on what the server sent.
 */
export function compareCharacters(a, b) {
    return (a.archived - b.archived) || (b.pinned - a.pinned)
        || nameCollator.compare(a.name, b.name) || a.id - b.id;
}

/**
 * The sidebar's Recent block: the five characters chatted with most lately,
 * newest first, from a map of character id to when you last wrote to them.
 * Empty while the list is short enough to see whole, where Recent would only
 * repeat it. Archived and missing characters never appear.
 */
export function recentCharacters(chars, lastChatAt) {
    const listed = chars.filter(c => !c.archived && !c.missing);
    if (listed.length <= 12) return [];
    return listed.filter(c => lastChatAt.has(c.id))
        .sort((a, b) => lastChatAt.get(b.id).localeCompare(lastChatAt.get(a.id)))
        .slice(0, 5);
}

/**
 * The chats that branch at one message, each with the message to land on: the
 * chat the forks were cut from, then the forks in list order. Empty when
 * nothing branches there. A message either is where this chat was itself cut
 * from its parent, so its branches are the parent's, or is one that forks were
 * cut from. A parent that has since been deleted has no branches to offer.
 */
export function branchesAt(chats, chatId, msgId) {
    const here = chats.find(c => c.id === chatId);
    const cutHere = here?.fork_msg_id === msgId && chats.some(c => c.id === here.parent_chat_id);
    const rootId = cutHere ? here.parent_chat_id : chatId;
    const rootMsgId = cutHere ? here.parent_msg_id : msgId;
    const forks = chats.filter(c => c.parent_chat_id === rootId
        && c.parent_msg_id === rootMsgId && c.fork_msg_id);
    return forks.length
        ? [{ chatId: rootId, msgId: rootMsgId }, ...forks.map(c => ({ chatId: c.id, msgId: c.fork_msg_id }))]
        : [];
}

// Server-side thumbnail tiers (see thumbs.py). SM covers every circular
// avatar; LG supplies the expanded message avatar.
export const AVATAR = { SM: 128, LG: 1024 };

/**
 * Rewrite an avatar URL to request a downscaled copy.
 * Leaves anything that isn't a served avatar path alone, so blob: and
 * data: URLs used for upload previews pass through untouched.
 */
function thumbUrl(url, size) {
    if (!url || !size) return url;
    const m = /^\/(characters|personas)\/(.+?)(\?.*)?$/.exec(url);
    if (!m) return url;
    return `/thumbs/${m[1]}/${size}/${m[2]}${m[3] || ''}`;
}

/** Set avatar element — background-image if URL, else initials.
 *  Pass a size from AVATAR to use a thumbnail; omitting it serves the full
 *  image, so a call site that hasn't opted in is slow rather than blurry. */
export function applyAvatar(avatarEl, obj, fallbackName = '?', size = null) {
    if (obj && obj.avatar_url) {
        const src = thumbUrl(obj.avatar_url, size);
        avatarEl.style.backgroundImage = `url('${src}')`;
        avatarEl.dataset.hasImage = 'true';
        avatarEl.dataset.thumbSrc = src;
        // Kept so click-to-expand can swap up to a full-quality image whose
        // dimensions still carry the card's true aspect ratio.
        avatarEl.dataset.largeSrc = thumbUrl(obj.avatar_url, AVATAR.LG);
        avatarEl.textContent = '';
    } else {
        avatarEl.style.backgroundImage = '';
        avatarEl.dataset.hasImage = 'false';
        delete avatarEl.dataset.thumbSrc;
        delete avatarEl.dataset.largeSrc;
        avatarEl.textContent = getInitials((obj && obj.name) || fallbackName);
    }
}

// ═══════════════════════════════════════════════════════════════════════════
// FLYOUT MANAGER — register flyouts so only one can be open at a time
// ═══════════════════════════════════════════════════════════════════════════
export const Flyouts = (() => {
    const registry = {};  // name → the function that closes it

    function register(name, closeFn) {
        registry[name] = closeFn;
    }

    function close(name) {
        registry[name]?.();
    }

    function closeAllExcept(name) {
        for (const key of Object.keys(registry)) {
            if (key !== name) close(key);
        }
    }

    return { register, close, closeAllExcept };
})();

// ═══════════════════════════════════════════════════════════════════════════
// PREFS PERSISTENCE
// ═══════════════════════════════════════════════════════════════════════════
export function savePrefs() {
    localStorage.setItem('cozy/prefs', JSON.stringify({
        theme:            state.theme,
        chatSize:         state.chatSize,
        sendWithEnter:    state.sendWithEnter,
        activeCharId:     state.activeCharacter?.id ?? null,
        activeChatId:     state.activeChat?.id ?? null,
        activePersonaId:  state.activePersona?.id ?? null,
        openFamilies:     state.openFamilies,
        lastVersions:     state.lastVersions,
        settingsSection:  state.settingsSection,
        sidebarHidden:    document.documentElement.classList.contains('sidebar-hidden'),
    }));
}

/** Put the desktop rail away, or bring it back, and remember which. The
    class on <html> is the only copy; the head of index.html sets it from
    these prefs before the first paint. */
export function toggleSidebar() {
    document.documentElement.classList.toggle('sidebar-hidden');
    savePrefs();
}

/** Close one `.export-dropdown` menu. Returns true when it was open. */
export function closeExportMenu(menu) {
    if (!menu || menu.hidden) return false;
    menu.hidden = true;
    const dropdown = menu.closest('.export-dropdown');
    dropdown?.classList.remove('open');
    dropdown?.querySelector('[aria-haspopup]')?.setAttribute('aria-expanded', 'false');
    return true;
}

/**
 * Wire one `.export-dropdown`: its button toggles the menu, and a click
 * anywhere outside the pair closes it. Returns the closer for menu items.
 */
export function bindExportMenu(button, menu) {
    const dropdown = menu.closest('.export-dropdown');
    button.addEventListener('click', e => {
        e.stopPropagation();
        if (closeExportMenu(menu)) return;
        menu.hidden = false;
        dropdown.classList.add('open');
        button.setAttribute('aria-expanded', 'true');
    });
    document.addEventListener('click', e => {
        // On the phone the menu is a sheet whose own box is the dimmed page.
        if (!dropdown.contains(e.target) || e.target === menu) closeExportMenu(menu);
    });
    return () => closeExportMenu(menu);
}

/** Close a ⋯ row menu. Returns true when it was open, so Escape knows to stop. */
export function closeRowMenu(menu, scope, triggerSelector) {
    if (menu.hidden) return false;
    menu.hidden = true;
    const trigger = scope.querySelector(`${triggerSelector}[aria-expanded="true"]`);
    trigger?.setAttribute('aria-expanded', 'false');
    // A menu opened by pointer lets go of the ⋯ it focused, or the focused row
    // would keep showing it after the pointer leaves.
    if (!menu.dataset.keyboard && document.activeElement === trigger) trigger.blur();
    return true;
}

/**
 * Open and place a ⋯ row menu, or close it when that row's menu is already
 * open. `prepare(menu)` updates item visibility/labels; `desktopAnchor`
 * returns `{ top, left }` relative to `container`.
 */
export function toggleRowMenu({
    menu, scope, triggerSelector, trigger, idKey, id, fromKeyboard = false, container, prepare, desktopAnchor,
}) {
    const sameRow = !menu.hidden && menu.dataset[idKey] === String(id);
    closeRowMenu(menu, scope, triggerSelector);
    if (sameRow) return;

    prepare?.(menu);
    menu.dataset[idKey] = id;
    menu.dataset.keyboard = fromKeyboard ? '1' : '';
    menu.hidden = false;
    trigger.setAttribute('aria-expanded', 'true');
    const focusTarget = fromKeyboard
        ? (menu.querySelector('li:not([hidden]) > button') || menu.querySelector('button'))
        : trigger;
    focusTarget?.focus({ preventScroll: true, focusVisible: fromKeyboard });

    const box = container.getBoundingClientRect();
    const at = trigger.getBoundingClientRect();
    const height = menu.offsetHeight;
    if (window.matchMedia(MOBILE_SHELL_QUERY).matches) {
        const fitsBelow = at.bottom + 4 + height <= box.bottom;
        menu.style.top = `${(fitsBelow ? at.bottom + 4 : at.top - 4 - height) - box.top}px`;
        menu.style.left = 'auto';
        menu.style.right = `${box.right - at.right}px`;
        menu.style.transformOrigin = fitsBelow ? 'top right' : 'bottom right';
    } else {
        const { top, left } = desktopAnchor(box, at, height);
        menu.style.top = `${top}px`;
        menu.style.left = `${left}px`;
        menu.style.right = 'auto';
        menu.style.transformOrigin = 'top left';
    }
}

export function closeMobileSidebar({ restoreFocus = true, immediate = false } = {}) {
    const wasOpen = el.sidebar.classList.contains('mobile-open');
    if (immediate) {
        el.sidebar.classList.add('mobile-closing-immediate');
    }
    el.sidebar.classList.remove('mobile-open');
    el.mobileBackdrop.classList.remove('show');
    el.mobileMenuBtn?.setAttribute('aria-expanded', 'false');
    document.body.classList.remove('mobile-drawer-open');
    if (el.mainContent) {
        el.mainContent.inert = false;
        el.mainContent.removeAttribute('aria-hidden');
    }
    if (wasOpen && restoreFocus) el.mobileMenuBtn?.focus();
    if (immediate) {
        requestAnimationFrame(() => {
            el.sidebar.classList.remove('mobile-closing-immediate');
        });
    }
}

// ═══════════════════════════════════════════════════════════════════════════
// CLIPBOARD
// ═══════════════════════════════════════════════════════════════════════════
/**
 * Copy text to the clipboard, resolving true on success and false on failure.
 * navigator.clipboard is undefined in insecure contexts (e.g. Cozy served over
 * a plain-http LAN IP, which is common on mobile), so fall back to a hidden
 * textarea + execCommand there instead of throwing.
 */
export async function copyText(text) {
    if (navigator.clipboard?.writeText) {
        try {
            await navigator.clipboard.writeText(text);
            return true;
        } catch {
            // Fall through to the legacy path below.
        }
    }
    // Selecting the stand-in takes focus, so it goes back where it was after:
    // the composer, with its caret and a phone's keyboard.
    const focused = document.activeElement;
    try {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.setAttribute('readonly', '');
        ta.style.position = 'fixed';
        ta.style.top = '-9999px';
        document.body.appendChild(ta);
        ta.select();
        const ok = document.execCommand('copy');
        document.body.removeChild(ta);
        focused?.focus({ preventScroll: true });
        return ok;
    } catch {
        return false;
    }
}

// ═══════════════════════════════════════════════════════════════════════════
// DEBOUNCE
// ═══════════════════════════════════════════════════════════════════════════
export function debounce(fn, ms) {
    let timer;
    return (...args) => {
        clearTimeout(timer);
        timer = setTimeout(() => fn(...args), ms);
    };
}
