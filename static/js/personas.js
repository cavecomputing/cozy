import { state, el, icons } from './state.js';
import { API } from './api.js';
import { showToast, savePrefs, applyAvatar, AVATAR, closeRowMenu, toggleRowMenu } from './utils.js';
import { confirmDialog } from './confirm.js';
import { updateContextViews } from './context-meter.js';
import { rerenderMessageText } from './messages.js';
import { personaFamilies, shownVersion, versionLine } from './persona-families.js';

// ═══════════════════════════════════════════════════════════════════════════
// PERSONAS
// ═══════════════════════════════════════════════════════════════════════════

export function renderPersonaList() {
    if (!el.personaList) return;
    // The open form may be seated among the rows about to be discarded, so park
    // it before the wipe and seat it again once the rows it belongs to exist.
    parkPersonaForm();
    const scrolled = el.personaList.scrollTop;
    el.personaList.innerHTML = '';
    const sceneIds = state.activeChat?.scene_persona_ids || [];
    const speakerId = state.activePersona?.id;
    const families = personaFamilies(state.personas);

    families.forEach(versions => {
        // A persona with several versions is one row, standing for one of them.
        const p = shownVersion(versions, versionsInUse());
        const speaking = p.id === speakerId;
        const open = versions.length > 1 && state.openFamilies.includes(p.family_id);

        const family = document.createElement('div');
        family.className = 'persona-family' + (speaking ? ' active' : '');
        family.dataset.familyId = p.family_id;

        const opt = document.createElement('div');
        opt.className = 'persona-option' + (speaking ? ' active' : '');

        const avatar = document.createElement('div');
        avatar.className = 'avatar small user-avatar';
        applyAvatar(avatar, p, '?', AVATAR.SM);

        const info = document.createElement('div');
        info.className = 'persona-info';
        // A button, so that the keyboard reaches the row, and a touch on the
        // name is the name's own: a browser hands a touch that lands beside
        // a button to that button, and the version line sits right under.
        const name = document.createElement('button');
        name.type = 'button';
        name.className = 'persona-name';
        const nameText = document.createElement('span');
        nameText.textContent = p.name;
        name.appendChild(nameText);
        name.title = p.name;
        if (families.length > 1 && versions.some(v => v.is_default)) {
            name.insertAdjacentHTML('beforeend', icons.STAR);
            name.lastElementChild.setAttribute('aria-hidden', 'true');
            name.title = `${p.name} (default persona)`;
            name.setAttribute('aria-label', name.title);
        }
        info.appendChild(name);
        if (versions.length > 1) {
            // The line under the name says which version this is, and opens the rest.
            const toggle = document.createElement('button');
            toggle.type = 'button';
            toggle.className = 'persona-tagline persona-versions-btn';
            toggle.setAttribute('aria-label', `${open ? 'Hide' : 'Show'} versions of ${p.name}, ${p.version_name}`);
            toggle.setAttribute('aria-expanded', String(open));
            toggle.innerHTML = `<span></span>${icons.CHEVDOWN}`;
            toggle.firstChild.textContent = p.version_name;
            toggle.addEventListener('click', e => {
                e.stopPropagation();
                state.openFamilies = open
                    ? state.openFamilies.filter(id => id !== p.family_id)
                    : [...state.openFamilies, p.family_id];
                savePrefs();
                renderPersonaList();
                const redrawn = el.personaList.querySelector(`[data-family-id="${p.family_id}"]`);
                redrawn.scrollIntoView({ block: 'nearest' });
                // The button pressed went with the old rows. Its successor has
                // the focus, so Enter again closes what Enter opened.
                redrawn.querySelector('.persona-versions-btn').focus({ preventScroll: true, focusVisible: e.detail === 0 });
            });
            info.appendChild(toggle);
        } else if (p.tagline) {
            const tag = document.createElement('span');
            tag.className = 'persona-tagline';
            tag.textContent = p.tagline;
            info.appendChild(tag);
        }

        opt.append(avatar, info, rowActions(p, String(p.id),
            speaking ? 'speaker' : versions.some(v => sceneIds.includes(v.id))));
        opt.addEventListener('click', e => pickSpeaker(e, p, '.persona-option.active .persona-name'));
        family.appendChild(opt);

        if (open) {
            const list = document.createElement('div');
            list.className = 'persona-versions';
            // Your own versions are a choice of one. Anyone else's carry the
            // tick that brings that version into the chat.
            const yours = versions.some(v => v.id === speakerId);
            versions.forEach(v => {
                const row = document.createElement('div');
                row.className = 'persona-version' + (v.id === speakerId ? ' active' : '');
                if (yours) row.insertAdjacentHTML('beforeend', '<span class="persona-version-radio"></span>');
                const text = document.createElement('div');
                text.className = 'persona-info';
                const label = document.createElement('button');
                label.type = 'button';
                label.className = 'persona-version-name';
                label.textContent = v.version_name;
                label.title = v.version_name;
                label.setAttribute('aria-pressed', String(v.id === speakerId));
                text.appendChild(label);
                row.append(text, rowActions(v, `v${v.id}`, yours ? null : sceneIds.includes(v.id)));
                row.addEventListener('click', e => pickSpeaker(e, v, '.persona-version.active .persona-version-name'));
                list.appendChild(row);
            });
            const add = document.createElement('button');
            add.type = 'button';
            add.className = 'persona-version persona-version-add add-row';
            add.innerHTML = `${icons.PLUS}<span>New version</span>`;
            add.addEventListener('click', e => {
                e.stopPropagation();
                showPersonaForm(null, { versionOf: p });
            });
            list.appendChild(add);
            family.appendChild(list);
        }
        el.personaList.appendChild(family);
    });
    el.personaList.scrollTop = scrolled;
    seatPersonaForm();
}

