// ═══════════════════════════════════════════════════════════════════════════
// API LAYER
// ═══════════════════════════════════════════════════════════════════════════
import { downloadUrl, sanitizeFilename, showToast } from './utils.js';

async function apiError(r, fallback) {
    // Signed out behind COZY_PASSWORD (the password changed, or the session
    // ended): every API route answers 401, so go and sign in again.
    if (r.status === 401) location.assign('/login');
    try { const e = await r.json(); return e.error || fallback; } catch { return fallback; }
}

// The build the server last said it is running: every answer names it.
export let serverBuild = null;

// Responses fetched before anything asked for them, each handed out once.
const prefetched = new Map();

/**
 * Start the reads that restoring the last character and chat will make, so
 * boot spends one round trip on them instead of three in a row. The prompts
 * and presets go out with them: each is only asked for once the settings have
 * come back, which is a second round trip in a row. Whatever boot doesn't take
 * is dropped by dropPrefetched() rather than served stale to a later request.
 */
export function prefetchSelection(charId, chatId) {
    const urls = ['/api/characters', '/api/system-prompts', '/api/presets'];
    if (charId) urls.push(`/api/characters/${charId}/chats`);
    if (chatId) urls.push(`/api/chats/${chatId}/messages`);
    for (const url of urls) {
        const response = fetch(url);
        response.catch(() => {});   // one nobody takes must not log as unhandled
        prefetched.set(url, response);
    }
}

export function dropPrefetched() {
    prefetched.clear();
}

async function jsonRequest(url, { method = 'GET', body, fallback = 'Request failed' } = {}) {
    const options = { method };
    if (body !== undefined) {
        options.headers = { 'Content-Type': 'application/json' };
        options.body = JSON.stringify(body);
    }
    const early = method === 'GET' ? prefetched.get(url) : null;
    prefetched.delete(url);
    const r = await (early || fetch(url, options));
    serverBuild = r.headers.get('X-Cozy-Build') || serverBuild;
    if (!r.ok) throw new Error(await apiError(r, fallback));
    return r.json();
}

// When the reply stream being read last heard from the server, as performance.now().
export let replyHeardAt = 0;

/**
 * Read a reply stream to its end, handing `onToken` the text so far as it
 * grows, and `onSent` the message it is the reply to where the request saved
 * that too. Resolves with what the server saved of it, the message or the
 * swipe, or null when it kept nothing. A stream cut off by an error rejects
 * with `saved` on the error, and one the connection dropped with `dropped`:
 * the server is still writing that reply, or has it saved.
 */
async function readReply(res, onToken, onSent) {
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let reasoning = '';
    let content = '';
    let buffer = '';
    let finishReason = null;
    let sawDone = false;
    let saved = null;

    const processLine = (line) => {
        if (line === 'data: [DONE]') { sawDone = true; return; }
        if (!line.startsWith('data: ')) return;
        let json;
        // Ignore unparseable fragments (e.g. a line truncated mid-stream)
        try { json = JSON.parse(line.slice(6)); } catch { return; }
        if (json?.sent) { onSent?.(json.sent); return; }
        if (json?.saved) { saved = json.saved; return; }
        if (json?.error) throw Object.assign(new Error(json.error), { saved });
        finishReason = json?.choices?.[0]?.finish_reason || finishReason;
        const delta = json?.choices?.[0]?.delta || {};
        const reasonTok = delta.reasoning_content || delta.reasoning || '';
        const contentTok = delta.content || '';
        if (reasonTok) reasoning += reasonTok;
        if (contentTok) content += contentTok;
        if (reasonTok || contentTok) {
            // Build combined text: wrap reasoning in thinking tags
            let fullText = '';
            if (reasoning) {
                fullText += '<think>' + reasoning + (content ? '</think>' : '');
            }
            fullText += content;
            onToken(fullText);
        }
    };

    while (true) {
        const { done, value } = await reader.read().catch(err => {
            if (err.name !== 'AbortError') err.dropped = true;
            throw err;
        });
        replyHeardAt = performance.now();
        if (done) {
            // Flush any trailing data left in the buffer. A stream that ends
            // without a final newline (e.g. a cut-off llama.cpp response)
            // strands its last `data:` event here; without this the tail of
            // the message is silently dropped. See issue #7.
            buffer += decoder.decode();
            if (buffer) processLine(buffer);
            break;
        }
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop();
        for (const line of lines) processLine(line);
    }
    // Either way the reply stops mid-sentence and looks finished, so say
    // why. The same two cases routes/llm.py logs.
    if (finishReason === 'length') {
        showToast('The reply was cut off at Max response tokens (Settings \u2192 API).', 'warning', 8000);
    } else if (!sawDone && !finishReason) {
        showToast('The connection closed before the reply finished.', 'error', 8000);
    }
    return saved;
}

