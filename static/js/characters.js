import { state, el, icons } from './state.js';
import { API } from './api.js';
import { confirmDialog } from './confirm.js';
import { applyAvatar, AVATAR, compareCharacters, recentCharacters, parseDbStamp, timeAgo, showToast, updateComposerState, showEmptyState, showHeaderCharacter, savePrefs, closeRowMenu, toggleRowMenu, updateTabTitle, MOBILE_SHELL_QUERY } from './utils.js';
import { closeMobileSidebar } from './drawer.js';
import { loadChats, renderChats } from './chats.js';
import { renderPersonaList, updateUserProfile } from './personas.js';
import { renderMessages, rerenderMessageText, flushEdit } from './messages.js';
import { forgetCharacterLorebook } from './lorebooks.js';
import { renderSetupCharacters } from './setup.js';

// ═══════════════════════════════════════════════════════════════════════════
// SIDEBAR — CHARACTER LIST
// ═══════════════════════════════════════════════════════════════════════════

// Whether the Archived section is unfolded. Not saved: it starts folded on
// every load and unfolds by itself when the character on screen is archived.
let archivedOpen = false;
let archivedFrame = 0;   // the next frame of its slide, while it slides

// Character id → when you last wrote to them, for the Recent menu. Kept apart
// from state.characters, whose rows the pin, archive and edit responses replace
// with ones that don't carry it.
const lastChatAt = new Map();

export function renderCharList() {
    // The one place the list is ordered. Sorting state in place keeps its order
    // the displayed one, which the startup and after-delete picks rely on.
    state.characters.sort(compareCharacters);
    closeCharMenu();   // its row is about to be replaced
    toggleRecentMenu(false);
    cancelAnimationFrame(archivedFrame);
    el.charList.innerHTML = '';
    // Recent is a menu off the clock button; the list keeps everyone.
    const recent = recentCharacters(state.characters, lastChatAt);
    el.recentBtn.hidden = recent.length === 0;
    el.recentList.replaceChildren(...recent.map(char => charRow(char, lastChatAt.get(char.id))));
    if (state.characters.length === 0) {
        const li = document.createElement('li');
        li.className = 'char-list-empty';
        li.textContent = 'Create or import a character to start chatting.';
        el.charList.appendChild(li);
        return;
    }
    el.charList.append(...listRows(false));
    const archivedCount = state.characters.filter(c => c.archived).length;
    if (archivedCount) {
        const section = document.createElement('li');
        section.innerHTML = `
            <button type="button" class="char-archived-btn section-label" aria-expanded="${archivedOpen}">
                ${icons.CHEVRIGHT}<span>Archived (${archivedCount})</span>
            </button>
            <div class="archived-drawer"><ul></ul></div>
        `;
        if (archivedOpen) section.querySelector('ul').append(...listRows(true));
        el.charList.appendChild(section);
    }
    renderSetupCharacters();
}

/** The list's rows, archived or not. */
function listRows(archived) {
    return state.characters.filter(char => !!char.archived === archived)
        .map(char => charRow(char, lastChatAt.get(char.id), true));
}

/** One character's row, in Recent or the list: avatar, name, a star if pinned,
 *  when you last wrote to them if you have (which the list shows on a phone
 *  only), then the ⋯ menu if `withMenu`, as in the list. */