// Keyboard selection redraws the list. Keep Tab beside the chosen name.
function pickSpeaker(event, persona, selector) {
    selectPersona(persona);
    if (event.detail === 0) el.personaList.querySelector(selector)?.focus({ preventScroll: true });
}

/** Ids of the versions in use, likeliest first: the one speaking, those in
 *  the open chat with them, then the one each persona last spoke as. */
export function versionsInUse() {
    return [state.activePersona?.id, ...(state.activeChat?.scene_persona_ids || []), ...Object.values(state.lastVersions)];
}

/** Make `p` the one speaking. The version that spoke until now is the one its
 *  persona's row goes back to showing. */
function speakAs(p) {
    const last = state.activePersona;
    if (last) state.lastVersions[last.family_id] = last.id;
    state.activePersona = p;
}

/**
 * The end of a persona's row, or of one version's: its ⋯ and, with a chat
 * open, the tick that brings it into the chat beside the one speaking.
 * `menuKey` names the row to the ⋯ menu: a persona's id, or "v" and a
 * version's. `tick` is true or false for in the chat or not, 'speaker' for
 * the one speaking, who is always in it, so the tick is filled and can't be
 * pressed. A null tick leaves it out on the speaker's own versions.
 */
function rowActions(p, menuKey, tick) {
    const actions = document.createElement('div');
    actions.className = 'persona-actions';
    if (menuKey.startsWith('v')) {
        const edit = document.createElement('button');
        edit.type = 'button';
        edit.className = 'icon-btn persona-version-edit';
        edit.textContent = 'Edit';
        edit.setAttribute('aria-label', `Edit ${p.version_name} version of ${p.name}`);
        edit.addEventListener('click', e => {
            e.stopPropagation();
            showPersonaForm(p, { editVersion: true });
        });
        actions.appendChild(edit);
    }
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
        togglePersonaMenu(more, p, menuKey, e.detail === 0);
    });
    actions.appendChild(more);

    if (state.activeChat && tick !== null) {
        const speaking = tick === 'speaker';
        const button = document.createElement('button');
        button.className = 'persona-scene-tick';
        button.innerHTML = icons.SAVE;
        button.title = speaking ? 'Speaking now' : tick ? 'In this chat: click to take out' : 'Bring into this chat';
        const who = menuKey.startsWith('v') ? `${p.name}, ${p.version_name}` : p.name;
        button.setAttribute('aria-label', speaking ? `${who} is speaking` : `${who} in this chat`);
        button.setAttribute('aria-pressed', String(!!tick));
        button.disabled = speaking;
        button.addEventListener('click', e => {
            e.stopPropagation();
            toggleScenePersona(p);
        });
        actions.appendChild(button);
    }
    return actions;
}

