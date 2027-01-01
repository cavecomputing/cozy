import { API } from './api.js';
import { state, el, llm } from './state.js';
import { autoResize } from './utils.js';

const DRAFT_PREFIX = 'nanook/draft/';

function draftKey(chatId = state.activeChat?.id) {
    return chatId ? `${DRAFT_PREFIX}${chatId}` : null;
}

export function saveDraft() {
    const key = draftKey();
    if (!key || !el.userInput) return;
    const text = el.userInput.value;
    if (text) localStorage.setItem(key, text);
    else localStorage.removeItem(key);
}

export function restoreDraft() {
    if (!el.userInput) return;
    const key = draftKey();
    // A message a closed page never sent goes back ahead of the draft. One
    // this page is still sending is its own to give back.
    const unsent = key && !llm.generationActive && !localStorage.getItem(`${key}/pending`)
        ? localStorage.getItem(`${key}/unsent`) : null;
    el.userInput.value = key ? [unsent, localStorage.getItem(key)].filter(Boolean).join('\n') : '';
    autoResize(el.userInput);
    if (unsent) {
        localStorage.removeItem(`${key}/unsent`);
        saveDraft();
    }
}

// Until the acknowledgment arrives, keep enough to resolve an ambiguous
// send after a cold launch without guessing from the last message's text.
export function holdUnsent(chatId, text, generationId) {
    const key = draftKey(chatId);
    if (text) localStorage.setItem(`${key}/unsent`, text);
    else localStorage.removeItem(`${key}/unsent`);
    if (generationId) localStorage.setItem(`${key}/pending`, generationId);
    else localStorage.removeItem(`${key}/pending`);
}

export async function checkPendingDraft(chatId) {
    const key = draftKey(chatId);
    const id = localStorage.getItem(`${key}/pending`);
    if (!id) return;
    const result = await API.generationStatus(chatId, id);
    if (localStorage.getItem(`${key}/pending`) !== id) return;
    const text = localStorage.getItem(`${key}/unsent`);
    holdUnsent(chatId, null);
    if (!result && text) returnToDraft(chatId, text);
    return true;
}

export function clearDraft(chatId = state.activeChat?.id) {
    const key = draftKey(chatId);
    if (key) localStorage.removeItem(key);
}

/** Put `text`, a message that was never sent, back ahead of chat `chatId`'s draft. */
export function returnToDraft(chatId, text) {
    if (chatId === state.activeChat?.id) {
        el.userInput.value = [text, el.userInput.value].filter(Boolean).join('\n');
        autoResize(el.userInput);
        saveDraft();
        return;
    }
    const key = draftKey(chatId);
    localStorage.setItem(key, [text, localStorage.getItem(key)].filter(Boolean).join('\n'));
}

// Drafts are filed by chat id, and a restored backup hands the same ids to
// other chats.
export function clearAllDrafts() {
    Object.keys(localStorage)
        .filter(key => key.startsWith(DRAFT_PREFIX))
        .forEach(key => localStorage.removeItem(key));
}
