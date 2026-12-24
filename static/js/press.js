// Press feedback: what a finger is on dims, and fades back when it lifts. This
// module says what is pressed and for how long; how it looks is in style.css,
// under "Pressed by a finger". A mouse has :active.

const PRESSABLE = 'button, label, .about-link, .cozy-select-option, .persona-option, .persona-version, #user-profile, input[type="checkbox"]';
const TYPED_IN = 'textarea, input:not([type="checkbox"], [type="file"])';

const LIST_WAIT = 70;    // ms before a row dims, so that starting to scroll does not do it
const LEAST_SHOWN = 90;  // ms the quickest tap is shown for
const FADE_BACK = 280;   // ms, as releaseDim lasts
const DRAG_PX = 12;

/** What to show as pressed for a finger on `target`: the button, or the whole row that acts as one. */
function pressedBox(target) {
    const hit = target.closest?.(PRESSABLE);
    const control = hit?.control ?? hit;
    if (!control || control.matches(`:disabled, [aria-disabled="true"], label, ${TYPED_IN}`)) return null;
    if (control.type === 'file') return hit;
    if (control.matches('.cozy-select-trigger, [type="checkbox"]')) {
        return control.closest('.settings-pane .settings-row, .sampler-popover-row') ?? control;
    }
    // The swipe arrows are drawn as one button, the pill they share.
    if (control.matches('.char-select-btn, .chat-select-btn, .swipe-btn')) return control.parentElement;
    return control.closest('.persona-actions') ? control : control.closest('.persona-option, .persona-version') ?? control;
}

function inScroller(box) {
    for (let up = box.parentElement; up; up = up.parentElement) {
        if (up.scrollHeight > up.clientHeight + 1 && /auto|scroll/.test(getComputedStyle(up).overflowY)) return true;
    }
    return false;
}

export function bindPressFeedback() {
    const settling = new WeakMap();   // box -> the timer that ends its release
    let press = null;

    const show = shown => {
        const { box } = shown;
        clearTimeout(settling.get(box));
        box.classList.remove('press-released');
        box.classList.add('pressed');
        shown.since = performance.now();
    };
    const release = box => {
        box.classList.remove('pressed');
        box.classList.add('press-released');
        settling.set(box, setTimeout(() => box.classList.remove('press-released'), FADE_BACK));
    };
    const end = tapped => {
        if (!press) return;
        const ended = press;
        press = null;
        clearTimeout(ended.timer);
        if (!ended.since) {
            if (!tapped) return;
            show(ended);
        }
        const left = tapped ? LEAST_SHOWN - (performance.now() - ended.since) : 0;
        settling.set(ended.box, setTimeout(release, left, ended.box));
    };

    document.addEventListener('pointerdown', e => {
        if (e.pointerType !== 'touch' || !e.isPrimary) return;
        const box = pressedBox(e.target);
        if (!box) return;
        press = { box, x: e.clientX, y: e.clientY };
        if (inScroller(box)) press.timer = setTimeout(show, LIST_WAIT, press);
        else show(press);
    }, true);
    document.addEventListener('pointermove', e => {
        if (press && Math.hypot(e.clientX - press.x, e.clientY - press.y) > DRAG_PX) end(false);
    }, true);
    document.addEventListener('pointerup', () => end(true), true);
    document.addEventListener('pointercancel', () => end(false), true);
}
