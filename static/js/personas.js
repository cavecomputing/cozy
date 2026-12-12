import { state, el, icons } from './state.js';
import { API } from './api.js';
import { showToast, savePrefs, applyAvatar, AVATAR, closeRowMenu, toggleRowMenu } from './utils.js';
import { confirmDialog } from './confirm.js';
import { updateContextViews } from './context-meter.js';
import { rerenderMessageText } from './messages.js';

// ═══════════════════════════════════════════════════════════════════════════
// PERSONAS
// ═══════════════════════════════════════════════════════════════════════════

export function renderPersonaList() {
    if (!el.personaList) return;
    // The open form may be seated among the rows about to be discarded, so park
    // it before the wipe and seat it again once the rows it belongs to exist.
    parkPersonaForm();
    el.personaList.innerHTML = '';
    const sceneIds = state.activeChat?.scene_persona_ids || [];

    state.personas.forEach(p => {
        const opt = document.createElement('div');
        opt.className = 'persona-option' + (state.activePersona?.id === p.id ? ' active' : '');
        opt.dataset.personaId = p.id;

        const avatar = document.createElement('div');
        avatar.className = 'avatar small user-avatar';
        applyAvatar(avatar, p, '?', AVATAR.SM);

        const info = document.createElement('div');
        info.className = 'persona-info';
        // A lone persona is the default by definition, so the badge would say nothing.
        if (p.is_default && state.personas.length > 1) {
            const badge = document.createElement('span');
            badge.className = 'persona-default-badge';
            badge.innerHTML = `${icons.STAR}<span>Default</span>`;
            info.appendChild(badge);
        }
        const name = document.createElement('span');
        name.className = 'persona-name';
        name.textContent = p.name;
        name.title = p.name;
        info.appendChild(name);
        if (p.tagline) {
            const tag = document.createElement('span');
            tag.className = 'persona-tagline';
            tag.textContent = p.tagline;
            info.appendChild(tag);
        }

        opt.append(avatar, info);

        // Editing and deleting are in the row's ⋯ menu, as on the chat rows.
        const actions = document.createElement('div');
        actions.className = 'persona-actions';
        const more = document.createElement('button');
        more.className = 'icon-btn persona-menu-btn';
        more.title = 'More actions';
        more.setAttribute('aria-label', 'More actions');
        more.setAttribute('aria-haspopup', 'menu');
        more.setAttribute('aria-expanded', 'false');
        more.innerHTML = icons.MORE;
        more.addEventListener('click', e => {
            e.stopPropagation();
            // A click with no detail came from Enter or Space, not a pointer.
            togglePersonaMenu(more, p, e.detail === 0);
        });
        actions.appendChild(more);

        // The tick brings a persona into the open chat beside the one
        // speaking, who is always in it.
        if (state.activeChat) {
            const speaking = state.activePersona?.id === p.id;
            const inScene = speaking || sceneIds.includes(p.id);
            const tick = document.createElement('button');
            tick.className = 'persona-scene-tick';
            tick.innerHTML = icons.SAVE;
            tick.title = speaking ? 'Speaking now' : inScene ? 'In this chat: click to take out' : 'Bring into this chat';
            tick.setAttribute('aria-label', `${p.name} in this chat`);
            tick.setAttribute('aria-pressed', String(inScene));
            tick.disabled = speaking;
            tick.addEventListener('click', e => {
                e.stopPropagation();
                toggleScenePersona(p);
            });
            actions.appendChild(tick);
        }
        opt.appendChild(actions);

        opt.addEventListener('click', () => selectPersona(p));

        el.personaList.appendChild(opt);
    });
    seatPersonaForm();
}

/** Delete persona `p` once confirmed, speaking as the default if it was speaking. */
export async function deletePersona(p) {
    if (!(await confirmDialog({ title: `Delete persona "${p.name}"?` }))) return;
    try {
        await API.deletePersona(p.id);
        state.personas = state.personas.filter(x => x.id !== p.id);
        if (state.activePersona?.id === p.id) {
            state.activePersona = state.personas.find(x => x.is_default) || state.personas[0];
            rerenderMessageText();
            savePrefs();
        }
        // The card names the others in the chat, who may have included them.
        updateUserProfile();
        renderPersonaList();
        updateContextViews();
    } catch (err) {
        console.error(err);
        showToast('Could not delete persona: ' + err.message);
    }
}