/**
 * Delete a persona once confirmed: every version of it from its own row, or
 * the one version `only` from that version's row. If it was speaking, another
 * version of it speaks, or the default.
 */
export async function deletePersona(p, only = false) {
    const versions = only ? [p] : state.personas.filter(x => x.family_id === p.family_id);
    const title = only
        ? `Delete the ${p.version_name} version of "${p.name}"?`
        : versions.length > 1 ? `Delete "${p.name}" and its ${versions.length} versions?` : `Delete persona "${p.name}"?`;
    if (!(await confirmDialog({ title }))) return;
    let result;
    try {
        result = only ? await API.deletePersona(p.id) : await API.deletePersonaFamily(p.family_id);
    } catch (err) {
        console.error(err);
        showToast('Could not delete persona: ' + err.message);
        return;
    }
    const removed = new Set(versions.map(v => v.id));
    state.personas = state.personas.filter(x => !removed.has(x.id));
    const heir = state.personas.find(x => x.id === result.replacement_id);
    if (heir && p.is_default) heir.is_default = 1;
    // A cached chat can be reopened without a fetch. Mirror the database's
    // replacement speaker and the removal of each deleted scene member.
    for (const chat of new Set([...state.chats, state.activeChat])) {
        if (!chat) continue;
        if (removed.has(chat.persona_id)) chat.persona_id = heir?.id ?? null;
        chat.scene_persona_ids = (chat.scene_persona_ids || []).filter(id => !removed.has(id));
    }
    if (removed.has(state.lastVersions[p.family_id])) delete state.lastVersions[p.family_id];
    if (!heir) state.openFamilies = state.openFamilies.filter(id => id !== p.family_id);
    if (removed.has(state.activePersona?.id)) {
        state.activePersona = null;
        return selectPersona(heir || state.personas.find(x => x.is_default) || state.personas[0]);
    }
    savePrefs();
    // The card names the others in the chat, who may have included them.
    updateUserProfile();
    renderPersonaList();
    updateContextViews();
}

/** Close the persona rows' menu. Returns true when it was open. */
export function closePersonaMenu() {
    return closeRowMenu(el.personaRowMenu, el.personaList, '.persona-menu-btn');
}

/** Open the menu for persona `p` from its ⋯, or close it when it is that
 *  row's menu already showing. Placed in the sidebar's coordinates. `key` is
 *  the row's: "v" and an id for the row of one version among several. */
function togglePersonaMenu(trigger, p, key, fromKeyboard) {
    const version = key.startsWith('v');
    toggleRowMenu({
        menu: el.personaRowMenu,
        scope: el.personaList,
        triggerSelector: '.persona-menu-btn',
        trigger,
        idKey: 'personaId',
        id: key,
        fromKeyboard,
        container: el.sidebar,
        prepare: menu => {
            const shared = state.personas.some(x => x.family_id === p.family_id && x.id !== p.id);
            const edit = menu.querySelector('[data-action="edit"]');
            edit.parentElement.hidden = version;
            edit.querySelector('span').textContent = shared ? 'Edit name and picture' : 'Edit';
            menu.querySelector('[data-action="new-version"]').parentElement.hidden = version;
            menu.querySelector('[data-action="delete"] span').textContent = version ? 'Delete version' : 'Delete';
            // The default persona can't be deleted. One version of it can.
            const kept = !version && state.personas.some(x => x.family_id === p.family_id && x.is_default);
            menu.querySelectorAll('[data-row-delete]').forEach(li => { li.hidden = !!kept; });
        },
        // Out past the Switch Persona menu's right edge, level with the row.
        desktopAnchor: (box, _at, height) => {
            const dropup = el.personaDropup.getBoundingClientRect();
            const row = trigger.closest('.persona-option, .persona-version').getBoundingClientRect();
            return {
                top: Math.min(row.top, dropup.bottom - height) - box.top,
                left: dropup.right + 6 - box.left,
            };
        },
    });
}

