// The phone's sidebar. It lies under the chat, and the chat slides off it to
// the right: at a tap of the menu button, or with a finger dragging across the
// chat, the sidebar or both. A drag moves everything with the finger, and what
// is let go of carries on at the finger's speed. mobile.css has the look.

import { el } from './state.js';
import { MOBILE_SHELL_QUERY } from './utils.js';

export const SLIDE_MS = 450;
const SPRING = 17.5;       // the pull of the spring that slides it, per second
const SIDEBAR_SHIFT = 28;  // % of its width the sidebar itself moves, for depth

export const DRAG_SLOP_PX = 8;    // before it is a drag at all
const SPEED_MS = 90;       // the finger's speed is taken over its last moments
export const COAST_S = 0.25;      // and counts as this much more of the way it was going
// A short pull is enough either way: a drag begun under a right thumb runs out
// of screen before it has gone far. In shares of the sidebar's width.
const OPENS_PAST = 0.12;
const CLOSES_BELOW = 0.77;
// iOS keeps the screen's very edge for its own Back whenever there is an entry
// to go back to, in a Safari tab or in the installed app, and a drag begun
// there showed the sidebar for a moment before iOS cancelled it and went back.
const BACK_EDGE_PX = 20;

/** The CSS easing of a spring that starts at `speed`, in shares of the way left
 *  to go per second, and settles without passing its end. */
export function springEasing(speed) {
    const points = Array.from({ length: 30 }, (_, i) => {
        const t = i / 30 * SLIDE_MS / 1000;
        const gone = 1 - (1 + (SPRING - speed) * t) * Math.exp(-SPRING * t);
        return Math.min(1, Math.max(0, gone)).toFixed(4);
    });
    return `linear(${points.join(', ')}, 1)`;
}

/** Whether a drag let go at `at` (0 shut, 1 open) ends open. `speed` is the
 *  finger's, in sidebar widths a second, and `from` is where it took hold. */
export function endsOpen(at, speed, from) {
    return at + speed * COAST_S > (from < 0.5 ? OPENS_PAST : CLOSES_BELOW);
}

/** The finger's speed as it lets go, in pixels a second, from where it has been
 *  (`{ at, time }`). One that stopped before it lifted throws nothing, and nor
 *  does a touch the browser took away. */
export function fingerSpeed(trail, release) {
    const last = trail.at(-1);
    const first = trail.find(point => last.time - point.time <= SPEED_MS);
    if (release.type !== 'pointerup' || first === last || release.timeStamp - last.time >= SPEED_MS) return 0;
    return (last.at - first.at) / (last.time - first.time) * 1000;
}

const layers = () => [el.sidebar, el.mainContent, el.mobileBackdrop];

/** Put everything where it belongs with the sidebar `at` of the way open. */
function place(at) {
    el.sidebar.style.transform = `translateX(${(at - 1) * SIDEBAR_SHIFT}%)`;
    el.mainContent.style.transform = `translateX(calc(${at} * var(--drawer-width)))`;
    el.mobileBackdrop.style.transform = el.mainContent.style.transform;
    el.mobileBackdrop.style.opacity = at;
}

/** How far open it is drawn at this moment, part-way through a slide too. */
function drawnAt() {
    const { transform } = getComputedStyle(el.mainContent);
    return transform === 'none' ? 0
        : new DOMMatrix(transform).m41 / el.sidebar.getBoundingClientRect().width;
}

let slideTimer = 0;

function slide(open, speed) {
    clearTimeout(slideTimer);
    el.sidebar.classList.add('mobile-open');
    // Reading where it is also draws the backdrop in, so that it has a start to fade from.
    const left = Math.abs(open - drawnAt());
    const easing = springEasing(left ? (open ? speed : -speed) / left : 0);
    for (const layer of layers()) layer.style.transition = `transform ${SLIDE_MS}ms ${easing}, opacity ${SLIDE_MS}ms ${easing}`;
    place(Number(open));
    slideTimer = setTimeout(settle, SLIDE_MS, open);
}

function settle(open) {
    clearTimeout(slideTimer);
    for (const layer of layers()) layer.style.transition = '';
    if (open) {
        // Only now, since it restyles the whole chat; the backdrop has kept
        // fingers off it meanwhile.
        el.mainContent.inert = true;
        el.mainContent.setAttribute('aria-hidden', 'true');
    } else {
        for (const layer of layers()) layer.style.transform = layer.style.opacity = '';
        el.sidebar.classList.remove('mobile-open');
    }
}