/** Close the persona rows' menu. Returns true when it was open. */
export function closePersonaMenu() {
    return closeRowMenu(el.personaRowMenu, el.personaList, '.persona-menu-btn');
}

/** Open the menu for persona `p` from its ⋯, or close it when it is that
 *  row's menu already showing. Placed in the sidebar's coordinates. */
function togglePersonaMenu(trigger, p, fromKeyboard) {
    toggleRowMenu({
        menu: el.personaRowMenu,
        scope: el.personaList,
        triggerSelector: '.persona-menu-btn',
        trigger,
        idKey: 'personaId',
        id: p.id,
        fromKeyboard,
        container: el.sidebar,
        prepare: menu => {
            // The default persona can't be deleted.
            menu.querySelectorAll('[data-row-delete]').forEach(li => { li.hidden = !!p.is_default; });
        },
        // Out past the Switch Persona menu's right edge, level with the row.
        desktopAnchor: (box, _at, height) => {
            const dropup = el.personaDropup.getBoundingClientRect();
            const row = trigger.closest('.persona-option').getBoundingClientRect();
            return {
                top: Math.min(row.top, dropup.bottom - height) - box.top,
                left: dropup.right + 6 - box.left,
            };
        },
    });
}

export function selectPersona(p) {
    const previous = state.activePersona;
    // Counted before the new speaker leaves the others: with two personas
    // taking turns, the one switched to was the only other.
    const inCompany = scenePersonas().length > 0;
    state.activePersona = p;
    // Record the choice on the open chat, not just in this browser, so the
    // next machine to open it speaks as the same person. Sending a message
    // stores this too; here it covers switching and then walking away.
    // The speaker is never listed among the others in the chat. When there
    // are others, the one who was speaking stays with them; on their own,
    // switching swaps who you are, as it always has.
    const chat = state.activeChat;
    if (chat) {
        const others = scenePersonas().map(x => x.id);
        if (inCompany && previous && previous.id !== p.id && !others.includes(previous.id)) others.push(previous.id);
        chat.persona_id = p.id;
        chat.scene_persona_ids = others;
        API.updateChat(chat.id, { persona_id: p.id, scene_persona_ids: others })
            .catch(err => console.error('Could not save chat persona:', err));
    }
    updateUserProfile();
    rerenderMessageText();
    renderPersonaList();
    savePrefs();
    updateContextViews();
}

/** The personas in the open chat beside the one speaking, in the menu's order. */
function scenePersonas() {
    const ids = state.activeChat?.scene_persona_ids || [];
    return state.personas.filter(p => ids.includes(p.id) && p.id !== state.activePersona?.id);
}

/** Bring persona `p` into the open chat beside the speaker, or take them out. */
export function toggleScenePersona(p) {
    const chat = state.activeChat;
    if (!chat || p.id === state.activePersona?.id) return;
    const ids = scenePersonas().map(x => x.id);
    chat.scene_persona_ids = ids.includes(p.id) ? ids.filter(id => id !== p.id) : [...ids, p.id];
    API.updateChat(chat.id, { scene_persona_ids: chat.scene_persona_ids })
        .catch(err => console.error('Could not save who is in the chat:', err));
    updateUserProfile();
    renderPersonaList();
    updateContextViews();
}

export function updateUserProfile() {
    const p = state.activePersona;
    if (!p) return;
    if (el.userName) el.userName.textContent = p.name;
    // With others in the chat, the card says who they are in place of the tagline.
    const others = scenePersonas().map(x => x.name);
    if (el.userTagline) {
        el.userTagline.textContent = others.length
            ? `with ${new Intl.ListFormat('en').format(others)}`
            : p.tagline || p.description || '';
    }
    if (el.userAvatar) {
        applyAvatar(el.userAvatar, p, '?', AVATAR.SM);
    }
}