async function formRequest(url, fields, fallback) {
    const fd = new FormData();
    for (const [key, value] of Object.entries(fields)) {
        if (value != null) fd.append(key, value);
    }
    const r = await fetch(url, { method: 'POST', body: fd });
    serverBuild = r.headers.get('X-Cozy-Build') || serverBuild;
    if (!r.ok) throw new Error(await apiError(r, fallback));
    return r.json();
}

export const API = {
    // Characters
    async getCharacters() {
        return jsonRequest('/api/characters', { fallback: 'Could not load characters' });
    },
    async createCharacter(data, imageFile) {
        return formRequest('/api/characters', {
            data: JSON.stringify(data),
            image: imageFile,
        }, 'Create failed');
    },
    async updateCharacter(id, data) {
        return jsonRequest(`/api/characters/${id}`, {
            method: 'PUT',
            body: data,
            fallback: 'Update failed',
        });
    },
    async deleteCharacter(id) {
        return jsonRequest(`/api/characters/${id}`, { method: 'DELETE', fallback: 'Delete failed' });
    },
    async toggleCharacterPin(id) {
        return jsonRequest(`/api/characters/${id}/pin`, { method: 'POST', fallback: 'Pin toggle failed' });
    },
    async toggleCharacterArchive(id) {
        return jsonRequest(`/api/characters/${id}/archive`, { method: 'POST', fallback: 'Archive toggle failed' });
    },
    async uploadAvatar(id, file) {
        return formRequest(`/api/characters/${id}/avatar`, { avatar: file }, 'Upload failed');
    },
    async importCard(file) {
        return formRequest('/api/characters/import', { file }, 'Import failed');
    },
    // Import onto an existing character — replaces its card, keeps id and chats
    async importOverCard(id, file) {
        return formRequest(`/api/characters/${id}/import`, { file }, 'Import failed');
    },
    exportCard(id, name, fmt = 'json') {
        // Trigger a browser download — fmt is 'json' or 'png'
        const safeName = sanitizeFilename(name || 'character');
        const ext      = fmt === 'png' ? 'png' : 'json';
        downloadUrl(`/api/characters/${id}/export?fmt=${fmt}`, `${safeName}.${ext}`);
    },
    // Chats
    async getChats(charId) {
        return jsonRequest(`/api/characters/${charId}/chats`, { fallback: 'Could not load chats' });
    },
    async createChat(charId, name) {
        return jsonRequest(`/api/characters/${charId}/chats`, {
            method: 'POST',
            body: { name },
            fallback: 'Chat create failed',
        });
    },
    async markChatOpened(chatId, firstSpeaker) {
        return jsonRequest(`/api/chats/${chatId}/opened`, {
            method: 'POST',
            body: firstSpeaker ? { persona_id: firstSpeaker } : undefined,
            fallback: 'Could not record the open chat',
        });
    },
    async renameChat(chatId, name) {
        return jsonRequest(`/api/chats/${chatId}`, {
            method: 'PUT',
            body: { name },
            fallback: 'Rename failed',
        });
    },
    async updateChat(chatId, fields) {
        return jsonRequest(`/api/chats/${chatId}`, {
            method: 'PUT',
            body: fields,
            fallback: 'Update failed',
        });
    },
    async deleteChat(chatId) {
        return jsonRequest(`/api/chats/${chatId}`, { method: 'DELETE', fallback: 'Delete failed' });
    },
    async importChat(characterId, file) {
        return formRequest(`/api/chats/import?character_id=${characterId}`, { file }, 'Import failed');
    },
    async forkChat(chatId, messageId) {
        return jsonRequest(`/api/chats/${chatId}/fork?message_id=${messageId}`, {
            method: 'POST',
            fallback: 'Fork failed',
        });
    },

    // Auto Summaries
    async runSummary(chatId, { up_to_msg_id = null } = {}) {
        const r = await fetch(`/api/chats/${chatId}/summary/run`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ up_to_msg_id }),
        });
        // 202 = started. Only an explicitly already-running 409 is joinable;
        // other conflicts must remain visible to the caller.
        if (r.status === 202) return r.json();
        if (r.status === 409) {
            const body = await r.json().catch(() => ({}));
            if (body.already_running && body.summary_status) return body;
            throw new Error(body.error || 'Summary run failed');
        }
        if (!r.ok) throw new Error(await apiError(r, 'Summary run failed'));
        return r.json();
    },
    async getSummaryStatus(chatId) {
        return jsonRequest(`/api/chats/${chatId}/summary/status`, { fallback: 'Could not load summary status' });
    },
    async cancelSummary(chatId) {
        return jsonRequest(`/api/chats/${chatId}/summary/cancel`, { method: 'POST', fallback: 'Summary cancel failed' });
    },
    async resetSummary(chatId) {
        return jsonRequest(`/api/chats/${chatId}/summary/reset`, { method: 'POST', fallback: 'Summary reset failed' });
    },
    // Messages
    async getMessages(chatId) {
        return jsonRequest(`/api/chats/${chatId}/messages`, { fallback: 'Could not load messages' });
    },
    async addMessage(chatId, role, content, personaId = null) {
        const payload = { role, content };
        if (personaId != null) payload.persona_id = personaId;
        return jsonRequest(`/api/chats/${chatId}/messages`, {
            method: 'POST',
            body: payload,
            fallback: 'Message save failed',
        });
    },
    async addSwipe(msgId, content) {
        return jsonRequest(`/api/messages/${msgId}/swipes`, {
            method: 'POST',
            body: { content },
            fallback: 'Swipe save failed',
        });
    },

    // Personas
    async getPersonas() {
        return jsonRequest('/api/personas', { fallback: 'Could not load personas' });
    },
    async createPersona(data) {
        return jsonRequest('/api/personas', {
            method: 'POST',
            body: data,
            fallback: 'Create failed',
        });
    },
    async updatePersona(id, data) {
        return jsonRequest(`/api/personas/${id}`, {
            method: 'PUT',
            body: data,
            fallback: 'Update failed',
        });
    },
    async deletePersonaFamily(id) {
        return jsonRequest(`/api/persona-families/${id}`, { method: 'DELETE', fallback: 'Delete failed' });
    },
    async deletePersona(id) {
        return jsonRequest(`/api/personas/${id}`, { method: 'DELETE', fallback: 'Delete failed' });
    },
    /**
     * Ask for the reply to a chat and read it as it is written. The server
     * saves it: as a new message, or as a new swipe of message `swipeOf`.
     * A `payload.user_message` is saved first, and handed to `onSent` once it is.
     */
    async streamChatCompletion(payload, onToken, signal, chatId, { swipeOf = null, onSent } = {}) {
        const target = swipeOf ? `&message_id=${swipeOf}` : '';
        const res = await fetch(`/api/llm/chat?chat_id=${chatId}${target}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
            signal,
        }).catch(err => {
            // The request may have reached the server before the connection
            // went, a phone locked as it left, so the page goes to look.
            if (err.name !== 'AbortError') err.dropped = true;
            throw err;
        });
        if (!res.ok) throw new Error(await apiError(res, 'LLM request failed'));
        return readReply(res, onToken, onSent);
    },
    /**
     * The reply the server is writing for a chat, to read from its first word:
     * `swipeOf` is the message it is a new swipe of, if it is one. Null when
     * there is none. With no `read`, one ended moments ago, so the chat this
     * page holds may be from before it was saved; `failure` is why, when it
     * ended in one that no page has been told of.
     */
    async followReply(chatId, signal) {
        const res = await fetch(`/api/llm/chat?chat_id=${chatId}`, { signal });
        if (!res.ok) throw new Error(await apiError(res, 'Could not rejoin the reply'));
        if (res.status === 204) return null;
        // One that failed with no page there to hear it: why, and nothing to read.
        if (res.headers.get('Content-Type')?.startsWith('application/json')) return { failure: await res.json() };
        return {
            swipeOf: Number(res.headers.get('X-Swipe-Of')) || null,
            read: res.status === 200 ? onToken => readReply(res, onToken) : null,
        };
    },
    async stopReply(chatId) {
        return jsonRequest(`/api/llm/chat?chat_id=${chatId}`, { method: 'DELETE', fallback: 'Stop failed' });
    },
    // A swipe is named by its place among the message's swipes. Two can hold
    // identical text, so the text cannot name one.
    /** Rewrite one swipe of a message, which also puts it on show. */
    async updateMessage(msgId, content, swipeIndex) {
        return jsonRequest(`/api/messages/${msgId}`, {
            method: 'PUT',
            body: { content, swipe_index: swipeIndex },
            fallback: 'Update failed',
        });
    },
    /** Put one swipe of a message on show. */
    async selectSwipe(msgId, swipeIndex) {
        return jsonRequest(`/api/messages/${msgId}`, {
            method: 'PUT',
            body: { swipe_index: swipeIndex },
            fallback: 'Update failed',
        });
    },
    async deleteMessage(msgId) {
        return jsonRequest(`/api/messages/${msgId}`, { method: 'DELETE', fallback: 'Delete failed' });
    },

    // Settings
    async getSettings() {
        return jsonRequest('/api/settings', { fallback: 'Could not load settings' });
    },
    async saveSettings(fields) {
        return jsonRequest('/api/settings', {
            method: 'PUT',
            body: fields,
            fallback: 'Could not save settings',
        });
    },
    async getStorageStats() {
        return jsonRequest('/api/storage-stats', { fallback: 'Could not load storage statistics' });
    },
    async restoreBackup(file) {
        return formRequest('/api/backup/restore', { file }, 'Restore failed');
    },

    // System prompts
    async getSystemPrompts() {
        return jsonRequest('/api/system-prompts', { fallback: 'Could not load prompts' });
    },
    async createSystemPrompt(data) {
        return jsonRequest('/api/system-prompts', {
            method: 'POST',
            body: data,
            fallback: 'Create prompt failed',
        });
    },
    async updateSystemPrompt(id, data) {
        return jsonRequest(`/api/system-prompts/${id}`, {
            method: 'PUT',
            body: data,
            fallback: 'Update prompt failed',
        });
    },
    async deleteSystemPrompt(id) {
        return jsonRequest(`/api/system-prompts/${id}`, {
            method: 'DELETE',
            fallback: 'Delete prompt failed',
        });
    },
    async importSystemPrompt(file) {
        return formRequest('/api/system-prompts/import', { file }, 'Import failed');
    },

    // LLM utility endpoints
    async getModels(profile = 'main') {
        const query = profile === 'main' ? '' : `?profile=${encodeURIComponent(profile)}`;
        return jsonRequest(`/api/llm/models${query}`, { fallback: 'Could not fetch models' });
    },
    async testLLM() {
        return jsonRequest('/api/llm/test', { method: 'POST', fallback: 'Connection test failed' });
    },

    // Presets
    async getPresets() {
        return jsonRequest('/api/presets', { fallback: 'Could not load presets' });
    },
    async createPreset(data) {
        return jsonRequest('/api/presets', {
            method: 'POST',
            body: data,
            fallback: 'Create preset failed',
        });
    },
    async updatePreset(id, data) {
        return jsonRequest(`/api/presets/${id}`, {
            method: 'PUT',
            body: data,
            fallback: 'Update preset failed',
        });
    },
    async deletePreset(id) {
        return jsonRequest(`/api/presets/${id}`, { method: 'DELETE', fallback: 'Delete preset failed' });
    },
    async activatePreset(id) {
        return jsonRequest(`/api/presets/${id}/activate`, {
            method: 'POST',
            fallback: 'Activate preset failed',
        });
    },

    async uploadPersonaAvatar(id, file) {
        return formRequest(`/api/personas/${id}/avatar`, { avatar: file }, 'Upload failed');
    },

    // Lorebooks (standalone DB-backed)
    async getLorebooks() {
        return jsonRequest('/api/lorebooks', { fallback: 'Could not load lorebooks' });
    },
    async getLorebook(id) {
        return jsonRequest(`/api/lorebooks/${id}`, { fallback: 'Could not load lorebook' });
    },
    async createLorebook(data) {
        return jsonRequest('/api/lorebooks', {
            method: 'POST',
            body: data,
            fallback: 'Create lorebook failed',
        });
    },
    async updateLorebook(id, data) {
        return jsonRequest(`/api/lorebooks/${id}`, {
            method: 'PUT',
            body: data,
            fallback: 'Update lorebook failed',
        });
    },
    async deleteLorebook(id) {
        return jsonRequest(`/api/lorebooks/${id}`, { method: 'DELETE', fallback: 'Delete lorebook failed' });
    },
    async embedLorebookInCharacter(bookId, charId, deleteStandalone = false) {
        const qs = deleteStandalone ? '?delete_standalone=1' : '';
        return jsonRequest(`/api/lorebooks/${bookId}/embed-in-character/${charId}${qs}`, {
            method: 'POST',
            fallback: 'Embed failed',
        });
    },
    async importLorebook(file, name) {
        return formRequest('/api/lorebooks/import', { file, name }, 'Import failed');
    },
    exportLorebookUrl(id) {
        return `/api/lorebooks/${id}/export`;
    },
    exportCharacterLorebookUrl(charId) {
        return `/api/characters/${charId}/export-lorebook`;
    },
};
