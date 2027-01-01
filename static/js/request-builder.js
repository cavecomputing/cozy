import { state, el, llm } from './state.js';
import { API } from './api.js';
import { SAMPLER_FIELDS, SAMPLER_DEFAULTS, FIELD_TO_GROUP, INT_PARAMS, API_PARAM_ALIASES } from './sampler.js';
import { updateContextViews } from './context-meter.js';
import { loadLLMSettings } from './llm-settings.js';
import { activeSummaryText } from './summaries.js';
import { showRecoveredReply } from './chats.js';
import { analyzeContext } from './context-analysis.js';

// ═══════════════════════════════════════════════════════════════════════════
// REQUEST BUILDER
// ═══════════════════════════════════════════════════════════════════════════

// Auto Summaries: the stored summary is already held within its size cap
// server-side (enforce_cap), so it's injected as-is.

/**
 * Build an OpenAI-compatible chat completion payload from current state.
 * @param {number} [excludeLastN=0] — drop the last N messages (used for regen)
 */
export function buildChatPayload(excludeLastN = 0, participants) {
    // Context assembly (character/persona/system prompt and the token-budgeted
    // history slice) is handled by analyzeContext.
    const analysis = analyzeContext({ excludeLastN, participants, summaryText: activeSummaryText() });

    // Sampler settings (only include active sampler groups)
    const samplers = {};
    for (const [key, elName] of Object.entries(SAMPLER_FIELDS)) {
        const group = FIELD_TO_GROUP[key];
        if (state.activeSamplers && group && !state.activeSamplers.has(group)) continue;
        const val = el[elName]?.value || SAMPLER_DEFAULTS[key];
        let paramName = key.replace('sampler_', '');
        paramName = API_PARAM_ALIASES[paramName] || paramName;
        const num = INT_PARAMS.has(paramName)
            ? parseInt(val, 10) : parseFloat(val);
        if (!isNaN(num)) samplers[paramName] = num;
    }
    if (samplers.seed === -1) samplers.seed = Math.floor(Math.random() * 2147483647);

    const payload = { model: state.apiModel || '', messages: analysis.messages, ...samplers };

    if (state.extraRequestParams) {
        try {
            const extra = JSON.parse(state.extraRequestParams);
            if (extra && typeof extra === 'object' && !Array.isArray(extra)) {
                Object.assign(payload, extra);
            }
        } catch (e) {
            console.warn('Invalid extra_request_params JSON:', e.message);
        }
    }

    return payload;
}

/** Preview helper — returns the same payload buildChatPayload would send right now. */
export function previewChatPayload() {
    return buildChatPayload(0);
}

/**
 * Preview helper — the System and Post-History boxes in the layout Nanook sends
 * them in, as this same analysis pass rendered them, before the alternation
 * shims. Those belong to the whole-request preview.
 */
export function previewRenderedPrompts() {
    return analyzeContext({ summaryText: activeSummaryText() }).renderedPrompts;
}

/**
 * Ask the LLM for a character response to chat `chatId`, which the server
 * saves: as a new message, or as a new swipe of message `swipeOf`. Resolves
 * with what it saved. `sending` is the message this is the reply to, where it
 * is not saved yet, `{content, persona_id}`: the server saves it with the
 * reply started and hands it to `onSent`.
 * @param {number} [excludeLastN=0] — drop last N messages for regen
 * @param {(text: string) => void} onToken — receives the accumulated streamed text
 */
export async function generateResponse(excludeLastN = 0, onToken, signal, chatId, { swipeOf = null, sending = null, onSent, participants, generationId } = {}) {
    const payload = buildChatPayload(excludeLastN, participants);
    if (!payload.model) throw new Error('No model configured. Check Settings.');
    if (payload.messages.length === 0) throw new Error('No messages to send');
    if (typeof onToken !== 'function') throw new TypeError('Streaming token callback is required');
    if (sending) payload.user_message = sending;
    payload.active_connection_id = state.activeConnectionId;
    payload.shown_messages = state.messages.filter(m => m.id)
        .map(m => [m.id, m.activeSwipeIndex, m.swipes[m.activeSwipeIndex].edited_at ?? null]);
    llm.replyChatId = chatId;
    try {
        return await API.streamChatCompletion(payload, onToken, signal, chatId, { swipeOf, onSent, generationId });
    } catch (err) {
        // Refused because another device switched the connection or changed the
        // chat. Show both as they are now before saying so, so that trying
        // again is all there is to do.
        if (err.status === 409) {
            await loadLLMSettings();
            showRecoveredReply(chatId, { history: await API.getMessages(chatId) });
            updateContextViews();
        }
        throw err;
    }
}