// Teardown for the currently-open inline form, or null when none is open. Only
// one form may be live at a time: each showPersonaForm() call attaches a Save
// listener closed over its own `editPersona`, so a second open without a
// teardown would leave two listeners on #pf-save and a single Save click would
// write the same name/tagline/description to *both* personas.
let activePersonaFormCleanup = null;

// Which persona the open form is editing, so it can be put back beside that row
// after a re-render. Null while creating, when the form belongs at the foot of
// the menu under the button that opened it.
let editingPersonaId = null;

/** Send the form back to the foot of the menu, out of the rows' way. */
function parkPersonaForm() {
    if (el.personaForm && el.personaForm.parentElement !== el.personaDropup) {
        el.personaDropup.appendChild(el.personaForm);
    }
}

/**
 * Put the form where the persona it edits is, replacing that row — the fields
 * then sit under the pointer rather than at the foot of a menu that jumped.
 * Falls back to the parked position if the row is gone (deleted elsewhere).
 */
function seatPersonaForm() {
    if (editingPersonaId === null) return;
    const row = el.personaList?.querySelector(`[data-persona-id="${editingPersonaId}"]`);
    if (!row) return;
    row.hidden = true;
    row.after(el.personaForm);
}

/** Tear down the inline persona form if it is open. Safe to call anytime. */
export function closePersonaForm() {
    activePersonaFormCleanup?.();
}

