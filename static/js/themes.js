import { state, el } from './state.js';

// ═══════════════════════════════════════════════════════════════════════════
// THEMES
// ═══════════════════════════════════════════════════════════════════════════
export function applyTheme(name) {
    state.theme = name;
    syncThemeColor();
    loadThemeSheet(name).then(syncThemeColor);
}

// Fades the whole page from the theme on show to the one picked, so going from
// dark to light in a dark room isn't a flash. The browser fades between two
// pictures of the page, at the speed set by ::view-transition-group(root) in
// style.css. The browser bar can't be in the picture, so it changes last. A
// browser without view transitions changes at once.
export function fadeToTheme(name) {
    if (!document.startViewTransition) return applyTheme(name);
    state.theme = name;
    document.startViewTransition(() => loadThemeSheet(name)).finished.then(syncThemeColor);
}

// Settles when the sheet is in use, or has failed to load. Asking for another
// one before then leaves it unsettled.
function loadThemeSheet(name) {
    const link = document.getElementById('theme-stylesheet');
    return new Promise(settle => {
        link.onload = link.onerror = settle;
        // themeHref() is the page's own, from the head of index.html.
        link.href = themeHref(name);
    });
}

// The browser bar and an installed app's status or title bar take theme-color,
// so match it to the page background — on the spot for the sheet already loaded, and
// again once a newly chosen sheet arrives.
function syncThemeColor() {
    const pageBg = getComputedStyle(document.body).backgroundColor;
    document.querySelector('meta[name="theme-color"]')?.setAttribute('content', pageBg);
    drawLaunchImage();
}

// While an installed app starts, an iPhone shows plain white or black, by the
// phone's own light or dark setting, until the page has something to draw. An
// image of exactly the screen's size takes its place, so draw one in the
// loading screen's colour. The iPhone keeps the image the page has as the app
// is added to the Home Screen: only a Safari tab needs one (navigator.standalone
// is false there, true in the app and missing elsewhere), and an app added
// earlier has to be added again to get it.
function drawLaunchImage() {
    if (navigator.standalone !== false) return;
    const { width, height } = screen;
    const image = document.createElement('canvas');
    image.width = width * devicePixelRatio;
    image.height = height * devicePixelRatio;
    const ink = image.getContext('2d');
    ink.fillStyle = getComputedStyle(document.documentElement).getPropertyValue('--app-bg');
    ink.fillRect(0, 0, image.width, image.height);
    const link = document.querySelector('link[rel="apple-touch-startup-image"]')
        ?? document.head.appendChild(Object.assign(document.createElement('link'), { rel: 'apple-touch-startup-image' }));
    link.media = `(device-width: ${width}px) and (device-height: ${height}px) and (-webkit-device-pixel-ratio: ${devicePixelRatio}) and (orientation: portrait)`;
    link.href = image.toDataURL();
}

export async function loadThemeList() {
    try {
        const r = await fetch('/api/themes');
        state.themes = await r.json();
        // A saved theme whose file is gone (a retired built-in, a deleted
        // user theme) would leave the page unstyled, so show the default,
        // keeping a light theme light.
        if (!state.themes.includes(state.theme)) applyTheme(state.theme.endsWith('-light') ? 'nanook-light' : 'nanook');
    } catch { state.themes = ['nanook']; }
}

export function renderThemePicker() {
    if (!el.settingsThemeSelect) return;
    el.settingsThemeSelect.innerHTML = '';
    state.themes.forEach(name => {
        const opt = document.createElement('option');
        opt.value = name;
        opt.textContent = name.split('-').map(word => word.charAt(0).toUpperCase() + word.slice(1)).join(' ');
        opt.selected = state.theme === name;
        el.settingsThemeSelect.appendChild(opt);
    });
}
