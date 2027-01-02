// The phone's on-screen keyboard. The page is kept in the view the keyboard
// leaves, and when a tap brings the keyboard up, what has to make way for it
// slides up along with it. None of this belongs to one field: a new one is
// covered by standing in one of BOXES. mobile.css has the layout.

import { state } from './state.js';
import { MOBILE_SHELL_QUERY, keepChatBottom, savePrefs } from './utils.js';
import { SLIDE_MS, springEasing } from './drawer.js';

const TEXT_FIELD = '[contenteditable], textarea:not([readonly]),'
    + ' input:not([type="checkbox"], [type="range"], [type="file"])';
// The long texts the phone opens full screen while they have focus; the same
// list as in mobile.css.
export const FULL_SCREEN_TEXT = '.prompt-section-right > .form-textarea, #settings-extra-params, .lorebook-entry-content';
// What makes way for the keyboard: the lists that fields are in, and what
// stands at the screen's foot.
const BOXES = '#chat-scroll, .scroll-to-bottom-btn.visible, #input-container, .chat-flyout,'
    + ' .settings-pane, #char-modal .modal-body, .setup, .pf-buttons, .confirm-dialog';
const TAP_MS = 1000;     // a field that takes focus this soon after a tap was opened by it
const WAIT_MS = 1000;    // the keyboard is up this soon after that, or isn't coming
const KEYBOARD_PX = 100; // less than this is not a keyboard

const isPhone = () => window.matchMedia(MOBILE_SHELL_QUERY).matches;

/** What the keyboard covers of the screen now. Safari shrinks the visual
 *  viewport for it without changing 100dvh; a pinch zoom shrinks that as well,
 *  and is left to the browser. */
const keyboardHeight = () => isPhone() && window.visualViewport?.scale === 1
    ? document.documentElement.clientHeight - window.visualViewport.height : 0;

let expectedHeight = 0;
let waitTimer = 0;
let slides = [];

/**
 * Fit the page to the view the keyboard leaves, or is about to. A view as tall
 * as the screen has no keyboard, so nothing to follow: an installed iPhone app
 * woken from the lock screen can go on reporting the view as scrolled down
 * after the keyboard has gone, and the page pinned there sat that far down, its
 * foot off the screen and dead to taps. The scroll back to the top undoes
 * whatever of that the browser still holds.
 */
function fitPage() {
    const { style, clientHeight } = document.documentElement;
    const covered = Math.max(keyboardHeight(), expectedHeight);
    const fit = covered > 1;
    if (!fit && isPhone() && window.visualViewport?.scale === 1) window.scrollTo(0, 0);
    keepChatBottom(() => {
        style.setProperty('--settings-viewport-height', fit ? `${clientHeight - covered}px` : '100dvh');
        style.setProperty('--settings-viewport-top', fit ? `${window.visualViewport.offsetTop}px` : '0px');
    });
}

/** Scroll a field's list only as far as it takes to show the field, or the
 *  whole of a message being edited, which ends in Save and Cancel. */
function showField(field) {
    (field.closest('.message-container') ?? field).scrollIntoView({ block: 'nearest' });
}

/** A copy of `box`, held where the box stood. Of what is in it only `shown` is
 *  copied, so a long chat costs no more than a short one, and its last child,
 *  which some rules look for. */
function copyInPlace(box, { rect, shown, top }, height) {
    const copy = box.cloneNode(false);
    const scrolled = [];
    for (const child of new Set([...shown, ...[...box.children].slice(-1)])) {
        const childCopy = copy.appendChild(child.cloneNode(true));
        const inCopy = childCopy.querySelectorAll('*');
        child.querySelectorAll('*').forEach((inner, i) => {
            if (inner.scrollTop) scrolled.push([inCopy[i], inner.scrollTop]);
            if (inner === document.activeElement) inCopy[i].classList.add('focused');
        });
    }
    // A box inside this one has a copy of its own.
    copy.querySelectorAll(BOXES).forEach(inner => inner.remove());
    copy.dataset.keyboardCopy = '';
    copy.ariaHidden = 'true';
    // A second tap would take focus from the field, and the keyboard with it.
    copy.addEventListener('mousedown', e => e.preventDefault());
    Object.assign(copy.style, {
        position: 'fixed', inset: `${rect.top}px auto auto ${rect.left}px`, margin: 0, overflow: 'hidden',
        width: `${rect.width}px`, height: `${height}px`, maxHeight: 'none',
    });
    (box.parentElement.closest(BOXES) ?? box).after(copy);
    copy.getAnimations({ subtree: true }).forEach(animation => animation.cancel());
    scrolled.forEach(([inner, scrollTop]) => { inner.scrollTop = scrollTop; });
    if (shown.length) copy.firstElementChild.style.marginTop = `${top - copy.firstElementChild.getBoundingClientRect().top}px`;
    return copy;
}

