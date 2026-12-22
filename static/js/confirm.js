// ═══════════════════════════════════════════════════════════════════════════
// CONFIRM DIALOG — promise-based styled replacements for window.confirm()
// and window.prompt()
//
// Both share one overlay. They differ only in whether the text field shows
// and what the promise resolves to, so `isPrompt` is the whole distinction.
// ═══════════════════════════════════════════════════════════════════════════
import { VERSION_RE } from './preset-match.js';

let overlay = null;
let resolveFn = null;
let returnFocus = null;
// Whether that element showed its focus ring when the dialog opened, as it
// does after a key and not a click. Opened by a key, focus goes back to it;
// opened by a click, focus is let go instead, because Safari rings an element
// given focus in code, even after a click and whatever it is told while a key
// is down.
let returnRing = false;
let isPrompt = false;

function build() {
    overlay = document.createElement('div');
    overlay.className = 'confirm-overlay';
    overlay.hidden = true;
    overlay.innerHTML = `
        <div class="confirm-dialog" role="alertdialog" aria-modal="true"
             aria-labelledby="confirm-title" aria-describedby="confirm-message">
            <h3 class="confirm-title" id="confirm-title"></h3>
            <p class="confirm-message" id="confirm-message"></p>
            <div class="confirm-fields">
                <input type="text" class="form-input confirm-input" id="confirm-input"
                       aria-label="Name" autocomplete="off" spellcheck="false" hidden>
                <input type="text" class="form-input confirm-version" placeholder="Version"
                       aria-label="Version, like 1.0" title="Version, like 1.0"
                       inputmode="decimal" autocomplete="off" spellcheck="false" hidden>
            </div>
            <div class="confirm-actions">
                <button type="button" class="btn btn-secondary confirm-cancel"><span>Cancel</span></button>
                <button type="button" class="btn confirm-accept"><span></span></button>
            </div>
        </div>`;
    document.body.appendChild(overlay);

    // Keep clicks from reaching document-level handlers (outside-click
    // closers for flyouts/settings would fire behind the dialog).
    overlay.addEventListener('click', e => {
        e.stopPropagation();
        if (e.target === overlay) close(false);
    });
    overlay.querySelector('.confirm-cancel').addEventListener('click', () => close(false));
    overlay.querySelector('.confirm-accept').addEventListener('click', () => close(true));
    // A nameless preset is never what the caller wants, and a button that
    // accepts a blank field and then silently does nothing is the thing this
    // dialog replaced. Nor is a version that the name could not carry.
    overlay.querySelector('.confirm-fields').addEventListener('input', () => {
        overlay.querySelector('.confirm-accept').disabled = !answerable();
    });
}

/** Whether the fields hold a name, and a version that is blank or <major>.<minor>. */
function answerable() {
    const version = overlay.querySelector('.confirm-version');
    const typed = version.value.trim();
    const valid = version.hidden || !typed || VERSION_RE.test(typed);
    version.setAttribute('aria-invalid', String(!valid));
    return valid && !!overlay.querySelector('.confirm-input').value.trim();
}

function onKeydown(e) {
    if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        close(false);
    } else if (e.key === 'Enter' && isPrompt) {
        // Submit from the field, the way the OS box did.
        e.preventDefault();
        if (answerable()) close(true);
    } else if (e.key === 'Tab') {
        // Focus trap over whatever the dialog is currently showing — the text
        // field joins the cycle in prompt mode and drops out of it otherwise.
        e.preventDefault();
        const fields = [...overlay.querySelectorAll('.confirm-fields > input')];
        const stops = [
            ...fields.filter(field => !field.hidden),
            overlay.querySelector('.confirm-cancel'),
            overlay.querySelector('.confirm-accept'),
        ];
        const at = stops.indexOf(document.activeElement);
        const step = e.shiftKey ? -1 : 1;
        stops[(at + step + stops.length) % stops.length].focus();
    }
}