function charRow(char, lastWrote, withMenu = false) {
    const active = char.id === state.activeCharacter?.id;
    const li = document.createElement('li');
    li.className = `char-item${active ? ' active' : ''}${char.missing ? ' missing' : ''}${char.archived ? ' archived' : ''}`;
    li.dataset.charId = char.id;

    const selectBtn = document.createElement('button');
    selectBtn.type = 'button';
    selectBtn.className = 'char-select-btn';
    selectBtn.disabled = !!char.missing;
    selectBtn.setAttribute('aria-label', char.missing ? `${char.name} is missing` : `Select ${char.name}`);
    if (active) selectBtn.setAttribute('aria-current', 'true');

    const avatarDiv = document.createElement('div');
    avatarDiv.className = 'avatar';
    applyAvatar(avatarDiv, char, '?', AVATAR.SM);

    const nameSpan = document.createElement('span');
    nameSpan.className = 'char-name';
    nameSpan.textContent = char.missing ? `${char.name} (missing)` : char.name;
    nameSpan.title = nameSpan.textContent;
    selectBtn.append(avatarDiv, nameSpan);
    // A pinned row says so after the name; pinning itself is in the ⋯ menu.
    if (char.pinned && !char.archived) {
        selectBtn.insertAdjacentHTML('beforeend', `<span class="char-pin-mark" title="Pinned" aria-label="Pinned">${icons.STAR_FILLED}</span>`);
    }
    li.append(selectBtn);
    if (lastWrote) {
        const time = document.createElement('span');
        time.className = 'recent-time';
        time.textContent = timeAgo(parseDbStamp(lastWrote), new Date(), true);
        selectBtn.append(time);
    }
    if (!withMenu) return li;

    const actions = document.createElement('div');
    actions.className = 'char-item-actions';
    actions.innerHTML = `<button class="icon-btn char-menu-btn" title="More actions" aria-label="More actions" aria-haspopup="menu" aria-expanded="false">${icons.MORE}</button>`;
    li.append(actions);
    return li;
}

/** Open or close the Recent menu under the clock, toggling when `open` is
 *  left out. `fromKeyboard` puts focus on its first character, as the row
 *  menu does. */
export function toggleRecentMenu(open = el.recentChars.hidden, fromKeyboard = false) {
    el.recentChars.hidden = !open;
    el.recentBtn.setAttribute('aria-expanded', String(open));
    // By pointer, focus goes to the clock, so Escape is caught in the sidebar
    // on Safari too, which doesn't focus a clicked button.
    if (open) (fromKeyboard ? el.recentList.querySelector('.char-select-btn') : el.recentBtn)?.focus({ preventScroll: true, focusVisible: fromKeyboard });
}

/** Move each "5 minutes ago" on, in place, so a focused row keeps focus. */
export function refreshRecentTimes() {
    el.sidebar.querySelectorAll('.recent-time').forEach(time => {
        const { charId } = time.closest('.char-item').dataset;
        time.textContent = timeAgo(parseDbStamp(lastChatAt.get(Number(charId))), new Date(), true);
    });
}

/** You just sent this character a message: move them to the top of Recent. */
export function noteChatActivity(charId, stamp) {
    lastChatAt.set(charId, stamp);
    renderCharList();
}

/** Close the row menu. Returns true when it was open, so Escape knows to stop. */
export function closeCharMenu() {
    el.headerAvatar.classList.remove('as-row');
    return closeRowMenu(el.charRowMenu, document, '.char-menu-btn');
}

/** Turn the picture at the top of the chat into the open character's row, as
 *  the sidebar has it, with its tray out. closeCharMenu() turns it back. */
export function openHeaderRow() {
    const char = state.characters.find(c => c.id === state.activeCharacter.id);
    const row = charRow(char, lastChatAt.get(char.id), true);
    el.headerRow.replaceChildren(row);
    toggleCharMenu(row.querySelector('.char-menu-btn'), char);
    el.headerAvatar.classList.add('as-row');
}

/** Open the row menu for `char` beside its ⋯ button, or close it when that
 *  row's menu is the one already showing. `fromKeyboard` puts focus on the
 *  first item, the way a menu button opened with Enter or Space should.
 *  On a phone it is a tray that slides out of the row itself. */
