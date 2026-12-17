// ═══════════════════════════════════════════════════════════════════════════
// API LAYER
// ═══════════════════════════════════════════════════════════════════════════
import { llm } from './state.js';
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

async function jsonRequest(url, { method = 'GET', body, signal, fallback = 'Request failed' } = {}) {
    const options = signal ? { method, signal, cache: 'no-store' } : { method };
    if (body !== undefined) {
        options.headers = { 'Content-Type': 'application/json' };
        options.body = JSON.stringify(body);
    }
    const early = !signal && method === 'GET' ? prefetched.get(url) : null;
    prefetched.delete(url);
    const r = await (early || fetch(url, options));
    serverBuild = r.headers.get('X-Cozy-Build') || serverBuild;
    if (!r.ok) throw Object.assign(new Error(await apiError(r, fallback)), { status: r.status });
    return r.json();
}

// getRandomValues also works over plain HTTP on a home network.
export function newGenerationId() {
    return Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, '0')).join('');
}

function generationUrl(chatId, id) {
    return `/api/llm/chat?chat_id=${chatId}&generation_id=${id}`;
}

// A provider's [DONE] still precedes the SQLite commit. Only Cozy can tell us
// what it kept. A truncated body, even at a line boundary, needs a lookup.
async function readReply(res, id, onToken, onSent, signal, heard) {
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let reasoning = '';
    let content = '';
    let buffer = '';
    let finishReason = null;
    let sawDone = false;
    const cancel = () => reader.cancel().catch(() => {});
    signal.addEventListener('abort', cancel, { once: true });
    try {
        while (true) {
            const { done, value } = await reader.read();
            signal.throwIfAborted();
            heard();
            buffer += decoder.decode(value, { stream: !done });
            const lines = buffer.split('\n');
            if (!done) buffer = lines.pop();
            for (const line of lines) {
                signal.throwIfAborted();
                if (line === 'data: [DONE]') { sawDone = true; continue; }
                if (!line.startsWith('data: ')) continue;
                let json;
                try { json = JSON.parse(line.slice(6)); } catch { continue; }
                if (json?.sent) onSent?.(json.sent);
                if (json?.generation_id === id && json.status) {
                    finishReason = json.finish_reason || finishReason;
                    if (json.error) throw Object.assign(new Error(json.error), { saved: json.saved, terminal: true });
                    if (json.status === 'stopped') llm.stopRequested = true;
                    else if (finishReason === 'length') {
                        showToast('The reply was cut off at Max response tokens (Settings → API).', 'warning', 8000);
                    } else if (!sawDone && !finishReason) {
                        showToast('The connection closed before the reply finished.', 'error', 8000);
                    }
                    return json.saved || null;
                }
                const choice = json?.choices?.[0];
                finishReason = choice?.finish_reason || finishReason;
                const delta = choice?.delta || {};
                const thought = json?.snapshot ? json.reasoning : delta.reasoning_content || delta.reasoning;
                const words = json?.snapshot ? json.content : delta.content;
                if (!thought && !words) continue;
                reasoning += thought || '';
                content += words || '';
                const prefix = reasoning ? '<think>' + reasoning + (content ? '</think>' : '') : '';
                onToken(prefix + content, !!json.snapshot);
            }
            if (done) throw new TypeError('Incomplete reply stream');
        }
    } finally {
        signal.removeEventListener('abort', cancel);
    }
}

async function readGeneration(res, id, chatId, signal, onToken, onSent, heard) {
    signal.throwIfAborted();
    if (!res.ok) {
        const error = new Error(await apiError(res, 'Could not follow the reply'));
        error.status = res.status;
        throw error;
    }
    if (!res.headers.get('Content-Type')?.startsWith('application/json')) {
        return readReply(res, id, onToken, onSent, signal, heard);
    }
    const result = await res.json();
    signal.throwIfAborted();
    if (result.id !== id || result.status === 'running') throw new TypeError('Waiting for the reply');
    // A newer turn, edit or swipe may already have superseded this result.
    // Take the transcript as it stands now, never append a second copy.
    const history = await API.getMessages(chatId, signal);
    signal.throwIfAborted();
    if (result.sent_id) onSent?.(history.find(row => row.id === result.sent_id) || { id: result.sent_id });
    return { ...result, history };
}

