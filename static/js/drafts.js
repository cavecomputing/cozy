import { state, el, llm } from './state.js';
import { autoResize } from './utils.js';

const DRAFT_PREFIX = 'cozy/draft/';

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
    const unsent = key && !llm.generationActive ? localStorage.getItem(`${key}/unsent`) : null;
    el.userInput.value = key ? [unsent, localStorage.getItem(key)].filter(Boolean).join('\n') : '';
    autoResize(el.userInput);
    if (unsent) {
        localStorage.removeItem(`${key}/unsent`);
        saveDraft();
    }
}

/**
 * Keep `text`, a message being sent to chat `chatId`, until the request for
 * its reply leaves (`holdUnsent(chatId, null)`), for a page closed before then.
 */
export function holdUnsent(chatId, text) {
    if (text) localStorage.setItem(`${draftKey(chatId)}/unsent`, text);
    else localStorage.removeItem(`${draftKey(chatId)}/unsent`);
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
