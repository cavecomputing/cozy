import { state, el, icons, llm, applyChatFields } from './state.js';
import { API } from './api.js';
import {
    chatStamp, displayChatName, DEFAULT_CHAT_NAME_RE, downloadUrl, showToast, updateComposerState, savePrefs,
    branchesAt, parseDbStamp, timeAgo, closeRowMenu, toggleRowMenu, Flyouts, setSendButtonMode, beginGeneration,
    endGeneration,
} from './utils.js';
import { confirmDialog } from './confirm.js';
import { renderMessages, flushEdit, revealMessage, refreshBranchPills, receiveSwipe } from './messages.js';
import { receiveReply, showReplyFailure } from './send.js';
import { renderLorebookFlyout, loadAuthorNote, flushAuthorNote } from './lorebooks.js';
import { clearDraft, restoreDraft, saveDraft, checkPendingDraft } from './drafts.js';
import { getChatsWithSelections, restoreChatPersonas } from './personas.js';
import { updateContextViews } from './context-meter.js';
import { onChatSelected } from './summaries.js';

// ═══════════════════════════════════════════════════════════════════════════
// SIDEBAR — CHAT LIST
// ═══════════════════════════════════════════════════════════════════════════
export function renderChats() {
    closeChatMenu();   // its row is about to be replaced
    el.flyoutChatList.innerHTML = '';

    if (!state.activeCharacter || state.chats.length === 0) return;

    lastUsedFirst().forEach(chat => {
        el.flyoutChatList.appendChild(buildChatItem(chat));
    });
}

/** The chats as the list shows them, by the time each row carries. state.chats
 *  keeps the server's oldest-first order, which the branch pills count along. */
function lastUsedFirst() {
    return [...state.chats].sort((a, b) =>
        (b.updated_at || '').localeCompare(a.updated_at || '') || b.id - a.id);
}

/**
 * Read this character's chats again, for a list about to be looked at: a chat
 * another device made, and a reply that landed in a chat this page had left,
 * which moves it up. The open chat keeps its own object, which the page writes
 * to, and takes only when it was last written in.
 */
export async function refreshChats() {
    const charId = state.activeCharacter?.id;
    if (!charId) return;
    const listed = chats => JSON.stringify(chats.map(c => [c.id, c.name, c.updated_at, c.persona_id, c.scene_persona_ids]));
    const chats = await getChatsWithSelections(charId);
    // A redraw would close a rename in progress, and an unchanged list needs none.
    if (state.activeCharacter?.id !== charId || listed(chats) === listed(state.chats)
        || el.flyoutChatList.querySelector('.chat-rename-input')) return;
    const open = state.activeChat;
    state.chats = chats.map(c => (c.id === open?.id ? Object.assign(open, { updated_at: c.updated_at }) : c));
    renderChats();
    refreshBranchPills();
    el.flyoutChatList.querySelector('.chat-item.active')?.scrollIntoView({ block: 'nearest' });
}

function buildChatItem(chat) {
    const li = document.createElement('li');
    li.className = `chat-item${chat.id === state.activeChat?.id ? ' active' : ''}`;
    li.dataset.chatId = chat.id;

    const selectBtn = buildChatSelectButton(chat);
    if (chat.id === state.activeChat?.id) {
        selectBtn.setAttribute('aria-current', 'true');
    }

    const actions = document.createElement('div');
    actions.className = 'chat-item-actions';
    actions.innerHTML = `<button class="icon-btn chat-menu-btn" title="More actions" aria-label="More actions" aria-haspopup="menu" aria-expanded="false">${icons.MORE}</button>`;

    li.append(selectBtn, actions);
    return li;
}

/** Close the chat rows' menu. Returns true when it was open. */
export function closeChatMenu() {
    return closeRowMenu(el.chatRowMenu, el.flyoutChatList, '.chat-menu-btn');
}

/** Open the menu for chat `chatId` from its ⋯, or close it when it is that
 *  row's menu already showing. Placed in the chat flyout's coordinates. */
export function toggleChatMenu(trigger, chatId, fromKeyboard = false) {
    toggleRowMenu({
        menu: el.chatRowMenu,
        scope: el.flyoutChatList,
        triggerSelector: '.chat-menu-btn',
        trigger,
        idKey: 'chatId',
        id: chatId,
        fromKeyboard,
        container: el.chatFlyout,
        desktopAnchor: (box, at, height) => ({
            top: Math.min(trigger.closest('.chat-item').getBoundingClientRect().top, box.bottom - height) - box.top,
            left: at.right + 6 - box.left,
        }),
    });
}