export function toggleCharMenu(trigger, char, fromKeyboard = false) {
    const row = trigger.closest('.char-item');
    const phone = window.matchMedia(MOBILE_SHELL_QUERY).matches;
    toggleRowMenu({
        menu: el.charRowMenu,
        scope: document,
        triggerSelector: '.char-menu-btn',
        trigger,
        idKey: 'charId',
        id: char.id,
        fromKeyboard,
        container: el.sidebar,
        prepare: menu => {
            // A card whose file is missing has nothing to edit.
            menu.querySelectorAll('[data-row-edit]').forEach(li => { li.hidden = !!char.missing; });
            // Pinning only orders the unarchived list, as the star did.
            menu.querySelector('[data-row-pin]').hidden = !!(char.missing || char.archived);
            menu.querySelector('[data-action="pin"] span').textContent = char.pinned ? 'Unpin' : 'Pin';
            menu.querySelector('[data-action="archive"] span').textContent = char.archived ? 'Unarchive' : 'Archive';
            if (phone) row.append(menu);
            else el.charList.parentElement.after(menu);
            menu.getBoundingClientRect();   // a tray slides from shut
        },
        // Out past the sidebar's right edge, level with the row.
        desktopAnchor: (box, _at, height) => ({
            top: Math.min(row.getBoundingClientRect().top, box.bottom - height) - box.top,
            left: box.width + 6,
        }),
    });
    // The list scrolls along, so that a tray low in the view isn't cut off.
    const follow = () => {
        if (!phone || el.charRowMenu.hidden) return;
        row.scrollIntoView({ block: 'nearest' });
        if (el.charRowMenu.getAnimations().length) requestAnimationFrame(follow);
    };
    follow();
}

/** Once the tray is back in its row, or at once where the menu has no slide. */
export function charMenuShut() {
    return Promise.allSettled(el.charRowMenu.getAnimations().map(slide => slide.finished));
}

/** Slide the Archived section open or shut. Its rows come out from under its
 *  heading and go back there, and the list scrolls along. Opened low in the
 *  view, the heading rises to make room for them. Shut, the list gets shorter
 *  as they go, so the browser brings the view back up with it. */
export function toggleArchivedSection() {
    archivedOpen = !archivedOpen;
    closeCharMenu();
    cancelAnimationFrame(archivedFrame);
    const button = el.charList.querySelector('.char-archived-btn');
    button.setAttribute('aria-expanded', String(archivedOpen));
    const drawer = button.nextElementSibling;
    const rows = drawer.firstElementChild;
    const view = el.charList.parentElement;
    // What the section has of the view, from its heading down.
    let room = Math.round(view.getBoundingClientRect().bottom - drawer.getBoundingClientRect().top);

    // Turned round part-way, it goes back from where it is.
    if (!drawer.classList.contains('sliding')) {
        if (archivedOpen) rows.append(...listRows(true));
        // Only the rows in view slide, so a long section moves no faster than a short one.
        const most = archivedOpen ? Math.max(room, Math.round(view.clientHeight / 2)) : room;
        const reach = Math.min(rows.offsetHeight, most);
        // The last row stops clear of the fade at the view's foot.
        if (reach < most) room -= parseFloat(getComputedStyle(view).paddingBottom);
        rows.style.height = `${reach}px`;
        drawer.style.setProperty('--drawn', archivedOpen ? '0px' : `${reach}px`);
        drawer.getBoundingClientRect();   // the slide starts from there
        drawer.classList.add('sliding');
    }
    drawer.style.setProperty('--drawn', archivedOpen ? rows.style.height : '0px');

    const scrolled = view.scrollTop;
    const step = () => {
        const past = drawer.offsetHeight - room;
        if (archivedOpen && past > 0) view.scrollTop = scrolled + past;
        if (drawer.getAnimations().length) {
            archivedFrame = requestAnimationFrame(step);
            return;
        }
        drawer.classList.remove('sliding');
        rows.style.height = '';
        if (!archivedOpen) rows.replaceChildren();
    };
    step();
}

/** Archive or unarchive a character. The one on screen stays open when
 *  archived, so the section unfolds with it rather than hiding its row. */
export async function setArchived(charId, archived) {
    try {
        const updated = await API.archiveCharacter(charId, archived);
        const idx = state.characters.findIndex(c => c.id === charId);
        if (idx !== -1) state.characters[idx] = updated;
        if (state.activeCharacter?.id === charId) {
            state.activeCharacter = updated;
            if (updated.archived) archivedOpen = true;
        }
        renderCharList();
    } catch (err) {
        showToast('Could not archive character: ' + err.message, 'error');
    }
}

function clearActiveCharacterState() {
    state.activeCharacter = null;
    state.chats = [];
    state.activeChat = null;
    state.messages = [];
    showHeaderCharacter(null);
    updateTabTitle();
    updateComposerState();
    renderChats();
    renderMessages();
    updateUserProfile();
    renderPersonaList();
}