function close(result) {
    // Read the fields before hiding: cancel, Escape and the backdrop all land
    // here as close(false), which is how they come back as null. A version
    // goes on the end of the name, which is where a preset keeps it.
    const name = overlay.querySelector('.confirm-input').value.trim();
    const version = overlay.querySelector('.confirm-version');
    const value = !version.hidden && version.value.trim() ? `${name} v${version.value.trim()}` : name;
    const answer = isPrompt ? (result ? value : null) : result;
    isPrompt = false;
    overlay.hidden = true;
    document.removeEventListener('keydown', onKeydown, true);
    if (returnRing && document.contains(returnFocus)) returnFocus.focus();
    else document.activeElement?.blur?.();
    returnFocus = null;
    const resolve = resolveFn;
    resolveFn = null;
    resolve?.(answer);
}

/**
 * Open the shared overlay as a confirm, or as a `prompt` with its text field,
 * and wait for the answer. The caller moves focus into it.
 */
function open({ title, message = '', confirmLabel, danger = false, prompt = false }) {
    if (!overlay) build();
    if (resolveFn) close(false); // a second dialog replaces a pending one
    isPrompt = prompt;

    overlay.querySelector('.confirm-title').textContent = title;
    const msgEl = overlay.querySelector('.confirm-message');
    msgEl.textContent = message;
    msgEl.hidden = !message;
    overlay.querySelector('.confirm-input').hidden = !prompt;
    overlay.querySelector('.confirm-version').hidden = true;
    const accept = overlay.querySelector('.confirm-accept');
    accept.querySelector('span').textContent = confirmLabel;
    accept.disabled = false;
    accept.classList.toggle('btn-danger', danger);
    accept.classList.toggle('btn-primary', !danger);

    returnFocus = document.activeElement;
    returnRing = returnFocus?.matches(':focus-visible') ?? false;
    overlay.hidden = false;
    document.addEventListener('keydown', onKeydown, true);
    return new Promise(resolve => { resolveFn = resolve; });
}

/**
 * Show a styled confirm dialog. Resolves true on confirm, false on
 * cancel / Escape / backdrop click.
 *
 * @param {object} opts
 * @param {string} opts.title         — short question ("Delete Alice?")
 * @param {string} [opts.message]     — consequence line under the title
 * @param {string} [opts.confirmLabel='Delete']
 * @param {boolean} [opts.danger=true] — red confirm button when true
 * @returns {Promise<boolean>}
 */
export function confirmDialog({ title, message, confirmLabel = 'Delete', danger = true }) {
    const answer = open({ title, message, confirmLabel, danger });
    overlay.querySelector('.confirm-cancel').focus({ focusVisible: returnRing });
    return answer;
}

/**
 * Ask for one line of text — the styled replacement for window.prompt().
 * Resolves the trimmed string, or null on cancel / Escape / backdrop click,
 * so `if (!name) return;` reads the same as it did around the OS box.
 *
 * @param {object} opts
 * @param {string} opts.title           — what is being named ("Rename preset")
 * @param {string} [opts.value='']      — starting text, selected on open
 * @param {string} [opts.version]       — shows a Version box beside the name,
 *   holding this; a version typed there comes back on the end of the name,
 *   as " v<version>"
 * @param {string} [opts.confirmLabel='Save']
 * @returns {Promise<string|null>}
 */
export function promptDialog({ title, value = '', version, confirmLabel = 'Save' }) {
    const answer = open({ title, confirmLabel, prompt: true });
    overlay.querySelector('.confirm-accept').disabled = !value.trim();
    const versionInput = overlay.querySelector('.confirm-version');
    versionInput.hidden = version === undefined;
    versionInput.value = version || '';
    versionInput.setAttribute('aria-invalid', 'false');
    // Focus the field, not Cancel: renaming starts by replacing what is there.
    const input = overlay.querySelector('.confirm-input');
    input.value = value;
    input.focus();
    input.select();
    return answer;
}