// A generation owns the bubble. Each connection to it is disposable. Race
// the read against retirement so a suspended WebKit reader never has to
// acknowledge its abort before a new GET can take over.
async function followGeneration(chatId, id, signal, first, onToken, onSent) {
    const url = generationUrl(chatId, id);
    llm.generationId = id;
    let failures = 0;
    let notice;
    try {
        while (true) {
            signal?.throwIfAborted();
            const listener = new AbortController();
            const current = listener.signal;
            const detach = () => listener.abort();
            const retired = new Promise((_, reject) => {
                current.addEventListener('abort', () => reject(current.reason), { once: true });
            });
            signal?.addEventListener('abort', detach);
            llm.reconnect = () => listener.abort('wake');
            let timer = setTimeout(detach, 15000);
            const heard = () => {
                // The server comments every 15s even during long prompt prefill.
                clearTimeout(timer);
                timer = setTimeout(detach, 45000);
                notice?.remove();
                notice = null;
            };
            const open = first;
            first = null;
            try {
                const response = open ? open(current) : fetch(url, { cache: 'no-store', signal: current });
                const read = Promise.resolve(response).then(res =>
                    readGeneration(res, id, chatId, current, onToken, onSent, heard));
                return await Promise.race([read, retired]);
            } catch (err) {
                signal?.throwIfAborted();
                if (current.reason === 'wake') continue;
                // A lookup may overtake the original POST. Give it time to
                // arrive before returning an unacknowledged turn to the draft.
                const early = !open && err.status === 404 && failures < 3;
                if (err.terminal || (err.status < 500 && err.status !== 429 && !early)) throw err;
            } finally {
                clearTimeout(timer);
                signal?.removeEventListener('abort', detach);
                listener.abort();
            }
            if (!notice && !document.hidden) notice = showToast('Reconnecting to the reply…', 'info', 8000);
            const delay = Math.min(10000, 500 * 2 ** failures++);
            await new Promise(resolve => {
                llm.reconnect = resolve;
                signal?.addEventListener('abort', resolve);
                if (!document.hidden) timer = setTimeout(resolve, delay);
            });
            clearTimeout(timer);
            signal?.removeEventListener('abort', llm.reconnect);
        }
    } finally {
        notice?.remove();
        llm.reconnect = null;
    }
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
    async runSummary(chatId, { up_to_msg_id = null, batch_end_ids } = {}) {
        const r = await fetch(`/api/chats/${chatId}/summary/run`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ up_to_msg_id, batch_end_ids }),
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
    async getMessages(chatId, signal) {
        return jsonRequest(`/api/chats/${chatId}/messages`, { signal, fallback: 'Could not load messages' });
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
    async streamChatCompletion(payload, onToken, signal, chatId, { swipeOf = null, onSent, generationId = newGenerationId() } = {}) {
        const target = swipeOf ? `&message_id=${swipeOf}` : '';
        return followGeneration(chatId, generationId, signal, current => fetch(generationUrl(chatId, generationId) + target, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
            signal: current,
        }), onToken, onSent);
    },
    async generationStatus(chatId, id) {
        const res = await fetch(generationUrl(chatId, id) + '&status=1', {
            cache: 'no-store', signal: AbortSignal.timeout(15000),
        });
        if (res.status === 404) return null;
        if (!res.ok) throw new Error(await apiError(res, 'Could not check the sent message'));
        return res.json();
    },
    /** Discover a reply on opening a chat. Subsequent reads name that exact generation. */
    async followReply(chatId, signal) {
        const res = await fetch(`/api/llm/chat?chat_id=${chatId}`, { signal, cache: 'no-store' });
        if (!res.ok) throw new Error(await apiError(res, 'Could not rejoin the reply'));
        if (res.status === 204) return null;
        if (res.headers.get('Content-Type')?.startsWith('application/json')) return { failure: await res.json() };
        const id = res.headers.get('X-Generation-Id');
        if (res.status === 200 && !id) throw new Error('Reload Cozy to reconnect to this server.');
        return {
            sentId: Number(res.headers.get('X-Sent-Id')) || null,
            swipeOf: Number(res.headers.get('X-Swipe-Of')) || null,
            read: res.status === 200 ? onToken => followGeneration(chatId, id, signal, () => res, onToken) : null,
        };
    },
    async stopReply(chatId, id) {
        return jsonRequest(generationUrl(chatId, id), { method: 'DELETE', fallback: 'Stop failed' });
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
