import { state, el, llm } from './state.js';
import {
    autoResize, showToast, showApiNotice, scrollToBottom, maybeScrollToBottom,
    setSendButtonMode, updateComposerState, beginGeneration, endGeneration, whenGenerationEnds,
} from './utils.js';
import { appendMessage, streamInto, regenerateLastAssistantMessage, drawnMessages, markSaved } from './messages.js';
import { API } from './api.js';
import { refreshOpenChat } from './chats.js';
import { chatParticipants } from './context-budget.js';
import { generateResponse } from './request-builder.js';
import { clearDraft, holdUnsent, returnToDraft } from './drafts.js';
import { executeSlashCommand } from './slash-commands.js';
import { ensureSummaryReadyForSend, maybeTriggerSummary } from './summaries.js';
import { flushLLMSettingsSave } from './llm-settings.js';

// ═══════════════════════════════════════════════════════════════════════════
// SEND MESSAGE
// ═══════════════════════════════════════════════════════════════════════════
/** Send `text` (the composer's, by default), or with none ask for a reply to the chat as it stands. */
export async function handleSend(text = el.userInput.value.trim()) {
    if (!state.activeCharacter || !state.activeChat || state.loadingChat) return;
    if (executeSlashCommand(text)) return;

    // Claim the slot before the first await. The abort controller is created
    // after settings preflight, which otherwise leaves rapid Enter presses or
    // clicks free to start multiple sends in that window.
    if (!beginGeneration()) return;
    el.sendBtn.disabled = true;

    try {
        await sendOnce(text);
    } finally {
        endGeneration();
    }
}

async function sendOnce(text) {
    const chat = state.activeChat;
    const participants = chatParticipants();
    // Preflight: without a model the request can't be built — keep the
    // user's text in the composer and point them at settings instead of
    // persisting a message that will never get a reply.
    try {
        // Endpoint/model/key edits are debounced. Persist them before either a
        // summary worker or the chat completion reads settings on the server.
        await flushLLMSettingsSave({ strict: true });
    } catch (e) {
        console.error('Settings flush failed before send:', e);
        return;
    }

    if (state.activeChat !== chat || state.loadingChat) return;
    if (!state.apiModel) {
        showApiNotice();
        return;
    }

    // A retry sends nothing, so whatever has been typed since stays put.
    if (text) {
        el.userInput.value = '';
        autoResize(el.userInput);
    }
    // Sending takes the reader to the bottom and follows the reply from there,
    // wherever they were scrolled to. Scrolling up during the reply ends it.
    scrollToBottom();

    // The reply belongs to the chat that was open when the request went out —
    // switching chats mid-stream must not redirect it into the new one.
    const chatId = chat.id;

    llm.abortController = new AbortController();
    const { signal } = llm.abortController;
    setSendButtonMode('stop');
    el.sendBtn.disabled = false;
    updateComposerState();

    // The message is drawn now and saved by the request for its reply, so the
    // two can't be parted. Saved by a request of its own, a phone locked
    // straight after Send kept the message and never asked for the reply.
    let sent = {};
    let msg = null;
    let container = null;
    if (text) {
        container = appendMessage('user', text, { persona: participants.speaker });
        const bubble = container.querySelector('.message');
        msg = drawnMessages.get(bubble);
        clearDraft(chatId);
        holdUnsent(chatId, text);
        sent = {
            sending: { content: text, persona_id: participants.speaker?.id ?? null },
            onSent: saved => markSaved(chat, msg, bubble, saved),
        };
    }

    await receiveReply(chatId, onToken => {
        // Kept until the request leaves, for a page closed while the chat's
        // memory was being brought up to date.
        if (msg) holdUnsent(chatId, null);
        return generateResponse(0, onToken, signal, chatId, { ...sent, participants });
    }, true);

    if (msg && !msg.id) await takeBack(chatId, msg, container);
}

/**
 * Take a message off the screen that the server never said it saved, and give
 * its text back to be sent again unless the chat has it after all: the
 * request can reach the server and its answer be what was lost.
 */