function buildChatSelectButton(chat) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'chat-select-btn';
    button.setAttribute('aria-label', `Select chat ${displayChatName(chat)}`);

    const prefix = document.createElement('span');
    prefix.className = 'chat-prefix';
    prefix.setAttribute('aria-hidden', 'true');
    prefix.textContent = '#';

    const nameSpan = document.createElement('span');
    nameSpan.className = 'chat-name';
    nameSpan.textContent = displayChatName(chat);
    nameSpan.title = nameSpan.textContent;

    // What the name doesn't say: when the chat was last used, and what it
    // branched from. In that order, so a narrow row cuts the branch, not the time.
    const parent = chat.parent_chat_id && state.chats.find(c => c.id === chat.parent_chat_id);
    const meta = document.createElement('span');
    meta.className = 'chat-meta';
    meta.textContent = [
        chat.updated_at && timeAgo(parseDbStamp(chat.updated_at)),
        parent && `branch of ${displayChatName(parent)}`,
    ].filter(Boolean).join(' · ');

    const label = document.createElement('span');
    label.className = 'chat-label';
    label.append(nameSpan, meta);

    // Double-click the name to rename
    button.addEventListener('dblclick', e => {
        e.stopPropagation();
        startChatRename(button.closest('.chat-item'), chat);
    });

    button.append(prefix, label);
    return button;
}

/** Replace the name span with an inline input for renaming. */
export function startChatRename(li, chat) {
    const selectBtn = li.querySelector('.chat-select-btn');
    const nameSpan = li.querySelector('.chat-name');
    if (!selectBtn || !nameSpan || li.querySelector('.chat-rename-input')) return; // already renaming

    const original = chat.name;
    const input = document.createElement('input');
    input.type = 'text';
    input.className = 'chat-rename-input';
    // Default timestamp names aren't worth editing — start from a blank slate
    input.value = DEFAULT_CHAT_NAME_RE.test(original) ? '' : original;
    input.placeholder = 'Chat name';
    input.setAttribute('aria-label', 'Chat name');

    selectBtn.replaceWith(input);
    input.focus();
    input.select();

    let committed = false;

    const commit = async (save) => {
        if (committed) return;
        committed = true;

        const newName = save ? input.value.trim() : original;
        const finalName = newName || original;

        const buttonChat = { ...chat, name: finalName };
        const newButton = buildChatSelectButton(buttonChat);
        if (chat.id === state.activeChat?.id) {
            newButton.setAttribute('aria-current', 'true');
        }
        input.replaceWith(newButton);

        if (save && finalName !== original) {
            try {
                const updated = await API.renameChat(chat.id, finalName);
                applyChatFields(updated, 'name');
                li.dataset.chatId = updated.id;
                newButton.setAttribute('aria-label', `Select chat ${displayChatName(updated)}`);
                updateComposerState();
                refreshBranchPills();
                showToast('Chat renamed', 'success');
            } catch (err) {
                const restoredButton = buildChatSelectButton(chat);
                if (chat.id === state.activeChat?.id) {
                    restoredButton.setAttribute('aria-current', 'true');
                }
                newButton.replaceWith(restoredButton);
                console.error('Rename failed:', err);
                showToast('Could not rename chat: ' + err.message);
            }
        }
    };

    input.addEventListener('keydown', e => {
        if (e.key === 'Enter')  { e.preventDefault(); commit(true); }
        if (e.key === 'Escape') { e.preventDefault(); commit(false); }
    });
    input.addEventListener('blur', () => commit(true));
    input.addEventListener('click', e => e.stopPropagation()); // don't fire chat select
}

export async function loadChats(charId) {
    try {
        const chats = await getChatsWithSelections(charId);
        // Another character picked while these were on their way owns the
        // screen now; opening one of these chats would put it under them.
        if (state.activeCharacter?.id !== charId) return;
        state.chats = chats;
        renderChats();

        if (state.chats.length === 0) {
            // Auto-create a first chat for a new character
            await createNewChat(/*autoSelect=*/true, /*silent=*/true);
        } else {
            // Resume the chat last opened or written in, on any device. One
            // not opened since that was recorded goes by its last write.
            const usedAt = c => (c.opened_at > c.updated_at ? c.opened_at : c.updated_at) || '';
            await selectChat(state.chats.reduce((last, c) => (usedAt(c) >= usedAt(last) ? c : last)));
        }
    } catch (err) {
        console.error('Could not load chats:', err);
        showToast('Could not load chats: ' + err.message);
    }
}