export function showPersonaForm(editPersona = null) {
    if (!el.personaForm) return;
    // Discard any form still open for another persona before rebinding.
    closePersonaForm();
    editingPersonaId = editPersona?.id ?? null;
    el.personaForm.hidden = false;
    // "New persona" does nothing useful while a form is open — creating discards
    // the fields being typed, editing swaps them for a blank set with no warning.
    if (el.personaCreateBtn) el.personaCreateBtn.hidden = true;
    seatPersonaForm();
    const nameInput = el.personaForm.querySelector('#pf-name');
    const taglineInput = el.personaForm.querySelector('#pf-tagline');
    const descInput = el.personaForm.querySelector('#pf-description');
    const avatarPreview = el.personaForm.querySelector('#pf-avatar-preview');
    const saveBtnEl = el.personaForm.querySelector('#pf-save');
    const cancelBtnEl = el.personaForm.querySelector('#pf-cancel');
    const fileInput = el.personaForm.querySelector('#pf-avatar-input');

    nameInput.value = editPersona?.name || '';
    taglineInput.value = editPersona?.tagline || '';
    descInput.value = editPersona?.description || '';
    applyAvatar(avatarPreview, editPersona, '?', AVATAR.SM);

    // One controller owns every listener for this open; aborting it tears them
    // all down cleanly without replacing the buttons in the DOM.
    const ac = new AbortController();
    const { signal } = ac;

    const clearNameError = () => {
        nameInput.removeAttribute('aria-invalid');
        nameInput.removeAttribute('aria-describedby');
        el.personaForm.querySelector('#pf-name-error')?.remove();
    };
    clearNameError();
    // Enter saves and Escape cancels, as in the inline chat rename. Escape has
    // to stop here: the document handler would otherwise take the dropup down
    // with the form.
    nameInput.addEventListener('input', clearNameError, { signal });
    nameInput.addEventListener('keydown', e => {
        if (e.key === 'Enter')  { e.preventDefault(); saveBtnEl.click(); }
        if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); cancelBtnEl.click(); }
    }, { signal });

    let selectedFile = null;
    let objectUrl = null;
    // Clear the previous pick: re-choosing the same file wouldn't fire `change`
    // (the value is unchanged), so the avatar would silently not upload.
    fileInput.value = '';
    fileInput.addEventListener('change', () => {
        if (fileInput.files[0]) {
            if (objectUrl) URL.revokeObjectURL(objectUrl);
            selectedFile = fileInput.files[0];
            objectUrl = URL.createObjectURL(selectedFile);
            applyAvatar(avatarPreview, { avatar_url: objectUrl }, '?', AVATAR.SM);
        }
    }, { signal });

    let cleanedUp = false;
    const cleanup = () => {
        if (cleanedUp) return;
        cleanedUp = true;
        ac.abort();
        // A late cleanup (Save finishing after the form was reopened for someone
        // else) must not hide the form that replaced this one.
        if (activePersonaFormCleanup === cleanup) {
            activePersonaFormCleanup = null;
            el.personaForm.hidden = true;
            el.personaList?.querySelector(`[data-persona-id="${editingPersonaId}"]`)?.removeAttribute('hidden');
            editingPersonaId = null;
            if (el.personaCreateBtn) el.personaCreateBtn.hidden = false;
            parkPersonaForm();
        }
        if (objectUrl) { URL.revokeObjectURL(objectUrl); objectUrl = null; }
        clearNameError();
    };
    activePersonaFormCleanup = cleanup;

    cancelBtnEl.addEventListener('click', () => cleanup(), { signal });

    saveBtnEl.addEventListener('click', async () => {
        const name = nameInput.value.trim();
        clearNameError();
        if (!name) {
            const note = document.createElement('p');
            note.className = 'field-error';
            note.id = 'pf-name-error';
            note.textContent = 'A persona needs a name.';
            nameInput.closest('.pf-row').insertAdjacentElement('afterend', note);
            nameInput.setAttribute('aria-invalid', 'true');
            nameInput.setAttribute('aria-describedby', note.id);
            nameInput.focus({ preventScroll: true });
            return;
        }
        const tagline = taglineInput.value.trim();
        const desc = descInput.value.trim();

        saveBtnEl.disabled = true;
        let persona;
        try {
            persona = editPersona
                ? await API.updatePersona(editPersona.id, { name, tagline, description: desc })
                : await API.createPersona({ name, tagline, description: desc });
        } catch (err) {
            // Nothing was saved, so the form stays open with what was typed.
            console.error(err);
            showToast(err.message || 'Could not save persona', 'error');
            saveBtnEl.disabled = false;
            return;
        }
        // Saved. A picture that then fails (wrong type, too large) is reported
        // on its own, and the list below still gets the persona it was for.
        if (selectedFile) {
            try {
                persona = await API.uploadPersonaAvatar(persona.id, selectedFile);
            } catch (err) {
                showToast(`Persona saved, but its picture was not: ${err.message}`, 'error');
            }
        }
        try {
            // An edit leaves whoever is speaking speaking. A new persona speaks at once.
            await showSavedPersona(editPersona ? state.activePersona?.id : persona.id);
        } catch (err) { console.error(err); showToast(err.message || 'Could not reload personas', 'error'); }
        saveBtnEl.disabled = false;
        cleanup();
    }, { signal });

    // preventScroll: the form sits inside the menu's own scroller, and letting
    // the browser scroll the focused field into view drags the page instead —
    // the jump that made this form hard to type into on a phone. The form is
    // already where the user just tapped; scroll only if seating it left an
    // edge off-screen.
    el.personaForm.scrollIntoView({ block: 'nearest' });
    nameInput.focus({ preventScroll: true });
}

/** Reload the personas after one was saved, and show it everywhere it appears. */
export async function showSavedPersona(id) {
    state.personas = await API.getPersonas();
    state.activePersona = state.personas.find(p => p.id === id) || state.activePersona;
    updateUserProfile();
    rerenderMessageText();
    renderPersonaList();
    savePrefs();
    updateContextViews();
}

export async function loadPersonas() {
    try {
        state.personas = await API.getPersonas();
        if (state._savedPersonaId) {
            state.activePersona = state.personas.find(p => p.id === state._savedPersonaId);
        }
        if (!state.activePersona) {
            state.activePersona = state.personas.find(p => p.is_default) || state.personas[0];
        }
        renderPersonaList();
        updateUserProfile();
    } catch (err) {
        console.error('Failed to load personas:', err);
        showToast('Could not load personas: ' + err.message);
    }
}