/**
 * Run `layOut`, which puts the BOXES where they belong at once, and let each be
 * seen sliding there. What slides is a copy, over the box itself: an iPhone
 * goes by where the field being typed in is at every moment, and moves the
 * whole page if the keyboard is about to cover it.
 */
function slideBoxes(layOut) {
    const measure = ({ box, shown }) => ({
        rect: box.getBoundingClientRect(),
        top: (shown[0] ?? box).getBoundingClientRect().top,
    });
    const boxes = [...document.querySelectorAll(BOXES)]
        // One still on its way in is not seen standing anywhere yet.
        .filter(box => box.checkVisibility({ visibilityProperty: true }) && !box.getAnimations().length)
        .map(box => {
            const { top, bottom } = box.getBoundingClientRect();
            const shown = [...box.children].filter(child => {
                const rect = child.getBoundingClientRect();
                return rect.bottom > top && rect.top < bottom;
            });
            return { box, shown, ...measure({ box, shown }) };
        });
    layOut();
    const timing = {
        duration: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : SLIDE_MS,
        easing: springEasing(0),
    };
    const moved = boxes.map(box => ({ ...box, now: measure(box) }))
        .filter(({ rect, top, now }) => top !== now.top || rect.height !== now.rect.height);
    slides = moved.flatMap(({ box, now, ...was }) => {
        const rise = was.top - now.top;
        // What is in a list can rise further than the list's own edges do, out
        // of sight past the top one and into sight at the bottom one.
        const above = Math.max(0, rise - (was.rect.top - now.rect.top));
        const below = Math.max(0, rise - (was.rect.bottom - now.rect.bottom));
        const copy = copyInPlace(box, was, was.rect.height + below);
        const slide = copy.animate({
            translate: ['0 0', `0 ${-rise}px`],
            clipPath: [`inset(0 0 ${below}px)`, `inset(${above}px 0 0)`],
        }, { ...timing, fill: 'forwards' });
        slide.finished.then(() => copy.remove());
        // All but clear, not hidden: an iPhone draws no caret in a field that can't be seen.
        return [slide, box.animate({ opacity: [0.001, 0.001] }, timing)];
    });
}

function endWait() {
    clearTimeout(waitTimer);
    slides.forEach(slide => slide.finish());
    slides = [];
    expectedHeight = 0;
    fitPage();
}

/**
 * An iPhone says how much its keyboard covers only once that is on its way up,
 * and until then it moves the whole page to keep the field in view. So the page
 * is laid out for the keyboard as the field takes focus, by what it covered
 * last time: the field is then clear of it, and the iPhone has nothing to move.
 * A number's keyboard is not as tall as a sentence's, so each kind of field has
 * its own last time, and one not met yet goes by the last keyboard of any kind.
 * A keyboard that never comes, as with a real one attached, is waited for a
 * second.
 */
function expectKeyboard(field) {
    const heights = state.keyboardHeights;
    const width = window.innerWidth;
    const kind = `${width} ${field.inputMode || field.type || 'text'}`;
    waitTimer = setTimeout(() => {
        const height = keyboardHeight();
        heights[kind] = heights[width] = height > KEYBOARD_PX ? height : 0;
        savePrefs();
        endWait();
    }, WAIT_MS);
    expectedHeight = heights[kind] ?? heights[width] ?? 0;
    if (!expectedHeight) return;
    const layOut = () => {
        fitPage();
        showField(field);
    };
    // A text opened full screen is not where it was tapped any more.
    if (field.matches(FULL_SCREEN_TEXT)) layOut();
    else slideBoxes(layOut);
}

export function bindKeyboard() {
    let tappedAt = -Infinity;
    document.addEventListener('pointerdown', e => {
        if (e.pointerType === 'touch') tappedAt = e.timeStamp;
    }, { capture: true, passive: true });
    document.addEventListener('focusin', e => {
        if (!isPhone() || !e.target.matches(TEXT_FIELD)) return;
        if (keyboardHeight() > 1) showField(e.target);
        else if (e.timeStamp - tappedAt < TAP_MS) expectKeyboard(e.target);
    });
    document.addEventListener('focusout', endWait);
    // The tap that starts a slide ends on a copy, where the field was, and the
    // browser makes it a click on what both stand in, or outside of both. That
    // is how a sheet or a dialog is closed.
    document.addEventListener('click', e => {
        if (document.elementFromPoint(e.clientX, e.clientY)?.closest('[data-keyboard-copy]')) e.stopImmediatePropagation();
    }, { capture: true });
    window.visualViewport?.addEventListener('resize', () => {
        fitPage();
        if (keyboardHeight() > 1 && document.activeElement.matches(TEXT_FIELD)) showField(document.activeElement);
    });
    window.visualViewport?.addEventListener('scroll', fitPage);
    // A woken phone need not say the view changed while it slept.
    document.addEventListener('visibilitychange', fitPage);
    fitPage();
}