// Saves for the same chat must reach the server in click order. A slow
// request for another chat should never hold up the one on screen.
const pendingSelections = new Map();

function saveChatPersonas(chat, others) {
    const fields = { persona_id: state.activePersona.id, scene_persona_ids: others };
    Object.assign(chat, fields);
    const previous = pendingSelections.get(chat.id);
    const save = () => API.updateChat(chat.id, fields);
    const done = (previous ? previous.done.then(save) : save())
        .catch(err => showToast('Could not save chat personas: ' + err.message))
        .finally(() => {
            if (pendingSelections.get(chat.id)?.done === done) pendingSelections.delete(chat.id);
        });
    pendingSelections.set(chat.id, { fields, done });
}

/** A list fetched during a save can arrive with the old speaker. Keep
 *  the latest choice on the row even if the save finishes before the
 *  list arrives, or before the user actually clicks it. */
export async function getChatsWithSelections(charId) {
    const pending = new Map(pendingSelections);
    const chats = await API.getChats(charId);
    for (const chat of chats) {
        const selection = pendingSelections.get(chat.id) || pending.get(chat.id);
        if (selection) Object.assign(chat, selection.fields);
    }
    return chats;
}

export function restoreChatPersonas(chat) {
    const speaker = state.personas.find(p => p.id === chat.persona_id);
    if (speaker) speakAs(speaker);
    else if (state.activePersona) {
        // This chat has no saved speaker yet. Keep the inherited voice on
        // the chat, even if the user leaves without sending a message.
        chat.persona_id = state.activePersona.id;
        chat.scene_persona_ids = scenePersonas()
            .filter(p => p.family_id !== state.activePersona.family_id).map(p => p.id);
    }
    updateUserProfile();
    renderPersonaList();
}