export async function selectChat(chat) {
    saveDraft();
    flushEdit();
    flushAuthorNote();
    // A bare abort, not stopGeneration(): leaving a chat only stops this page
    // listening to its reply. The server goes on writing it and saves it to
    // the chat, where coming back finds it.
    if (llm.abortController) llm.abortController.abort();

    // A second visit to the same chat can overtake the first load.
    const load = checkPendingDraft(chat.id).then(checked =>
        API.getMessages(chat.id, checked ? AbortSignal.timeout(30000) : undefined));
    state.loadingChat = load;
    const superseded = () => state.loadingChat !== load || state.activeChat !== chat;
    state.messages = [];
    el.chatHistory.querySelectorAll('.message-container').forEach(c => c.remove());
    state.activeChat = chat;
    const needsSpeaker = !chat.persona_id;
    restoreChatPersonas(chat);
    API.markChatOpened(chat.id, needsSpeaker ? chat.persona_id : undefined)
        .then(({ opened_at }) => { chat.opened_at = opened_at; })
        .catch(err => console.error('Could not record the open chat:', err));
    loadAuthorNote();
    restoreDraft();
    updateComposerState();

    // Highlight active item
    document.querySelectorAll('.chat-item').forEach(i => {
        i.classList.remove('active');
        i.querySelector('.chat-select-btn')?.removeAttribute('aria-current');
    });
    const activeItem = document.querySelector(`.chat-item[data-chat-id="${chat.id}"]`);
    activeItem?.classList.add('active');
    activeItem?.querySelector('.chat-select-btn')?.setAttribute('aria-current', 'true');

    // Load messages from DB
    try {
        const rows = await load;
        // A chat picked while these were on their way owns the screen now.
        // Drawn under it, they would also be sent as its history.
        if (superseded()) return;
        state.messages = messagesFromRows(rows);
    } catch (err) {
        if (superseded()) return;
        console.error('Could not load messages:', err);
        showToast('Could not load messages: ' + err.message, 'error', 8000, {
            label: 'Retry',
            onClick: () => { if (!superseded()) selectChat(chat); },
        });
        return;
    }

    // Seed the character's greeting into the DB if the chat is brand-new
    if (state.messages.length === 0 && state.activeCharacter) {
        const char = state.activeCharacter;
        const greeting = char.first_mes;
        if (greeting) {
            try {
                const saved = await API.addMessage(chat.id, 'character', greeting);
                const altGreetings = Array.isArray(char.alternate_greetings) ? char.alternate_greetings.filter(Boolean) : [];
                // Seed alternate greetings as swipes (backend auto-seeds original as first swipe)
                for (const ag of altGreetings) {
                    await API.addSwipe(saved.id, ag).catch(err => console.error('Could not seed alt greeting:', err));
                }
                // Back to the greeting itself: each addSwipe put its own swipe on show.
                if (altGreetings.length > 0) {
                    await API.selectSwipe(saved.id, 0).catch(() => {});
                }
                if (superseded()) return;
                const swipes = [{ content: greeting }, ...altGreetings.map(ag => ({ content: ag }))];
                state.messages.push({
                    role: saved.role, text: greeting, id: saved.id,
                    created_at: saved.created_at,
                    swipes,
                    activeSwipeIndex: 0,
                });
            } catch (err) {
                console.error('Could not seed greeting:', err);
            }
        }
    }

    if (superseded()) return;
    state.loadingChat = null;
    renderMessages();
    updateComposerState();
    renderLorebookFlyout();
    updateContextViews();
    onChatSelected();
    savePrefs();
    refreshOpenChat(true);
    // Land in the composer, ready to type, as chat apps do on a switch and at
    // startup. Not on touch shells, where focusing throws up the keyboard over
    // the conversation before the user has asked for it.
    if (!el.userInput.disabled && !window.matchMedia('(pointer: coarse)').matches) {
        el.userInput.focus({ preventScroll: true });
    }
}