export async function loadCharacters() {
    try {
        state.characters = await API.getCharacters();
        lastChatAt.clear();
        state.characters.forEach(c => c.last_chat_at && lastChatAt.set(c.id, c.last_chat_at));
        renderCharList();
        const available = state.characters.filter(c => !c.missing);
        if (available.length === 0) {
            clearActiveCharacterState();
            showEmptyState('No characters yet', 'Create a character to start your first conversation.', true);
            savePrefs();
            return;
        }
        // Whoever's chat was last opened or written in, on any device.
        const target = available.reduce((last, c) => ((c.last_used_at || '') > (last.last_used_at || '') ? c : last));
        await selectCharacter(target.id);
        // A long list opens on its top; bring the character you're with into view.
        el.charList.querySelector('.char-item.active')?.scrollIntoView({ block: 'center' });
    } catch (err) {
        console.error('Could not load characters:', err);
        showToast('Could not load characters: ' + err.message);
    }
}

/** Read the characters again, for what another device has changed since. */
export async function refreshCharacters() {
    // The two times aren't on every row this page holds; lastChatAt has the first.
    const cards = list => JSON.stringify([...list].sort((a, b) => a.id - b.id)
        .map(({ last_chat_at, last_used_at, ...card }) => card));
    const before = cards(state.characters);
    const characters = await API.getCharacters();
    // One saved here meanwhile may not be in that answer.
    if (cards(state.characters) !== before) return;
    const open = state.activeCharacter;
    const now = characters.find(c => c.id === open?.id && !c.missing);
    if (!now && (open || characters.some(c => !c.missing))) return loadCharacters();
    if (cards(characters) === before
        && characters.every(c => (c.last_chat_at || undefined) === lastChatAt.get(c.id))) return;
    state.characters = characters;
    lastChatAt.clear();
    state.characters.forEach(c => c.last_chat_at && lastChatAt.set(c.id, c.last_chat_at));
    renderCharList();
    if (!now) return;
    state.activeCharacter = now;
    if (cards([now]) === cards([open])) return;
    showHeaderCharacter(now);
    updateTabTitle();
    rerenderMessageText();
    el.chatHistory.querySelectorAll('.message.character .avatar')
        .forEach(avatar => applyAvatar(avatar, now, '?', AVATAR.SM));
}

// The character whose chats selectCharacter() is waiting on.
let loadingCharId = null;

export async function selectCharacter(charId) {
    const char = state.characters.find(c => c.id === charId);
    if (!char || char.missing) return;
    // A second click on a character that is still loading is the same ask.
    // Run twice, as a double-click does, a new character got two first chats
    // and a chat with nothing in it yet got its greeting twice.
    if (loadingCharId === charId && state.activeCharacter?.id === charId) return;

    // Before the message list is torn down below — selectChat's own flush comes
    // too late for a character switch.
    flushEdit();
    closeMobileSidebar();

    state.activeCharacter = char;
    state.activeChat = null;
    showHeaderCharacter(char);
    updateTabTitle();
    // A restored or fallback pick can be archived while its section is folded.
    if (char.archived) archivedOpen = true;
    updateComposerState();
    renderCharList();

    // Clear current chat view while chats load
    state.chats    = [];
    state.messages  = [];
    el.chatHistory.querySelectorAll('.message-container').forEach(c => c.remove());

    loadingCharId = charId;
    await loadChats(charId);
    if (loadingCharId === charId) loadingCharId = null;
    savePrefs();
}

export async function deleteCharacter(charId, name) {
    const label = name || 'this character';
    const ok = await confirmDialog({
        title: `Delete ${label}?`,
        message: 'All of their chats will be deleted too. This cannot be undone.',
    });
    if (!ok) return false;
    try {
        await API.deleteCharacter(charId);
        showToast('Character deleted', 'success');
        state.characters = state.characters.filter(c => c.id !== charId);
        forgetCharacterLorebook(charId);
        if (state.activeCharacter?.id === charId) {
            clearActiveCharacterState();
            const next = state.characters.find(c => !c.missing);
            if (next) await selectCharacter(next.id);
        }
        renderCharList();
        return true;
    } catch (err) {
        showToast('Could not delete character: ' + err.message, 'error');
        return false;
    }
}