export function selectPersona(p) {
    const previous = state.activePersona;
    // Counted before the new speaker leaves the others: with two personas
    // taking turns, the one switched to was the only other.
    const inCompany = scenePersonas().length > 0;
    speakAs(p);
    // Record the choice on the open chat, not just in this browser, so the
    // next machine to open it speaks as the same person. Sending a message
    // stores this too; here it covers switching and then walking away.
    // The speaker is never listed among the others in the chat. When there
    // are others, the one who was speaking stays with them; on their own,
    // switching swaps who you are, as it always has.
    const chat = state.activeChat;
    if (chat) {
        // One version of a persona is in a chat at a time, so the others keep
        // no version of the new speaker, and a speaker who only changed
        // version doesn't stay behind as their old one.
        const others = scenePersonas().filter(x => x.family_id !== p.family_id).map(x => x.id);
        if (inCompany && previous && previous.family_id !== p.family_id && !others.includes(previous.id)) others.push(previous.id);
        saveChatPersonas(chat, others);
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

/** Bring persona `p` into the open chat beside the speaker, or take them out.
 *  Coming in, it takes the place of any other version of itself. */
export function toggleScenePersona(p) {
    const chat = state.activeChat;
    if (!chat || p.family_id === state.activePersona?.family_id) return;
    const others = scenePersonas();
    const rest = others.filter(x => x.family_id !== p.family_id).map(x => x.id);
    saveChatPersonas(chat, others.some(x => x.id === p.id) ? rest : [...rest, p.id]);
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
        const versions = state.personas.filter(x => x.family_id === p.family_id);
        const company = others.length ? `with ${new Intl.ListFormat('en').format(others)}` : '';
        el.userTagline.textContent = versionLine(p, versions, company);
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

// Where the open form sits among the rows, so it can be put back there after
// a re-render: `{ familyId, editing }`. Editing, it takes the place of the
// persona's rows; adding a version, it follows them. Null for a new persona,
// when the form belongs at the foot of the menu under the button that opened it.
let formSeat = null;

/** Send the form back to the foot of the menu, out of the rows' way. */
function parkPersonaForm() {
    if (el.personaForm && el.personaForm.parentElement !== el.personaDropup) {
        el.personaDropup.appendChild(el.personaForm);
    }
}

/**
 * Put the form where the persona it is about is — the fields then sit under
 * the pointer rather than at the foot of a menu that jumped. Falls back to
 * the parked position if the rows are gone (deleted elsewhere).
 */
function seatPersonaForm() {
    const rows = formSeat && el.personaList?.querySelector(`[data-family-id="${formSeat.familyId}"]`);
    if (!rows) return;
    rows.hidden = formSeat.editing;
    rows.after(el.personaForm);
}

/** Tear down the inline persona form if it is open. Safe to call anytime. */
export function closePersonaForm() {
    activePersonaFormCleanup?.();
}

/**
 * Open the form: to edit `editPersona`, or for a new persona. `versionOf`
 * makes the new one another version of that persona, and `copyOf` starts it
 * with that persona's words, and for a persona of its own, its picture.
 */
export function showPersonaForm(editPersona = null, { versionOf = null, copyOf = null, editVersion = false } = {}) {
    if (!el.personaForm) return;
    // Discard any form still open for another persona before rebinding.
    closePersonaForm();
    const about = editPersona || versionOf;
    formSeat = about && { familyId: about.family_id, editing: !!editPersona };
    el.personaForm.hidden = false;
    // "New persona" does nothing useful while a form is open — creating discards
    // the fields being typed, editing swaps them for a blank set with no warning.
    if (el.personaCreateBtn) el.personaCreateBtn.hidden = true;
    seatPersonaForm();
    const nameInput = el.personaForm.querySelector('#pf-name');
    const versionInput = el.personaForm.querySelector('#pf-version');
    const taglineInput = el.personaForm.querySelector('#pf-tagline');
    const descInput = el.personaForm.querySelector('#pf-description');
    const avatarPreview = el.personaForm.querySelector('#pf-avatar-preview');
    const saveBtnEl = el.personaForm.querySelector('#pf-save');
    const cancelBtnEl = el.personaForm.querySelector('#pf-cancel');
    const fileInput = el.personaForm.querySelector('#pf-avatar-input');

    // A version owns only its label and description. The main row edits
    // the shared identity, plus the story details for a standalone persona.
    const isVersion = editVersion || !!versionOf;
    const shared = editPersona && !editVersion && state.personas.some(
        p => p.family_id === editPersona.family_id && p.id !== editPersona.id);
    const title = el.personaForm.querySelector('#pf-title');
    title.hidden = !isVersion && !shared;
    title.textContent = isVersion
        ? `${versionOf ? 'New version of' : 'Edit version of'} ${about.name}`
        : shared ? 'Name and picture for all versions' : '';
    nameInput.closest('.pf-row').hidden = isVersion;
    versionInput.hidden = versionInput.labels[0].hidden = !isVersion;
    taglineInput.hidden = taglineInput.labels[0].hidden = isVersion || !!shared;
    descInput.hidden = descInput.labels[0].hidden = !!shared;
    descInput.labels[0].className = isVersion ? 'form-label' : 'pf-label';
    descInput.labels[0].querySelector('span').hidden = !isVersion;
    descInput.placeholder = isVersion ? 'Describe this version…' : 'Description (sent to LLM)';
    const from = editPersona || copyOf;
    nameInput.value = about?.name || (copyOf ? `${copyOf.name} copy` : '');
    versionInput.value = editVersion ? editPersona.version_name : '';
    taglineInput.value = from?.tagline || '';
    descInput.value = from?.description || '';
    if (!isVersion) applyAvatar(avatarPreview, from, '?', AVATAR.SM);
    saveBtnEl.firstElementChild.textContent = versionOf ? 'Create version' : copyOf ? 'Create persona' : 'Save';
    const first = isVersion ? versionInput : nameInput;

    // One controller owns every listener for this open; aborting it tears them
    // all down cleanly without replacing the buttons in the DOM.
    const ac = new AbortController();
    const { signal } = ac;

    const clearNameError = () => {
        for (const input of [nameInput, versionInput]) {
            input.removeAttribute('aria-invalid');
            input.removeAttribute('aria-describedby');
        }
        el.personaForm.querySelector('#pf-name-error')?.remove();
    };
    clearNameError();
    // Enter saves and Escape cancels, as in the inline chat rename. Escape has
    // to stop here: the document handler would otherwise take the dropup down
    // with the form.
    for (const input of [nameInput, versionInput]) {
        input.addEventListener('input', clearNameError, { signal });
        input.addEventListener('keydown', e => {
            if (e.key === 'Enter')  { e.preventDefault(); saveBtnEl.click(); }
            if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); cancelBtnEl.click(); }
        }, { signal });
    }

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
            el.personaList?.querySelector('.persona-family[hidden]')?.removeAttribute('hidden');
            formSeat = null;
            if (el.personaCreateBtn) el.personaCreateBtn.hidden = false;
            parkPersonaForm();
        }
        if (objectUrl) { URL.revokeObjectURL(objectUrl); objectUrl = null; }
        clearNameError();
    };
    activePersonaFormCleanup = cleanup;

    cancelBtnEl.addEventListener('click', () => cleanup(), { signal });

    saveBtnEl.addEventListener('click', async () => {
        const name = first.value.trim();
        clearNameError();
        if (!name) {
            const note = document.createElement('p');
            note.className = 'field-error';
            note.id = 'pf-name-error';
            note.textContent = isVersion ? 'Enter a label for this version.' : 'A persona needs a name.';
            (isVersion ? first : first.closest('.pf-row')).insertAdjacentElement('afterend', note);
            first.setAttribute('aria-invalid', 'true');
            first.setAttribute('aria-describedby', note.id);
            first.focus();
            return;
        }
        const fields = isVersion ? { version_name: name } : { name };
        if (!taglineInput.hidden) fields.tagline = taglineInput.value.trim();
        if (!descInput.hidden) fields.description = descInput.value.trim();

        saveBtnEl.disabled = true;
        const chatId = state.activeChat?.id;
        let persona;
        try {
            persona = editPersona
                ? await API.updatePersona(editPersona.id, fields)
                : await API.createPersona({ ...fields, version_of: versionOf?.id });
        } catch (err) {
            // Nothing was saved, so the form stays open with what was typed.
            console.error(err);
            showToast(err.message || 'Could not save persona', 'error');
            saveBtnEl.disabled = false;
            return;
        }
        // Saved. A picture that then fails (wrong type, too large) is reported
        // on its own, and the list below still gets the persona it was for.
        try {
            // A copy starts with the same picture, as a file of its own. A
            // version already shares its persona's.
            const picture = selectedFile || (copyOf?.avatar_url && !versionOf
                && new File([await (await fetch(copyOf.avatar_url)).blob()], copyOf.avatar_path));
            if (!isVersion && picture) persona = await API.uploadPersonaAvatar(persona.id, picture);
        } catch (err) {
            showToast(`Persona saved, but its picture was not: ${err.message}`, 'error');
        }
        // A new version is shown among the versions it joined.
        if (versionOf && !state.openFamilies.includes(persona.family_id)) state.openFamilies.push(persona.family_id);
        try {
            // Only a brand-new persona takes over the chat that created it.
            await showSavedPersona(about || copyOf ? null : persona.id, chatId);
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
    first.focus({ preventScroll: true });
    // A copy's name is there to be typed over.
    if (copyOf && !isVersion) first.select();
}

/** Reload the personas after one was saved, and show it everywhere it appears. */
export async function showSavedPersona(newId, chatId) {
    state.personas = await API.getPersonas();
    if (newId && chatId === state.activeChat?.id) {
        const created = state.personas.find(p => p.id === newId);
        if (created) return selectPersona(created);
    }
    state.activePersona = state.personas.find(p => p.id === state.activePersona?.id) || state.activePersona;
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