/** The server's message rows in the shape state.messages and appendMessage use. */
function messagesFromRows(rows) {
    return rows.map(r => {
        // A message nobody has swiped or edited comes without its one swipe.
        const swipes = r.swipes || [{ content: r.content, output_tokens: r.output_tokens }];
        // Build persona snapshot from DB join data
        const persona = r.persona_id ? { id: r.persona_id, name: r.persona_name || 'You' } : null;
        return {
            role: r.role, text: r.content, id: r.id,
            created_at: r.created_at, swipes, activeSwipeIndex: r.swipe_index || 0,
            persona,
        };
    });
}

/** Land a finished generation from a fresh transcript, including later
 * swipes or messages from other devices. The old stream has no more say. */
export function showRecoveredReply(chatId, result) {
    if (state.activeChat?.id !== chatId || state.loadingChat) return;
    const top = state.autoScroll ? null : el.chatHistory.scrollTop;
    state.messages = messagesFromRows(result.history);
    renderMessages();
    if (top !== null) {
        state.autoScroll = false;
        el.chatHistory.scrollTop = top;
    }
    updateContextViews();
    if (result.error) {
        llm.failureShownFor = chatId;
        showReplyFailure(chatId, `Chat API: ${result.error}`, !!(result.saved_id || result.swipe_of), !!result.saved_id);
    } else if (result.status === 'empty') showToast('The model returned no text');
}

/**
 * Load the open chat again and redraw it if it has changed. Left alone while a
 * reply is running, an edit is open, or a message that never got saved is on
 * screen, since the redraw would take those away.
 */
async function reloadOpenChat(signal) {
    const chatId = state.activeChat?.id;
    const busy = () => state.activeChat?.id !== chatId || llm.generationActive
        || state.currentEdit || state.messages.some(m => !m.id);
    if (!chatId || state.loadingChat || busy()) return;
    const rows = await API.getMessages(chatId, signal);
    signal.throwIfAborted();
    const current = rows.length === state.messages.length
        && rows.every((r, i) => r.id === state.messages[i].id && r.content === state.messages[i].text
            && (r.swipe_index || 0) === state.messages[i].activeSwipeIndex
            && (r.swipes?.length || 1) === state.messages[i].swipes.length);
    if (current || busy()) return;
    state.messages = messagesFromRows(rows);
    renderMessages();
    updateContextViews();
}

// A page just opened has fresh history already. On later returns refresh
// it first. Once attached, followGeneration handles further reconnects.
let discovery;
let retry;
export async function refreshOpenChat(loaded = false) {
    discovery?.abort();
    clearTimeout(retry);
    const chatId = state.activeChat?.id;
    if (!chatId || state.loadingChat || llm.generationActive) return;
    const controller = new AbortController();
    discovery = controller;
    const { signal } = controller;
    const timeout = setTimeout(() => controller.abort(), 15000);
    let reply;
    try {
        if (!loaded) await reloadOpenChat(signal);
        if (state.activeChat?.id !== chatId || state.loadingChat || llm.generationActive) return;
        reply = await API.followReply(chatId, signal);
        signal.throwIfAborted();
        // A send on another device may have landed just after our history read.
        // Fetch its user turn before putting the streaming reply beneath it.
        if (loaded && reply?.sentId && !state.messages.some(m => m.id === reply.sentId)) {
            controller.abort();
            if (!state.currentEdit) retry = setTimeout(() => refreshOpenChat(), 0);
            return;
        }
        if (reply && !reply.read) await reloadOpenChat(signal);
    } catch (err) {
        if (controller !== discovery || state.activeChat?.id !== chatId) return;
        console.error('Could not refresh the open chat:', err);
        if (!document.hidden) retry = setTimeout(() => refreshOpenChat(), 5000);
        return;
    } finally {
        clearTimeout(timeout);
        if (controller === discovery) discovery = null;
    }
    if (!reply) return;
    if (!reply.read) {
        // The server kept this for a page that wasn't there when it happened.
        // One that was has said so already, and has now taken it back.
        const { failure } = reply;
        const shown = llm.failureShownFor === chatId;
        llm.failureShownFor = null;
        if (failure && !shown && state.activeChat?.id === chatId) {
            showReplyFailure(chatId, `Chat API: ${failure.error}`, failure.cut_short || !!failure.swipe_of, failure.cut_short);
        }
        return;
    }
    // A new swipe streams into the bubble of the message it belongs to.
    const msgEl = reply.swipeOf
        && el.chatHistory.querySelector(`.message.character[data-msg-id="${reply.swipeOf}"]`);
    // Another chat was opened, or a send was started, while that was on its way.
    if (state.activeChat?.id !== chatId || (reply.swipeOf && !msgEl) || !beginGeneration()) {
        controller.abort();
        return;
    }
    llm.abortController = controller;
    llm.replyChatId = chatId;
    setSendButtonMode('stop');
    updateComposerState();
    try {
        if (msgEl) await receiveSwipe(msgEl, reply.read);
        else await receiveReply(chatId, reply.read);
    } finally {
        endGeneration();
    }
}