async function takeBack(chatId, msg, container) {
    holdUnsent(chatId, null);
    const rows = await API.getMessages(chatId).catch(() => []);
    const last = rows.findLast(row => row.role === 'user');
    const open = state.activeChat?.id === chatId;
    const at = open ? state.messages.indexOf(msg) : -1;
    if (at !== -1) {
        container.remove();
        state.messages.splice(at, 1);
    }
    // The page's next look at the chat draws it with its reply.
    if (last?.content === msg.text && !state.messages.some(m => m.id === last.id)) return;
    returnToDraft(chatId, msg.text);
}

/**
 * Say that the reply to chat `chatId` failed, with a Retry. `kept` is whether
 * there is a reply to take again, part of this one or the one a new swipe was
 * for: Retry then asks for another take beside it, and otherwise sends the
 * composer, which holds the message again where the server never took it, or
 * with nothing in it asks for the reply this chat is still waiting on. /retry
 * is not the same thing: it regenerates the reply before it.
 */
export function showReplyFailure(chatId, message, kept, cutShort = kept) {
    const retry = kept ? regenerateLastAssistantMessage : () => handleSend();
    showToast(`${cutShort ? 'Reply cut short. ' : ''}${message}`, 'error', 8000, {
        label: 'Retry',
        onClick: () => { if (state.activeChat?.id === chatId) retry(); },
    });
}

/**
 * Draw the reply to chat `chatId` at the end of it as the server writes it,
 * and the saved message in its place once it is done. `read` opens the stream
 * and resolves with that message. `memoryFirst` is for a reply this page asks
 * for itself, which waits on the chat's memory before it does; one being
 * rejoined is already under way.
 */
export async function receiveReply(chatId, read, memoryFirst = false) {
    const { signal } = llm.abortController;
    // Create loading bubble (not persisted)
    const loadingContainer = appendMessage('character', '', { listed: false });
    loadingContainer.classList.add('streaming');
    const loadingMsg = loadingContainer.querySelector('.message');
    const contentEl = loadingMsg.querySelector('.message-content');
    const msgBody = loadingMsg.querySelector('.msg-body');
    contentEl.innerHTML = '<div class="message-loading"><span></span><span></span><span></span></div>';

    const stream = streamInto(msgBody, contentEl);
    let saved = null;
    // Whether the reader has been told why there is no reply, or needs no telling.
    let explained = false;
    // The memory update and the reply can be pointed at different endpoints, so
    // an upstream error is only actionable if the toast says which one failed.
    let source = 'Auto Summaries API';
    try {
        // Persisting this user turn can move an older message outside the raw
        // context window. Fold that newly aged-out history into memory before
        // building the request so no turn falls between the two. A failed
        // update warns and lets the reply go ahead rather than blocking it.
        if (memoryFirst) await ensureSummaryReadyForSend(signal);

        source = 'Chat API';
        saved = await read(stream.onToken);
        await stream.settle(signal);
    } catch (err) {
        // The server keeps what it had of a reply that an error cut off, as an
        // ordinary reply, unless that was only reasoning: analyzeContext
        // strips thinking, so it would be a blank bubble that never reaches
        // the model again. Leaving the chat (an abort) only stops this page
        // listening, and a lost connection likewise: the reply is still being
        // written, or is saved, and the page goes back for it.
        saved = err.saved;
        explained = true;
        if (err.dropped || signal.reason?.dropped) {
            whenGenerationEnds(() => refreshOpenChat(true));
        } else if (err.name !== 'AbortError') {
            console.error('LLM error:', err);
            showReplyFailure(chatId, `${source}: ${err.message}`, !!saved);
            llm.failureShownFor = chatId;
        }
    } finally {
        stream.stop();
    }

    // The reply was saved to its own chat. Only the open chat is on screen.
    if (state.activeChat?.id !== chatId) {
        loadingContainer.remove();
        return;
    }
    if (!saved) {
        loadingContainer.remove();
        // Nothing kept. A stop is silent and a failure already toasted; a
        // stream that simply completed empty is worth saying out loud.
        if (!explained && !llm.stopRequested) showToast('The model returned no text');
        return;
    }
    // The finished reply goes in before the stream comes out. Taking the
    // stream out first shrinks the transcript by a whole reply for a moment,
    // and a browser that paints or settles its scroll in that moment leaves
    // the view stranded up where it clamped.
    appendMessage('character', saved.content, { saved });
    loadingContainer.remove();
    maybeScrollToBottom();
    // Fold any history displaced by the new reply in the background. The
    // next send's preflight waits for this job if it is still running.
    maybeTriggerSummary();
}