export function openMobileSidebar({ speed = 0 } = {}) {
    slide(true, speed);
    el.mobileMenuBtn.setAttribute('aria-expanded', 'true');
    document.body.classList.add('mobile-drawer-open');
    // Into the sidebar, so the keyboard is there too. It has no button of its
    // own to land on; a tap on the chat or a drag to the left closes it.
    el.sidebar.focus({ preventScroll: true });
}

export function closeMobileSidebar({ restoreFocus = true, immediate = false, speed = 0 } = {}) {
    const wasOpen = document.body.classList.contains('mobile-drawer-open');
    document.body.classList.remove('mobile-drawer-open');
    el.mobileMenuBtn.setAttribute('aria-expanded', 'false');
    el.mainContent.inert = false;
    el.mainContent.removeAttribute('aria-hidden');
    if (wasOpen && restoreFocus) el.mobileMenuBtn.focus({ preventScroll: true });
    if (immediate) settle(false);
    else if (el.sidebar.classList.contains('mobile-open')) slide(false, speed);
}

/** Let a finger drag the sidebar open and shut. Touch and pen only: a mouse has
 *  the buttons. `panelOpen()` says whether something else is over the chat. */
export function bindDrawerDrag(panelOpen) {
    const phone = window.matchMedia(MOBILE_SHELL_QUERY);
    let drag = null;

    const begin = e => {
        // A second finger makes it a pinch.
        if (!e.isPrimary) {
            if (!drag?.live) drag = null;
            return;
        }
        // Sideways belongs to a code block, which scrolls that way, and to
        // text being typed or edited, where it moves the caret.
        if (e.pointerType === 'mouse' || !phone.matches
            || e.target.isContentEditable || e.target.closest('pre, textarea, input')) return;
        if (e.currentTarget === el.mainContent && (e.clientX < BACK_EDGE_PX || panelOpen())) return;
        drag = { id: e.pointerId, x: e.clientX, y: e.clientY, live: false };
    };

    const follow = e => {
        if (e.pointerId !== drag?.id) return;
        if (!drag.live) {
            // More sideways than up or down, or it is the start of a scroll.
            const dist = e.clientX - drag.x;
            if (Math.abs(dist) < DRAG_SLOP_PX || Math.abs(dist) < Math.abs(e.clientY - drag.y)) return;
            const at = drawnAt();
            if (dist > 0 ? at > 0.99 : at < 0.01) return;
            // Taken hold of here, so that it doesn't jump by the slop.
            Object.assign(drag, { live: true, x: e.clientX, from: at, at, width: el.sidebar.offsetWidth, trail: [] });
            clearTimeout(slideTimer);
            e.currentTarget.setPointerCapture(e.pointerId);
            el.sidebar.classList.add('mobile-open');
            for (const layer of layers()) layer.style.transition = 'none';
        }
        drag.trail.push({ at: e.clientX, time: e.timeStamp });
        drag.at = Math.min(1, Math.max(0, drag.from + (e.clientX - drag.x) / drag.width));
        place(drag.at);
    };

    const release = e => {
        if (e.pointerId !== drag?.id) return;
        const { live, trail, at, from, width } = drag;
        drag = null;
        if (!live) return;
        const speed = fingerSpeed(trail, e) / width;
        if (endsOpen(at, speed, from)) openMobileSidebar({ speed });
        else closeMobileSidebar({ restoreFocus: false, speed });
    };

    for (const surface of layers()) {
        surface.addEventListener('pointerdown', begin);
        surface.addEventListener('pointermove', follow);
        surface.addEventListener('pointerup', release);
        surface.addEventListener('pointercancel', release);
        surface.addEventListener('held', () => { drag = null; });   // the finger is choosing from a row's tray
        // Taking the capture fires one of these at the row the touch began on
        // too, which bubbles here and is not an end.
        surface.addEventListener('lostpointercapture', e => e.target === surface && release(e));
        // Once the chat is following the finger the touch stays Nanook's. Left to
        // itself iOS starts scrolling as soon as the touch has strayed 10px up
        // or down from where it began, however far sideways it has gone, and a
        // thumb swings in an arc: the drag was cancelled part-way and sprang
        // back. touch-action can't say this, since it is read when the touch
        // starts, so it takes a touchmove listener that isn't passive.
        surface.addEventListener('touchmove', e => {
            if (drag?.live && e.cancelable) e.preventDefault();
        }, { passive: false });
    }
}