/**
 * Open the next chat that branches at this message, keeping the message where
 * it sits on screen so the page appears to turn rather than jump.
 */
export async function switchBranch(msgEl) {
    const branches = branchesAt(state.chats, state.activeChat?.id, Number(msgEl.dataset.msgId));
    if (!branches.length) return;
    const at = branches.findIndex(b => b.chatId === state.activeChat.id);
    const next = branches[(at + 1) % branches.length];
    const offset = msgEl.getBoundingClientRect().top - el.chatHistory.getBoundingClientRect().top;
    await selectChat(state.chats.find(c => c.id === next.chatId));
    revealMessage(next.msgId, offset);
}

export async function createNewChat(autoSelect = true, silent = false) {
    if (!state.activeCharacter) return;
    // A chat nobody has written in is the new chat being asked for. Making
    // another stacked up chats that differ only in the minute they were made.
    if (!state.loadingChat && state.activeChat && state.messages.length <= 1 && state.messages.every(m => m.role === 'character')) {
        Flyouts.closeAllExcept(null);
        if (!window.matchMedia('(pointer: coarse)').matches) el.userInput.focus({ preventScroll: true });
        return state.activeChat;
    }
    const name = chatStamp();
    try {
        const chat = await API.createChat(state.activeCharacter.id, name);
        state.chats.push(chat);
        renderChats();
        if (autoSelect) await selectChat(chat);
        return chat;
    } catch (err) {
        if (!silent) showToast('Could not create chat: ' + err.message, 'error');
    }
}

export function importChat() {
    el.flyoutImportChatFile?.click();
}

export async function handleChatImportFile() {
    const file = el.flyoutImportChatFile?.files?.[0];
    if (!file || !state.activeCharacter) return;
    try {
        const imported = await API.importChat(state.activeCharacter.id, file);
        state.chats = await getChatsWithSelections(state.activeCharacter.id);
        renderChats();
        const chat = state.chats.find(c => c.id === imported.id) || imported;
        await selectChat(chat);
        if (imported.warnings?.length) {
            showToast(`Imported with warnings:\n${imported.warnings.join('\n')}`, 'warning', 9000);
        } else {
            showToast('Chat imported', 'success');
        }
    } catch (err) {
        showToast('Could not import chat: ' + err.message, 'error');
    } finally {
        if (el.flyoutImportChatFile) el.flyoutImportChatFile.value = '';
    }
}

export async function deleteChat(chatId) {
    const chat = state.chats.find(c => c.id === chatId);
    const ok = await confirmDialog({
        title: `Delete ${displayChatName(chat)}?`,
        message: 'All of its messages will be deleted. This cannot be undone.',
    });
    if (!ok) return;
    try {
        await API.deleteChat(chatId);
        clearDraft(chatId);
        const idx = state.chats.findIndex(c => c.id === chatId);
        if (idx >= 0) state.chats.splice(idx, 1);

        if (state.activeChat?.id === chatId) {
            state.activeChat = null;
            state.messages   = [];
            updateComposerState();
            if (state.chats.length > 0) {
                await selectChat(lastUsedFirst()[0]);
            } else {
                renderMessages();
                await createNewChat(true, true);
            }
        }
        renderChats();
        refreshBranchPills();
        showToast('Chat deleted', 'success');
    } catch (err) {
        showToast('Could not delete chat: ' + err.message, 'error');
    }
}

export function exportChat(chatId) {
    if (!state.chats.some(c => c.id === chatId)) return;
    // The server names the file, and its name is the one a browser uses.
    downloadUrl(`/api/chats/${chatId}/export`, '');
}
