// ═══════════════════════════════════════════════════════════════════════════
// ENTRY POINT — orchestrates all modules
// ═══════════════════════════════════════════════════════════════════════════
import { state, el, llm, icons, initElements } from './state.js';
import { API, prefetchSelection, dropPrefetched, serverBuild } from './api.js';
import {
    autoResize, scrollToBottom, showToast, Flyouts, savePrefs, closeMobileSidebar,
    debounce, updateComposerState, atGlidePosition, copyText, stopGeneration, MOBILE_SHELL_QUERY,
    withBusy, flashSettingsSavedTick, toggleSidebar, dismissApiNotice, updateTabTitle, keepChatBottom,
    updateScrollButton, closeExportMenu, bindExportMenu, openSettingsSection,
} from './utils.js';
import { applyTheme, loadThemeList, renderThemePicker } from './themes.js';
import { loadCharacters, refreshCharacters, selectCharacter, deleteCharacter, renderCharList, toggleCharMenu, closeCharMenu, setArchived, toggleArchivedSection, refreshRecentTimes, toggleRecentMenu } from './characters.js';
import { selectChat, createNewChat, deleteChat, exportChat, startChatRename, importChat, handleChatImportFile, renderChats, refreshOpenChat, refreshChats, switchBranch, toggleChatMenu, closeChatMenu } from './chats.js';
import { startEditing, finishEditing, handleSwipeAction, drawnMessages, drawOlderMessages, drawOlderNearTop, shownText, updateTopButtons } from './messages.js';
import { Modal } from './modal.js';
import { loadPersonas, refreshPersonas, showPersonaForm, closePersonaForm, closePersonaMenu, deletePersona } from './personas.js';
import { handleSend } from './send.js';
import {
    loadLLMSettings, saveLLMSettings, queueLLMSettingsSave, queueMainApiKeySave,
    flushLLMSettingsSave,
    browseModels, browseSummaryModels, closeModelMenu, closeSummaryModelMenu,
    selectModelFromMenu, selectSummaryModelFromMenu, testLLMConnection,
    activatePreset, createNewPreset, renamePreset, deletePreset, searchModelsFromInput,
    searchSummaryModelsFromInput, clearModelListCache, clearSummaryModelListCache, showSummaryFallbacks,
    showEndpointFormat, markExtraParams,
} from './llm-settings.js';
import {
    loadSystemPrompts, selectSystemPrompt, createSystemPrompt, renameSystemPrompt,
    deleteSystemPrompt,
    savePromptFields, syncActivePromptFromEditors,
    previewSystemPrompt, importSystemPrompt, handleSystemPromptImportFile,
    exportSystemPrompt, exportPreviewPayload, switchPromptBuilderMode, showPromptBoxes,
    previewFilledPrompt, exportFilledPrompt,
} from './system-prompts.js';
import { loadLorebooks, refreshLorebooks, renderLorebookList, selectLorebook, canLeaveLorebook, newLorebook, saveLorebook, deleteLorebook, addEntry, handleEntriesClick, filterEntries, renderLorebookFlyout, onLorebookSelectChange, importLorebook, handleImportFile, exportLorebook, loadAuthorNote, scheduleAuthorNoteSave, flushAuthorNote, updateAuthorNoteCounter } from './lorebooks.js';
import { SAMPLER_FIELDS, SAMPLER_DEFAULTS, resetActiveSamplers, updateContextSizeWarning } from './sampler.js';
import { initTooltips } from './tooltips.js';
import { clearAllDrafts, saveDraft } from './drafts.js';
import { initSlashCommands, updateSlashCommands, handleSlashKeydown, closeSlashCommands } from './slash-commands.js';
import { updateContextMeter, updateContextViews, initContextMeter, setContextMeterVisible } from './context-meter.js';
import { enhanceSettingsSelects, closeOpenSelectMenu } from './custom-select.js';
import { openSetup } from './setup.js';
import { dialogueStart, matchDialogue } from './rp-dialogue.js';
import { confirmDialog } from './confirm.js';
import { initStorageStats, loadStorageStats } from './storage-stats.js';
import {
    initSummaryHandlers, renderMemorySummaryCard, setSummaryBudgetChangeHandler, trackHistorySave,
} from './summaries.js';

// Configure markdown renderer — GFM + line-break-to-<br> like most chat apps
marked.use({ breaks: true, gfm: true });

// RP dialogue extension — wrap "quoted speech" in a styled span. Which marks
// count as quotes lives in rp-dialogue.js, so the German and guillemet
// conventions get styled too, not just the English pair.
marked.use({
    extensions: [{
        name: 'rpDialogue',
        level: 'inline',
        start: dialogueStart,
        tokenizer(src) {
            const found = matchDialogue(src);
            if (!found) return;
            const token = { type: 'rpDialogue', ...found, tokens: [] };
            this.lexer.inline(token.text, token.tokens);
            return token;
        },
        renderer(token) {
            // Put back the marks the reply actually used. The job here is to
            // style the speech, not to anglicise its punctuation.
            return `<span class="rp-dialogue">${token.open}${this.parser.parseInline(token.tokens)}${token.close}</span>`;
        },
    }],
});

// ═══════════════════════════════════════════════════════════════════════════
// PREFS (localStorage)
// ═══════════════════════════════════════════════════════════════════════════
function loadPrefs() {
    try {
        const p = JSON.parse(localStorage.getItem('cozy/prefs') || '{}');
        state.theme            = p.theme             || 'cozy';
        state.chatSize         = p.chatSize         || 'medium';
        state.sendWithEnter    = p.sendWithEnter !== false;
        state._savedActiveId   = p.activeCharId     || null;
        state._savedChatId     = p.activeChatId     || null;
        state._savedPersonaId  = p.activePersonaId  || null;
        state.openFamilies     = p.openFamilies     || [];
        state.lastVersions     = p.lastVersions     || {};
        state.settingsSection  = p.settingsSection  || 'general';
    } catch { /* ignore */ }
}

// ═══════════════════════════════════════════════════════════════════════════
// SETTINGS NAV (macOS-style two-pane)
// ═══════════════════════════════════════════════════════════════════════════
const isMobileSettings = () => window.matchMedia(MOBILE_SHELL_QUERY).matches;

// The long texts the phone opens full screen while they have focus; the same
// list as in mobile.css.
const FULL_SCREEN_TEXT = '.prompt-section-right > .form-textarea, #settings-extra-params, .lorebook-entry-content';

function applySettingsSection(key, { drillIntoOnMobile = false } = {}) {
    state.settingsSection = key;
    for (const sec of el.settingsPane.querySelectorAll('.settings-section')) {
        sec.hidden = sec.dataset.section !== key;
    }
    for (const btn of el.settingsNav.querySelectorAll('.settings-nav-item')) {
        const active = btn.dataset.section === key;
        btn.classList.toggle('active', active);
        btn.setAttribute('aria-selected', String(active));
    }
    if (drillIntoOnMobile && isMobileSettings()) {
        el.settingsShell.classList.add('in-detail');
    }
    el.settingsPane.scrollTop = 0;
    updateSettingsHeader();
    if (key === 'general' && !el.settingsFlyout.hidden) {
        void loadStorageStats();
    }
    if (key === 'summaries') showSummaryFallbacks();
    // The open chat's card may have changed since the page was last shown.
    if (key === 'prompt') showPromptBoxes();
    savePrefs();
}

/**
 * Peel whichever dropdown is open inside Settings, innermost first. Returns
 * true when one was closed, which is how Escape knows to stop.
 */
function closeOpenSettingsMenu() {
    if (closeOpenSelectMenu()) return true;
    if (isMobileSettings() && document.activeElement?.matches(FULL_SCREEN_TEXT)) {
        document.activeElement.blur();
        return true;
    }
    if (el.modelPickerMenu?.hidden === false) { closeModelMenu(); return true; }
    if (el.summaryModelPickerMenu?.hidden === false) { closeSummaryModelMenu(); return true; }
    const menu = el.settingsFlyout.hidden ? null : el.settingsFlyout.querySelector('.export-menu:not([hidden])');
    // Focus is on the trigger already when the menu was opened by click, but
    // not when the user tabbed into an item — and hiding the menu under a
    // focused item would drop focus to the body.
    const trigger = menu?.closest('.export-dropdown')?.querySelector('[aria-haspopup]');
    if (!closeExportMenu(menu)) return false;
    trigger?.focus();
    return true;
}

// ── Backup and restore (General → Storage) ─────────────────────────────────
// Download is a plain navigation so the browser streams the zip straight to
// disk. Restore replaces the whole data directory, so it asks first and
// reloads afterwards: every list on screen belongs to the database that just
// went away.
function bindBackupHandlers() {
    const closeMenu = bindExportMenu(el.backupBtn, el.backupMenu);
    el.backupExport?.addEventListener('click', () => {
        closeMenu();
        showToast('Preparing backup…', 'info', 2000);
        window.location.href = '/api/backup';
    });
    el.backupRestore?.addEventListener('click', () => { closeMenu(); el.backupFile?.click(); });
    el.backupFile?.addEventListener('change', async e => {
        const file = e.target.files?.[0];
        e.target.value = '';
        if (!file) return;
        const ok = await confirmDialog({
            title: 'Restore from this backup?',
            message: `Everything Cozy has now (chats, characters, personas, settings) `
                + `is deleted and replaced with the contents of ${file.name}. This cannot be undone.`,
            confirmLabel: 'Replace everything',
        });
        if (!ok) return;
        try {
            await API.restoreBackup(file);
            clearAllDrafts();
            showToast('Backup restored. Reloading…', 'success');
            setTimeout(() => window.location.reload(), 900);
        } catch (err) {
            showToast(err.message || 'Restore failed', 'error', 6000);
        }
    });
}

function updateSettingsHeader() {
    const mobile = isMobileSettings();
    const detail = mobile && el.settingsShell.classList.contains('in-detail');
    const title = document.getElementById('settings-title');
    const page = el.settingsPane.querySelector('.settings-section:not([hidden])');
    title.textContent = detail
        ? document.getElementById(page.getAttribute('aria-labelledby')).textContent
        : 'Settings';
    // The phone's back arrow leaves a page for the list, and the list for the chat.
    el.settingsBackBtn.setAttribute('aria-label', detail ? 'Back to settings list' : 'Back to chat');

    // The same actions sit below the desktop menu or above the phone's fields.
    // On the phone Help belongs in the title bar, even on a page with no preview.
    const actions = document.getElementById('settings-actions');
    const help = document.getElementById('settings-page-help');
    const { section, helpModal } = page.dataset;
    actions.dataset.section = section;
    el.testApi.hidden = section !== 'api';
    el.syspromptPreview.hidden = section !== 'api';
    el.promptRenderedBtn.hidden = section !== 'prompt';
    help.dataset.help = helpModal || '';
    if (mobile) {
        title.after(help);
        actions.prepend(el.syspromptPreview);
        help.hidden = !detail || !helpModal;
        actions.hidden = !detail || (el.syspromptPreview.hidden && el.promptRenderedBtn.hidden);
        if (!actions.hidden) page.prepend(actions);
    } else {
        el.settingsNav.after(actions);
        actions.prepend(el.testApi);
        actions.append(help);
        help.hidden = !helpModal;
        actions.hidden = !helpModal;
    }
}

/** The phone's settings list names each page's current choice beside it. */
function showSettingsListValues() {
    const chosen = select => select?.selectedOptions[0];
    const books = el.lorebookList ? [...el.lorebookList.options].filter(o => o.value).length : 0;
    const values = {
        general: chosen(el.settingsThemeSelect)?.textContent,
        api: el.apiModel?.value || 'No model',
        prompt: chosen(el.syspromptSelect)?.dataset.label,
        lorebooks: books === 1 ? '1 book' : `${books || 'No'} books`,
    };
    for (const span of el.settingsNav.querySelectorAll('.settings-nav-value')) {
        span.textContent = values[span.closest('.settings-nav-item').dataset.section] || '';
    }
}

function exitSettingsDetail() {
    const wasDetail = el.settingsShell?.classList.contains('in-detail');
    el.settingsShell?.classList.remove('in-detail');
    // Back from a page slides the list in; opening Settings on it does not.
    el.settingsShell?.classList.toggle('popped', wasDetail && !el.settingsFlyout.hidden);
    updateSettingsHeader();
    showSettingsListValues();
    if (wasDetail && !el.settingsFlyout.hidden) focusSettingsList();
}

/**
 * Put the keyboard on the chosen page in Settings' list. Only on the desktop:
 * a phone has no keyboard to move, and its row would show the focus ring as
 * if it had been tapped.
 */
function focusSettingsList() {
    if (!isMobileSettings()) el.settingsNav.querySelector('.settings-nav-item.active')?.focus({ focusVisible: settingsByKeyboard });
}

function setSamplerPopoverOpen(open) {
    if (!el.samplerPopover || !el.samplerConfigureBtn) return;
    el.samplerPopover.hidden = !open;
    el.samplerConfigureBtn.setAttribute('aria-expanded', String(open));
}

/**
 * Close the innermost thing open inside Settings, if anything is: Esc and Back
 * both peel these before they touch the panel that holds them. Returns true
 * when one went.
 */
function closeInnerLayer() {
    if (settingsSubmodal) {
        closeSettingsSubmodal(settingsSubmodal);
        return true;
    }
    if (!el.settingsFlyout.hidden && el.samplerPopover?.hidden === false) {
        setSamplerPopoverOpen(false);
        el.samplerConfigureBtn.focus();
        return true;
    }
    // Last layer before the whole panel: a model picker or an import/export
    // menu open inside Settings used to drop straight through to
    // closeAllExcept(), which shut the whole flyout and lost the user's place
    // over a dropdown they only wanted to dismiss.
    return closeOpenSettingsMenu();
}

// The drawer counts once it is open, which the body's class says; the
// sidebar's own is already on while a finger is still bringing it in from the
// edge. A Back entry pushed in the middle of that drag would give iOS
// something to go back to, and the rest of the swipe to its own Back.
const panelOpen = () => !el.settingsFlyout.hidden || !el.chatFlyout.hidden
    || el.memoryFlyout?.hidden === false || el.personaDropup.classList.contains('show')
    || !document.getElementById('char-modal').hidden || document.body.classList.contains('mobile-drawer-open');

const setupOpen = () => !document.getElementById('setup').hidden;

function blurSettingsFlyoutFocus() {
    if (el.settingsFlyout.contains(document.activeElement)) {
        document.activeElement.blur();
    }
}

// Settings sub-modals — the five help panels and the request preview. They open
// at the same spot above the settings flyout, so only one is up at a time, and
// closing the flyout takes it along rather than leaving it over the chat.
let settingsSubmodal = null;
let settingsSubmodalReturnFocus = null;

// Settings and its help pages move focus in when they open and back to their
// button when they close, and Safari rings a button focused that way even
// after a click. So each notes whether focus showed its ring when it opened,
// as it does only after a key. Opened by a key, focus goes in and back with
// its ring. Opened by a click, it goes in without one and is let go on
// closing rather than handed back: Safari rings any focus moved while a key is
// down, whatever it is told, so Escape would ring the button again.
let settingsByKeyboard = false;
let submodalByKeyboard = false;

function openSettingsSubmodal(modal) {
    if (!modal) return;
    // Read the trigger before closing the previous panel: that close restores
    // focus to *its* trigger, which is what we would otherwise record here.
    const trigger = document.activeElement;
    const byKeyboard = trigger?.matches(':focus-visible') ?? false;
    closeSettingsSubmodal(settingsSubmodal);
    settingsSubmodalReturnFocus = trigger;
    settingsSubmodal = modal;
    submodalByKeyboard = byKeyboard;
    modal.hidden = false;
    // Each opens at its top: a preview is drawn afresh, and a page left
    // scrolled would reopen partway down.
    modal.querySelector('.modal-body').scrollTop = 0;
    // The first button showing: the back button on a desktop, the X on a phone.
    [...modal.querySelectorAll('button')].find(button => button.checkVisibility())?.focus({ focusVisible: submodalByKeyboard });
}

function closeSettingsSubmodal(modal) {
    if (!modal) return;
    modal.hidden = true;
    if (modal === settingsSubmodal) settingsSubmodal = null;
    if (submodalByKeyboard && document.contains(settingsSubmodalReturnFocus)) {
        settingsSubmodalReturnFocus.focus();
    } else if (modal.contains(document.activeElement)) {
        document.activeElement.blur();
    }
    settingsSubmodalReturnFocus = null;
}

function closeSettingsFlyout() {
    const restoreFocus = el.settingsFlyout.contains(document.activeElement)
        || settingsSubmodal?.contains(document.activeElement);
    // Ahead of the blur, so focus lands on the trigger and is cleared with the
    // rest of the flyout instead of being left inside a hidden subtree.
    closeSettingsSubmodal(settingsSubmodal);
    blurSettingsFlyoutFocus();
    el.settingsFlyout.hidden = true;
    setSamplerPopoverOpen(false);
    exitSettingsDetail();
    if (restoreFocus && settingsByKeyboard) (isMobileSettings() ? el.mobileMenuBtn : el.settingsBtn)?.focus();
}

// ═══════════════════════════════════════════════════════════════════════════
// SIDEBAR HELPERS
// ═══════════════════════════════════════════════════════════════════════════
function openMobileSidebar() {
    el.sidebar.classList.add('mobile-open');
    el.mobileBackdrop.classList.add('show');
    el.mobileMenuBtn?.setAttribute('aria-expanded', 'true');
    document.body.classList.add('mobile-drawer-open');
    if (el.mainContent) {
        el.mainContent.inert = true;
        el.mainContent.setAttribute('aria-hidden', 'true');
    }
    // Into the drawer, so the keyboard is there too. It has no button of its
    // own to land on; a tap outside or a drag to the left closes it.
    el.sidebar.focus({ preventScroll: true });
}

function bindResponsiveShellHandlers() {
    // On mobile, move modals out of sidebar so CSS fixed positioning works
    // (transform on sidebar creates a new containing block that breaks fixed)
    const mobileQuery = window.matchMedia(MOBILE_SHELL_QUERY);
    function handleMobileModals(mq) {
        const sheets = [el.chatFlyout, el.memoryFlyout].filter(Boolean);
        if (mq.matches) {
            document.querySelectorAll('#sidebar .modal-overlay').forEach(m => {
                document.body.appendChild(m);
            });
            // The composer flyouts render as fixed bottom sheets on mobile.
            // Inside #input-wrapper (position:relative + z-index:1) their
            // z-index is trapped below the body-level sheet backdrop, which
            // then paints over them — hoist them to <body> like the modals.
            sheets.forEach(s => document.body.appendChild(s));
        } else {
            // Move them back for desktop flyout positioning
            document.querySelectorAll('body > .modal-overlay').forEach(m => {
                el.sidebar.appendChild(m);
            });
            // Desktop popovers anchor absolutely to #input-wrapper
            sheets.forEach(s => el.inputWrapper?.appendChild(s));
        }
        // The composer placeholder carries the slash hint on desktop only.
        updateComposerState();
    }
    handleMobileModals(mobileQuery);
    mobileQuery.addEventListener('change', handleMobileModals);
}

function bindSheetBackdropHandlers() {
    // On mobile the composer flyouts render as bottom sheets over a dimmed
    // backdrop. Watch the flyouts' hidden attribute so every open/close path
    // (toggle buttons, outside clicks, Escape, chat selection) stays in sync.
    // The backdrop is display:none outside the mobile media query, so the
    // .show class is harmless on desktop.
    const backdrop = document.getElementById('sheet-backdrop');
    if (!backdrop) return;
    const sheets = [el.chatFlyout, el.memoryFlyout].filter(Boolean);
    const sync = () => {
        backdrop.classList.toggle('show', sheets.some(s => !s.hidden));
    };
    const observer = new MutationObserver(sync);
    sheets.forEach(s => observer.observe(s, { attributes: true, attributeFilter: ['hidden'] }));
    backdrop.addEventListener('click', () => Flyouts.closeAllExcept(null));
    sync();
}

// A panel dragged toward the edge it came from follows the finger, then either
// carries on out or springs back. The drawer goes left, and can be taken
// anywhere since a vertical touch on it is the list's to scroll (the browser
// takes that one over and cancels ours); a sheet goes down, from its grabber.
// The drawer also comes in the same way, dragged to the right across the chat.
// Touch and pen only: a mouse has the buttons.
const DRAG_SLOP_PX = 8;            // before it is a drag at all
const DRAG_CLOSE_PX = 80;          // far enough to mean it
const DRAG_FLICK_PX_PER_MS = 0.5;  // or quick enough to mean it from less
// A drag to the right opens the drawer from anywhere on the chat but the
// screen's very edge. iOS keeps that edge for its own Back whenever there is
// an entry to go back to, in a Safari tab or in the installed app, and a drag
// begun there showed the drawer for a moment before iOS cancelled it and went
// back.
const DRAG_OPEN_FROM_PX = 20;
// It takes less to bring the drawer in than to put it away: a drag begun
// under a right thumb runs out of screen before it has gone far.
const DRAG_OPEN_PX = 40;

const flicked = (dist, ms) => dist > 20 && dist / ms > DRAG_FLICK_PX_PER_MS;

// Carries a dragged panel the rest of the way from wherever the finger left it,
// then hands it back to its classes.
function settleDrag(panel, backdrop, transform, opacity, done) {
    panel.style.transition = 'transform var(--motion-base) ease-out';
    panel.style.transform = transform;
    if (backdrop) {
        backdrop.style.transition = 'opacity var(--motion-base)';
        backdrop.style.opacity = opacity;
    }
    setTimeout(() => {
        done();
        panel.style.transition = panel.style.transform = '';
        if (backdrop) backdrop.style.transition = backdrop.style.opacity = '';
    }, 180);
}

function bindDragToClose(panel, handle, { vertical, close, backdrop, when = () => true }) {
    const toward = vertical ? 1 : -1;   // which way along the axis is out
    const axis = vertical ? 'Y' : 'X';
    let drag = null;                    // the touch being followed

    handle.addEventListener('pointerdown', e => {
        if (e.pointerType === 'mouse' || !when()) return;
        drag = { id: e.pointerId, x: e.clientX, y: e.clientY, at: e.timeStamp, dist: 0, live: false };
    });

    handle.addEventListener('pointermove', e => {
        if (e.pointerId !== drag?.id) return;
        const dist = toward * (vertical ? e.clientY - drag.y : e.clientX - drag.x);
        if (!drag.live) {
            if (dist < DRAG_SLOP_PX) return;
            drag.live = true;
            handle.setPointerCapture(e.pointerId);
            panel.style.transition = 'none';
            if (backdrop) backdrop.style.transition = 'none';
        }
        drag.dist = Math.max(0, dist);
        panel.style.transform = `translate${axis}(${toward * drag.dist}px)`;
        if (backdrop) {
            backdrop.style.opacity = 1 - Math.min(1, drag.dist / (vertical ? panel.offsetHeight : panel.offsetWidth));
        }
    });

    const release = e => {
        if (e.pointerId !== drag?.id) return;
        const { live, dist, at } = drag;
        drag = null;
        if (!live) return;
        const away = e.type === 'pointerup' && (dist > DRAG_CLOSE_PX || flicked(dist, e.timeStamp - at));
        settleDrag(panel, backdrop, `translate${axis}(${away ? toward * 100 : 0}%)`, away ? 0 : 1,
            () => { if (away) close(); });
    };
    handle.addEventListener('pointerup', release);
    handle.addEventListener('pointercancel', release);
    // Closed from under the finger. Taking the capture fires one of these at
    // the row the touch began on too, which bubbles here and is not an end.
    handle.addEventListener('lostpointercapture', e => e.target === handle && release(e));
}

// The drawer shows while the finger brings it in, but is only opened (focus,
// the chat made inert) once let go far enough; short of that it goes back.
function bindSwipeToOpen() {
    const panel = el.sidebar, backdrop = el.mobileBackdrop;
    const drawerShell = window.matchMedia(MOBILE_SHELL_QUERY);
    const offset = dist => `translateX(calc(-100% - var(--frame-left) + ${dist}px))`;
    let drag = null;

    el.mainContent.addEventListener('pointerdown', e => {
        // A second finger makes it a pinch.
        if (!e.isPrimary) {
            if (!drag?.live) drag = null;
            return;
        }
        // Sideways belongs to a code block, which scrolls that way, and to
        // text being typed or edited, where it moves the caret.
        if (e.pointerType === 'mouse' || e.clientX < DRAG_OPEN_FROM_PX || !drawerShell.matches || panelOpen()
            || e.target.isContentEditable || e.target.closest('pre, textarea, input')) return;
        drag = { id: e.pointerId, x: e.clientX, y: e.clientY, at: e.timeStamp, dist: 0, live: false };
    });

    el.mainContent.addEventListener('pointermove', e => {
        if (e.pointerId !== drag?.id) return;
        const dist = e.clientX - drag.x;
        if (!drag.live) {
            // More sideways than up or down, or it is the start of a scroll.
            if (dist < DRAG_SLOP_PX || dist < Math.abs(e.clientY - drag.y)) return;
            drag.live = true;
            panel.style.transition = backdrop.style.transition = 'none';
            panel.classList.add('mobile-open');
            backdrop.classList.add('show');
        }
        drag.dist = Math.min(Math.max(0, dist), panel.offsetWidth);
        panel.style.transform = offset(drag.dist);
        backdrop.style.opacity = drag.dist / panel.offsetWidth;
    });

    // Once the drawer is following the finger the touch stays Cozy's. Left to
    // itself iOS starts scrolling the chat as soon as the touch has strayed
    // 10px up or down from where it began, however far sideways it has gone,
    // and a thumb swings in an arc: the drag was cancelled part-way and the
    // drawer sprang back shut. touch-action can't say this, since it is read
    // when the touch starts, so it takes a touchmove listener that isn't
    // passive.
    el.mainContent.addEventListener('touchmove', e => {
        if (drag?.live && e.cancelable) e.preventDefault();
    }, { passive: false });

    const release = e => {
        if (e.pointerId !== drag?.id) return;
        const { live, dist, at } = drag;
        drag = null;
        if (!live) return;
        // Far enough counts even when the browser took the touch away.
        const open = dist > DRAG_OPEN_PX || (e.type === 'pointerup' && flicked(dist, e.timeStamp - at));
        settleDrag(panel, backdrop, open ? 'translateX(0)' : offset(0), open ? 1 : 0,
            () => open ? openMobileSidebar() : closeMobileSidebar({ restoreFocus: false }));
    };
    el.mainContent.addEventListener('pointerup', release);
    el.mainContent.addEventListener('pointercancel', release);
}

function bindSwipeToClose() {
    bindDragToClose(el.sidebar, el.sidebar, {
        vertical: false,
        close: closeMobileSidebar,
        backdrop: el.mobileBackdrop,
        when: () => el.sidebar.classList.contains('mobile-open'),
    });
    const sheetBackdrop = document.getElementById('sheet-backdrop');
    for (const sheet of [el.chatFlyout, el.memoryFlyout].filter(Boolean)) {
        bindDragToClose(sheet, sheet.querySelector('.sheet-grabber'), {
            vertical: true,
            close: () => Flyouts.closeAllExcept(null),
            backdrop: sheetBackdrop,
        });
    }
}

/**
 * A drag on the phone moves a list that has somewhere to go, or nothing:
 * never the page itself, which is pinned to the screen. A drag that starts
 * on a pop-up, or on the dimmed page around one, looks no further than the
 * pop-up, so it never moves the chat or the settings page behind it either.
 * On an iPhone a drag nothing took went to the page: under an open sheet it
 * scrolled what was behind, and with the keyboard up it slid the whole
 * screen around and held the gestures after it until it settled, so the
 * chat would not scroll. Refusing the touch itself holds wherever the
 * browser would have sent it, which a style can't promise.
 *
 * A finger shifts a little even in a tap, and that much is left alone: an
 * iPhone sends no click for a tap whose movement was refused. A button with
 * nowhere to scroll went dead to every tap that was not perfectly still:
 * Send, or Save and Cancel under an edit at the end of the chat.
 */
function bindPageScrollLock() {
    const POPUPS = '#sheet-backdrop, #mobile-backdrop, .chat-flyout, .dropup-content, .confirm-overlay,'
        + ' .cozy-select-menu, .export-menu, .sampler-popover, .slash-command-menu';
    let startX = 0, startY = 0;
    document.addEventListener('touchstart', e => {
        startX = e.touches[0].clientX;
        startY = e.touches[0].clientY;
    }, { passive: true });
    document.addEventListener('touchmove', e => {
        // A text field keeps its own drags: the caret, and its own scrolling.
        // Sideways drags are the drawer's or a wide code block's, and a page
        // zoomed in is the browser's to pan.
        const popup = e.target.closest(POPUPS);
        if ((!popup && !isMobileSettings()) || !e.cancelable || e.touches.length > 1
            || e.target.matches('textarea, input:not([type="checkbox"])')
            || window.visualViewport?.scale > 1) return;
        const dx = e.touches[0].clientX - startX, dy = e.touches[0].clientY - startY;
        if (Math.hypot(dx, dy) < DRAG_SLOP_PX || Math.abs(dx) > Math.abs(dy)) return;
        const end = popup ? popup.parentElement : document.documentElement;
        for (let box = e.target; box && box !== end; box = box.parentElement) {
            const room = box.scrollHeight - box.clientHeight;
            // Safari's positions come in fractions, hence the pixel of slack.
            if (room > 1 && /auto|scroll/.test(getComputedStyle(box).overflowY)
                && (dy > 0 ? box.scrollTop > 1 : box.scrollTop < room - 1)) return;
        }
        e.preventDefault();
    }, { passive: false });
}

function bindFlyoutHandlers() {
    // Register flyouts so only one is open at a time
    Flyouts.register('settings', () => {
        closeSettingsFlyout();
    });
    Flyouts.register('chat', () => {
        el.chatFlyout.hidden = true;
        el.chatFlyoutBtn?.setAttribute('aria-expanded', 'false');
    });
    Flyouts.register('memory', () => {
        if (el.memoryFlyout) el.memoryFlyout.hidden = true;
        el.memoryFlyoutBtn?.setAttribute('aria-expanded', 'false');
        flushAuthorNote();
    });
    Flyouts.register('persona', closePersonaDropup);
}

// Hiding the dropup leaves #persona-inline-form with hidden=false, so without
// this the form (and its Save listener, bound to one specific persona) survives
// out of sight and comes back on the next open.
function closePersonaDropup() {
    el.personaDropup.classList.remove('show');
    el.personaDropup.setAttribute('aria-hidden', 'true');
    closePersonaForm();
    closePersonaMenu();
}

function bindSidebarHandlers() {
    // Mobile sidebar
    el.mobileMenuBtn?.addEventListener('click', openMobileSidebar);
    el.mobileBackdrop?.addEventListener('click', closeMobileSidebar);
    document.addEventListener('keydown', e => {
        if (e.key === 'Escape' && el.sidebar.classList.contains('mobile-open')) {
            closeMobileSidebar();
        }
    });
}

// On a touch device the system's Back (a swipe in from the screen edge on iOS,
// the back gesture or button on Android) would leave Cozy while a panel sits
// over the chat. While any panel is up Cozy keeps one history entry standing
// for it, so Back spends that entry closing the panel instead; a drilled-down
// Settings page goes back a level at a time. The entry is dropped again when
// the last panel closes some other way, so the history stays as it was.
// Elsewhere there is no entry: the browser's Back leaves, as it always has.
//
// Whether Cozy is on such an entry is read from the entry itself, because the
// history outlives the page: a reload with a panel up, or iOS starting the
// installed app's page again, comes back on the panel's entry with no panel.
// Counted in a variable, that entry was forgotten and stayed beneath the chat,
// one more each time, and iOS spent a swipe from the left edge going Back
// through them (the same chat sliding in over itself) before a swipe could
// reach the drawer. So an entry with no panel to stand for is left at once,
// at startup and wherever Back or Forward lands on one.
const coarsePointer = window.matchMedia('(pointer: coarse)');
const onBackEntry = () => !!history.state?.cozyPanel;
let leavingBackEntry = false;   // a history.back() of Cozy's own has yet to land

const confirmOpen = () => !!document.querySelector('.confirm-overlay:not([hidden])');

function syncBackEntry() {
    if (!coarsePointer.matches || leavingBackEntry) return;
    const open = panelOpen() || confirmOpen();
    if (open && !onBackEntry()) {
        history.pushState({ cozyPanel: true }, '');
    } else if (!open && onBackEntry()) {
        leavingBackEntry = true;
        history.back();
    }
}

function goBack() {
    if (confirmOpen()) {
        document.querySelector('.confirm-overlay .confirm-cancel').click();
    } else if (closeInnerLayer()) {
        // a sub-panel or menu inside Settings went
    } else if (!el.settingsFlyout.hidden && el.settingsShell.classList.contains('in-detail')) {
        exitSettingsDetail();
    } else {
        closeMobileSidebar();
        Flyouts.closeAllExcept(null);
    }
}

function bindBackButton() {
    window.addEventListener('popstate', () => {
        if (leavingBackEntry) {
            leavingBackEntry = false;
        } else if (coarsePointer.matches && (panelOpen() || confirmOpen())) {
            goBack();
        }
        // Whatever is still open gets a fresh entry, and a leftover one
        // landed on is left in turn.
        syncBackEntry();
    });
    new MutationObserver(syncBackEntry).observe(document.body, {
        subtree: true, attributes: true, attributeFilter: ['hidden', 'class'],
    });
    syncBackEntry();
}

// The meter and the boundary separator share one full context analysis —
// template and lorebook resolution over the whole chat — per refresh. Every
// input that moves the token budget refreshes them, so the recompute is
// debounced: typing "32768" into Context tokens used to re-analyse the
// conversation five times. Persistence behind those fields was already
// debounced; this was the half that wasn't.
//
// The pair moves together so the separator never contradicts the meter's
// tooltip. Two timers because the callers differ in what they refresh: a field
// that cannot move the boundary has no business redrawing it.
const updateContextViewsSoon = debounce(updateContextViews, 150);
const updateContextMeterSoon = debounce(updateContextMeter, 150);

function bindSettingsHandlers() {
    const openSettings = async e => {
        e.stopPropagation();
        const isOpen = !el.settingsFlyout.hidden;
        Flyouts.closeAllExcept('settings');
        if (isOpen) {
            closeSettingsFlyout();
            return;
        }
        if (isMobileSettings()) {
            closeMobileSidebar({ restoreFocus: false, immediate: true });
        }
        el.settingsFlyout.hidden = false;
        settingsByKeyboard = document.activeElement?.matches(':focus-visible') ?? false;
        dismissApiNotice();
        // Nothing can chat until an endpoint is set, so that is the page to open on.
        if (!el.apiEndpoint?.value) state.settingsSection = 'api';
        // On desktop: restore the saved section. On mobile: show the list view first
        // (saved section stays "active" in the nav so reopening from the list is one tap away).
        applySettingsSection(state.settingsSection);
        exitSettingsDetail();
        focusSettingsList();
        renderThemePicker();
        const s = await loadLLMSettings();
        await loadSystemPrompts(s);
        showSettingsListValues();
    };
    el.settingsBtn?.addEventListener('click', openSettings);
    for (const id of ['sidebar-hide-btn', 'sidebar-show-btn']) {
        document.getElementById(id).addEventListener('click', toggleSidebar);
    }
    el.settingsCloseBtn?.addEventListener('click', () => {
        closeSettingsFlyout();
    });

    // Settings nav (section switcher) + mobile back button
    el.settingsNav?.addEventListener('click', e => {
        const btn = e.target.closest('.settings-nav-item');
        if (!btn) return;
        closeSettingsSubmodal(settingsSubmodal);
        applySettingsSection(btn.dataset.section, { drillIntoOnMobile: true });
    });
    // Done closes the phone's full-screen editor, which is a long text field
    // while it has focus.
    document.getElementById('settings-editor-done')?.addEventListener('click', () => {
        document.activeElement?.blur();
    });
    // Closed, it is a preview of its first lines again.
    el.settingsPane?.addEventListener('focusout', e => {
        if (isMobileSettings() && e.target.matches(FULL_SCREEN_TEXT)) e.target.scrollTop = 0;
    });
    el.settingsBackBtn?.addEventListener('click', () => {
        if (el.settingsShell.classList.contains('in-detail')) exitSettingsDetail();
        else closeSettingsFlyout();
    });

    // Safari's keyboard shrinks the visual viewport without changing 100dvh.
    // Leave pinch zoom to the browser; only follow the keyboard-sized viewport.
    // The phone's page is sized by it too, so the chat keeps its newest lines.
    // A view as tall as the screen has no keyboard, so nothing to follow: an
    // installed iPhone app woken from the lock screen can go on reporting the
    // view as scrolled down after the keyboard has gone, and the page pinned
    // there sat that far down, its foot off the screen and dead to taps. The
    // scroll back to the top undoes whatever of that the browser still holds.
    const fitSettingsViewport = () => {
        const viewport = window.visualViewport;
        const unzoomed = isMobileSettings() && viewport?.scale === 1;
        const fit = unzoomed && viewport.height < document.documentElement.clientHeight - 1;
        if (unzoomed && !fit) window.scrollTo(0, 0);
        keepChatBottom(() => {
            document.documentElement.style.setProperty('--settings-viewport-height', fit ? `${viewport.height}px` : '100dvh');
            document.documentElement.style.setProperty('--settings-viewport-top', fit ? `${viewport.offsetTop}px` : '0px');
        });
    };
    window.visualViewport?.addEventListener('resize', () => {
        fitSettingsViewport();
        const focused = document.activeElement;
        if (isMobileSettings() && window.visualViewport.scale === 1
            && el.settingsFlyout.contains(focused) && focused.matches('input, textarea')) {
            requestAnimationFrame(() => focused.scrollIntoView({ block: 'center' }));
        }
    });
    window.visualViewport?.addEventListener('scroll', fitSettingsViewport);
    // A woken phone need not say the view changed while it slept.
    document.addEventListener('visibilitychange', fitSettingsViewport);
    fitSettingsViewport();

    window.matchMedia(MOBILE_SHELL_QUERY).addEventListener('change', () => {
        exitSettingsDetail();
    });

    // Close settings on outside click (matches chat / lorebook flyout behavior).
    // Skip the toggle button (it handles open/close itself) and the
    // stacked sub-modals that float above the settings flyout.
    document.addEventListener('click', e => {
        if (el.settingsFlyout.hidden) return;
        const path = typeof e.composedPath === 'function' ? e.composedPath() : [];
        if (el.settingsFlyout.contains(e.target) || path.includes(el.settingsFlyout)) return;
        if (e.target.closest('#settings-btn')) return;
        if (e.target.closest('.settings-submodal')) return;
        closeSettingsFlyout();
    });

    el.settingsThemeSelect?.addEventListener('change', () => {
        applyTheme(el.settingsThemeSelect.value);
        savePrefs();
        flashSettingsSavedTick();
    });
    el.chatSize.addEventListener('change', () => {
        state.chatSize = el.chatSize.value;
        document.documentElement.dataset.chatSize = state.chatSize;
        savePrefs();
        flashSettingsSavedTick();
    });
    const showEnterPreference = () => {
        document.getElementById('send-enter-row').hidden = coarsePointer.matches;
    };
    showEnterPreference();
    coarsePointer.addEventListener('change', showEnterPreference);
    el.sendWithEnter.addEventListener('change', () => {
        state.sendWithEnter = el.sendWithEnter.checked;
        savePrefs();
        flashSettingsSavedTick();
    });
    el.settingsContextMeterToggle?.addEventListener('change', () => {
        setContextMeterVisible(el.settingsContextMeterToggle.checked);
    });
    // Auto Summaries config — autosave while typing, flush on blur.
    el.summaryEndpoint?.addEventListener('input', () => {
        state.summaryApiEndpoint = el.summaryEndpoint.value;
        showSummaryFallbacks();
        clearSummaryModelListCache();
        queueLLMSettingsSave({ summary_api_endpoint: el.summaryEndpoint.value });
        renderMemorySummaryCard();
    });
    el.summaryEndpoint?.addEventListener('blur', flushLLMSettingsSave);
    el.summaryKey?.addEventListener('input', () => {
        state.summaryApiKeySet = !!el.summaryKey.value;
        showSummaryFallbacks();
        clearSummaryModelListCache();
        queueLLMSettingsSave({ summary_api_key: el.summaryKey.value });
    });
    el.summaryKey?.addEventListener('blur', flushLLMSettingsSave);
    el.summaryModel?.addEventListener('input', () => {
        state.summaryApiModel = el.summaryModel.value;
        searchSummaryModelsFromInput();
        queueLLMSettingsSave({ summary_api_model: el.summaryModel.value });
        renderMemorySummaryCard();
    });
    el.summaryModel?.addEventListener('blur', flushLLMSettingsSave);
    // Browse toggles its list: a second tap closes it rather than reloading it.
    el.summaryRefreshModels?.addEventListener('click', () => {
        if (el.summaryModelPickerMenu?.hidden === false) closeSummaryModelMenu();
        else browseSummaryModels();
    });
    el.summaryModelPickerMenu?.addEventListener('click', e => {
        const btn = e.target.closest('.model-picker-item');
        if (btn) selectSummaryModelFromMenu(btn.dataset.model);
    });
    el.summaryCapInput?.addEventListener('input', () => {
        state.summaryCapPct = el.summaryCapInput.value || '10';
        queueLLMSettingsSave({ summary_cap_pct: state.summaryCapPct });
        renderMemorySummaryCard();
        updateContextMeterSoon();
    });
    el.summaryCapInput?.addEventListener('blur', flushLLMSettingsSave);

    // LLM API settings — autosave while typing, then flush on blur.
    el.apiEndpoint?.addEventListener('input', () => {
        clearModelListCache();
        queueLLMSettingsSave({ api_endpoint: el.apiEndpoint.value });
        renderMemorySummaryCard();
        showEndpointFormat();
    });
    el.apiEndpoint?.addEventListener('blur', flushLLMSettingsSave);
    el.apiKey?.addEventListener('input', () => {
        queueMainApiKeySave(el.apiKey.value);
    });
    el.apiKey?.addEventListener('blur', flushLLMSettingsSave);
    el.refreshModels?.addEventListener('click', () => {
        if (el.modelPickerMenu?.hidden === false) closeModelMenu();
        else browseModels();
    });
    el.modelPickerMenu?.addEventListener('click', e => {
        const btn = e.target.closest('.model-picker-item');
        if (btn) selectModelFromMenu(btn.dataset.model);
    });
    document.addEventListener('click', e => {
        if (el.modelPickerMenu && !el.modelPickerMenu.hidden
            && !el.modelPickerMenu.contains(e.target)
            && !el.refreshModels?.contains(e.target)
            && !el.apiModel?.contains(e.target)) {
            closeModelMenu();
        }
        if (el.summaryModelPickerMenu && !el.summaryModelPickerMenu.hidden
            && !el.summaryModelPickerMenu.contains(e.target)
            && !el.summaryRefreshModels?.contains(e.target)
            && !el.summaryModel?.contains(e.target)) {
            closeSummaryModelMenu();
        }
    });
    el.testApi?.addEventListener('click', testLLMConnection);

    // API presets
    el.apiPreset?.addEventListener('change', () => {
        activatePreset(el.apiPreset.value).then(() => {
            updateContextViews();
        });
    });
    el.presetNew?.addEventListener('click', createNewPreset);
    el.presetRename?.addEventListener('click', renamePreset);
    el.presetDelete?.addEventListener('click', deletePreset);

    // System prompt settings
    el.promptBuilderTabs?.addEventListener('click', e => {
        const btn = e.target.closest('[data-prompt-builder-tab]');
        if (btn) switchPromptBuilderMode(btn.dataset.promptBuilderTab);
    });
    el.useCharacterPrompts?.addEventListener('change', () => {
        state.useCharacterPrompts = el.useCharacterPrompts.checked;
        saveLLMSettings({ use_character_prompts: state.useCharacterPrompts ? '1' : '0' });
        showPromptBoxes();
        updateContextViews();
    });
    el.syspromptSelect?.addEventListener('change', () => {
        selectSystemPrompt(el.syspromptSelect.value);
        updateContextViews();
    });
    // Prompt editors — debounced autosave while typing, flush on blur.
    const saveSystemPromptDebounced = debounce(savePromptFields, 500);
    const handleSystemPromptInput = () => {
        // Context analysis reads the active prompt from state. Keep that draft
        // in sync immediately; persistence can remain debounced.
        syncActivePromptFromEditors();
        updateContextViewsSoon();
        saveSystemPromptDebounced();
    };
    el.syspromptContent?.addEventListener('input', handleSystemPromptInput);
    el.syspromptContent?.addEventListener('blur', savePromptFields);
    el.postHistoryContent?.addEventListener('input', handleSystemPromptInput);
    el.postHistoryContent?.addEventListener('blur', savePromptFields);
    el.syspromptNew?.addEventListener('click', createSystemPrompt);
    el.syspromptRename?.addEventListener('click', renameSystemPrompt);
    el.syspromptDelete?.addEventListener('click', deleteSystemPrompt);
    el.syspromptPreview?.addEventListener('click', () => {
        previewSystemPrompt();
        openSettingsSubmodal(el.promptPreviewModal);
    });
    el.promptRenderedBtn?.addEventListener('click', () => {
        previewFilledPrompt();
        openSettingsSubmodal(el.promptRenderedModal);
    });
    // Import / export dropdown
    const closeSyspromptIoMenu = bindExportMenu(el.syspromptIoBtn, el.syspromptIoMenu);
    el.syspromptImport?.addEventListener('click', () => { closeSyspromptIoMenu(); importSystemPrompt(); });
    el.syspromptImportFile?.addEventListener('change', handleSystemPromptImportFile);
    el.syspromptExport?.addEventListener('click', () => { closeSyspromptIoMenu(); exportSystemPrompt(); });
    el.promptPreviewExport?.addEventListener('click', exportPreviewPayload);
    el.promptRenderedExport?.addEventListener('click', exportFilledPrompt);
    // Every help panel opens and closes the same way, so the markup carries the
    // wiring: data-help names the panel to open, data-submodal-close is the
    // header X. The request preview shares the close half.
    document.addEventListener('click', e => {
        const opener = e.target.closest('[data-help]');
        if (opener) {
            openSettingsSubmodal(document.getElementById(opener.dataset.help));
            return;
        }
        if (e.target.closest('[data-submodal-close]')) {
            closeSettingsSubmodal(e.target.closest('.settings-submodal'));
        }
    });

    // Sampler configure popover
    el.samplerConfigureBtn?.addEventListener('click', (e) => {
        e.stopPropagation();
        setSamplerPopoverOpen(el.samplerPopover.hidden);
    });
    // On a phone the menu is a sheet of switches, so it has a Done button
    // there (style.css hides it elsewhere).
    el.samplerPopover?.addEventListener('click', e => {
        if (!e.target.closest('.sampler-done-btn')) return;
        setSamplerPopoverOpen(false);
        el.samplerConfigureBtn.focus();
    });
    document.addEventListener('click', (e) => {
        // On the phone the menu is a sheet whose own box is the dimmed page.
        if (el.samplerPopover && !el.samplerPopover.hidden
            && (!el.samplerPopover.contains(e.target) || e.target === el.samplerPopover)
            && !el.samplerConfigureBtn.contains(e.target)) {
            setSamplerPopoverOpen(false);
        }
    });

    // Put the samplers back as a fresh install has them: the default ones
    // shown, and every value at its default, written through the same input
    // events typing sends, so sliders follow and the preset saves with them.
    // Max response tokens lives in Context & generation, so it stays.
    el.samplerDefaultsBtn?.addEventListener('click', async () => {
        const ok = await confirmDialog({
            title: 'Reset samplers to defaults?',
            message: 'Only Temperature and Min-P stay on, and every sampler goes back to its default value.',
            confirmLabel: 'Reset',
            danger: false,
        });
        if (!ok) return;
        resetActiveSamplers();
        for (const [key, elName] of Object.entries(SAMPLER_FIELDS)) {
            if (key === 'sampler_max_tokens' || !el[elName]) continue;
            el[elName].value = SAMPLER_DEFAULTS[key];
            el[elName].dispatchEvent(new Event('input'));
        }
        flushLLMSettingsSave();
    });

    // Sampler settings — autosave while editing, then flush on blur.
    for (const [key, elName] of Object.entries(SAMPLER_FIELDS)) {
        el[elName]?.addEventListener('input', () => {
            queueLLMSettingsSave({ [key]: el[elName].value });
            if (key === 'sampler_max_tokens') {
                updateContextViewsSoon();
            }
        });
        el[elName]?.addEventListener('blur', flushLLMSettingsSave);
    }

    // Extra request params — autosave while typing. A max_tokens here overrides
    // the sampler field, so the reserved-response slice has to follow it.
    el.extraParams?.addEventListener('input', () => {
        state.extraRequestParams = el.extraParams.value;
        markExtraParams();
        queueLLMSettingsSave({ extra_request_params: el.extraParams.value });
        updateContextViewsSoon();
    });
    el.extraParams?.addEventListener('blur', flushLLMSettingsSave);

    // Context budget — autosave while editing and update warning + meter.
    const handleContextTokenInput = () => {
        state.contextMaxTokens = el.settingsContextTokens.value || '0';
        queueLLMSettingsSave({ context_max_tokens: state.contextMaxTokens });
        updateContextSizeWarning();
        updateContextViewsSoon();
    };
    el.settingsContextTokens?.addEventListener('input', handleContextTokenInput);
    // Some embedded/mobile number controls only dispatch change on commit.
    el.settingsContextTokens?.addEventListener('change', handleContextTokenInput);
    el.settingsContextTokens?.addEventListener('blur', flushLLMSettingsSave);

    // Model input — search suggestions and autosave while typing.
    el.apiModel?.addEventListener('input', () => {
        state.apiModel = el.apiModel.value;
        state.modelContextLength = state.modelDetails[el.apiModel.value] ?? null;
        updateContextSizeWarning();
        updateContextMeterSoon();
        searchModelsFromInput();
        queueLLMSettingsSave({ api_model: el.apiModel.value });
        renderMemorySummaryCard();
    });
    el.apiModel?.addEventListener('blur', flushLLMSettingsSave);
}

function bindCharacterHandlers() {
    const openCharacterModal = char => {
        closeMobileSidebar({ restoreFocus: false, immediate: true });
        Modal.open(char);
    };

    // New character — the sidebar's "New character" row and the empty-state CTA
    el.newCharBtn?.addEventListener('click', () => openCharacterModal());
    el.emptyNewCharBtn?.addEventListener('click', () => openCharacterModal());

    // Recent, above the list, and the character list — select / row menu /
    // Archived section
    for (const part of [el.recentBtn.parentElement, el.charList.parentElement]) part.addEventListener('click', e => {
        if (e.target.closest('#recent-btn')) {
            toggleRecentMenu(undefined, e.detail === 0);
            return;
        }
        if (e.target.closest('.char-archived-btn')) {
            toggleArchivedSection();
            return;
        }
        const menuBtn   = e.target.closest('.char-menu-btn');
        const selectBtn = e.target.closest('.char-select-btn');
        const item      = e.target.closest('.char-item');
        if (!item) return;
        const id   = parseInt(item.dataset.charId, 10);
        const char = state.characters.find(c => c.id === id);
        if (menuBtn) {
            e.stopPropagation();
            // A click with no detail came from Enter or Space, not a pointer.
            if (char) toggleCharMenu(menuBtn, char, e.detail === 0);
        } else if (selectBtn) {
            const fromRecent = el.recentList.contains(item);
            toggleRecentMenu(false);
            selectCharacter(id);
            // Picked from Recent: bring that character's row in the list into
            // view, drawn by now since selectCharacter() redraws before it waits.
            if (fromRecent) el.charList.querySelector(`[data-char-id="${id}"]`)?.scrollIntoView({ block: 'center' });
        }
    });

    // Recent's times are relative, so they move on while the page sits open.
    setInterval(refreshRecentTimes, 60_000);

    // Row menu — acts on the row it was opened from
    el.charRowMenu.addEventListener('click', e => {
        const action = e.target.closest('[data-action]')?.dataset.action;
        if (!action) return;
        e.stopPropagation();
        const id   = parseInt(el.charRowMenu.dataset.charId, 10);
        const char = state.characters.find(c => c.id === id);
        closeCharMenu();
        if (action === 'edit') {
            if (char) openCharacterModal(char);
        } else if (action === 'pin') {
            API.pinCharacter(id, !char?.pinned)
                .then(updated => {
                    // Replace the character in state and re-render so order updates
                    const idx = state.characters.findIndex(c => c.id === id);
                    if (idx !== -1) state.characters[idx] = updated;
                    renderCharList();
                })
                .catch(err => showToast('Could not pin character: ' + err.message, 'error'));
        } else if (action === 'archive') {
            setArchived(id, !char?.archived);
        } else {
            deleteCharacter(id, char?.name);
        }
    });
    // Any click outside the menu and the ⋯ buttons closes it. Capture phase,
    // because the ⋯ stops its clicks from bubbling.
    document.addEventListener('click', e => {
        if (!e.target.closest('#char-row-menu, .char-menu-btn')) closeCharMenu();
        if (!e.target.closest('#recent-chars, #recent-btn')) toggleRecentMenu(false);
    }, true);
    // The menu is placed once, so it can't follow the rows as the list scrolls.
    el.charList.parentElement.addEventListener('scroll', closeCharMenu, { passive: true });
    bindRowMenuKeys(el.sidebar, el.charRowMenu, '.char-menu-btn', closeCharMenu);
    // The same keys while Recent is open, walking its characters and
    // returning to the clock.
    el.sidebar.addEventListener('keydown', e => {
        if (el.recentChars.hidden) return;
        const rows = [...el.recentList.querySelectorAll('.char-select-btn')];
        const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
        if (e.key === 'Escape') {
            e.preventDefault();
            e.stopPropagation();
            el.recentBtn.focus();
            toggleRecentMenu(false);
        } else if (step) {
            e.preventDefault();
            const at = rows.indexOf(document.activeElement);
            rows[at === -1 ? (step > 0 ? 0 : rows.length - 1) : (at + step + rows.length) % rows.length].focus();
        } else if (e.key === 'Tab' && el.recentChars.contains(document.activeElement)) {
            el.recentBtn.focus();
            toggleRecentMenu(false);
        }
    });
}

// Keys while a row's ⋯ menu is open. Escape closes it and stops there, instead
// of reaching the document handlers that close the mobile sidebar and every
// open flyout. The arrows walk the items, from the ⋯ as well, wrapping at
// either end. Tab leaves for wherever it would have gone from the ⋯.
// Focus goes back to the ⋯ before the menu closes: an unhovered row shows
// its ⋯ only while the menu is open or focus is in the row, and focusing
// a hidden button quietly drops focus out of the list.
function bindRowMenuKeys(container, menu, triggerSelector, closeMenu) {
    container.addEventListener('keydown', e => {
        if (menu.hidden) return;
        const trigger = container.querySelector(`${triggerSelector}[aria-expanded="true"]`);
        const items = [...menu.querySelectorAll('li:not([hidden]) > button')];
        const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
        if (e.key === 'Escape') {
            e.preventDefault();
            e.stopPropagation();
            trigger?.focus();
            closeMenu();
        } else if (step) {
            e.preventDefault();
            menu.dataset.keyboard = '1';
            const at = items.indexOf(document.activeElement);
            const next = at === -1 ? (step > 0 ? 0 : items.length - 1) : (at + step + items.length) % items.length;
            items[next].focus();
        } else if (e.key === 'Tab' && menu.contains(document.activeElement)) {
            trigger?.focus();
            closeMenu();
        }
    });
}

// The model, the prompt and the samplers are read at startup and sent from
// this page's copy from then on, as is the rest of what a message is built
// from, below. An installed app stays open for days, so one
// changed on another device went on being sent as it was. Read again on every
// return, unless Settings or the first-run setup is open here, where they are
// being typed.
async function refreshSettings() {
    if (!el.settingsFlyout.hidden || setupOpen()) return;
    await flushLLMSettingsSave();
    await loadSystemPrompts(await loadLLMSettings());
    updateContextViews();
}

// The same for the characters, the personas, the lorebooks, and the open
// chat's Author's Note and choice of lorebook.
async function refreshLibrary() {
    if (setupOpen()) return;
    try {
        await Promise.all([refreshCharacters(), refreshPersonas(), refreshLorebooks(), refreshChats()]);
    } catch (err) {
        console.error('Could not refresh what another device changed:', err);
    }
    renderLorebookList();
    renderLorebookFlyout();
    updateComposerState();
    updateContextViews();
}

// An update restarts the server under a page that stays open, and the old page
// goes on sending what the new server may no longer take. So a page that comes
// back to the front on another build loads itself again: with nothing open or
// under way, so nothing is lost, and once for a build, so that a page that
// can't get the new one doesn't reload for ever.
function reloadAfterUpdate() {
    if (!serverBuild || serverBuild === document.documentElement.dataset.build
        || sessionStorage.getItem('cozy/reloaded-for') === serverBuild
        || panelOpen() || setupOpen() || confirmOpen() || state.currentEdit || llm.generationActive) return;
    sessionStorage.setItem('cozy/reloaded-for', serverBuild);
    saveDraft();
    location.reload();
}

function bindChatHandlers() {
    // A queued byte tells us nothing about the connection after a lock.
    // Coalesce simultaneous return signals and replace only the listener.
    let wake;
    const resume = () => {
        if (document.hidden) return;
        clearTimeout(wake);
        wake = setTimeout(async () => {
            if (document.hidden) return;
            updateTabTitle();
            if (llm.reconnect) llm.reconnect();
            else refreshOpenChat();
            await Promise.all([refreshSettings(), refreshLibrary()]);
            reloadAfterUpdate();
        }, 0);
    };
    document.addEventListener('visibilitychange', resume);
    window.addEventListener('pageshow', e => { if (e.persisted) resume(); });
    window.addEventListener('online', resume);

    // Chat flyout — toggle open/close
    el.chatFlyoutBtn.addEventListener('click', e => {
        e.stopPropagation();
        closeSlashCommands();
        const isOpen = !el.chatFlyout.hidden;
        Flyouts.closeAllExcept('chat');
        // Drawn again so each row's "2 hours ago" is as of now, then once more
        // if the server's list has moved on from this page's.
        if (!isOpen) {
            renderChats();
            refreshChats().catch(err => console.error('Could not refresh the chats:', err));
        }
        el.chatFlyout.hidden = isOpen;
        el.chatFlyoutBtn.setAttribute('aria-expanded', String(!isOpen));
        // The open chat is the one last opened, which needn't be the top row.
        el.flyoutChatList.querySelector('.chat-item.active')?.scrollIntoView({ block: 'nearest' });
    });

    // Close flyout on outside click
    document.addEventListener('click', e => {
        if (!el.chatFlyout.hidden &&
            !el.chatFlyout.contains(e.target) &&
            e.target !== el.chatFlyoutBtn) {
            el.chatFlyout.hidden = true;
            el.chatFlyoutBtn.setAttribute('aria-expanded', 'false');
        }
    });
    document.addEventListener('keydown', e => {
        // An edit or a rename that took Esc for itself has had it.
        if (e.key !== 'Escape' || e.defaultPrevented) return;
        if (closeInnerLayer()) {
            e.preventDefault();
            return;
        }
        // A panel over the chat goes before a running reply does: pressed to
        // close Settings, Esc used to cut the reply short and leave it open.
        if (llm.abortController && !panelOpen()) {
            e.preventDefault();
            e.stopPropagation();
            stopGeneration();
            return;
        }
        Flyouts.closeAllExcept(null);
    });
    // A panel that calls itself modal keeps Tab to itself, as the confirm
    // dialog does: from its last control, Tab went on into the page behind
    // it. Each press is taken rather than only the ones at the two ends,
    // because Safari skips buttons unless told otherwise, so where its own
    // Tab would leave the panel can't be known from here.
    document.addEventListener('keydown', e => {
        if (e.key !== 'Tab' || e.defaultPrevented) return;
        const modal = document.querySelector('.modal-overlay[aria-modal="true"]:not([hidden])');
        if (!modal) return;
        e.preventDefault();
        const stops = [...modal.querySelectorAll('a[href], button, input, select, textarea, [tabindex]')]
            .filter(stop => stop.tabIndex >= 0 && !stop.disabled && stop.checkVisibility());
        const at = stops.indexOf(document.activeElement);
        const next = at < 0 ? (e.shiftKey ? -1 : 0) : (at + (e.shiftKey ? -1 : 1)) % stops.length;
        stops.at(next)?.focus();
    });

    // Chat list — select, or open a row's ⋯ menu (in flyout)
    el.flyoutChatList.addEventListener('click', e => {
        // Ignore clicks inside an active rename input
        if (e.target.classList.contains('chat-rename-input')) return;

        const menuBtn   = e.target.closest('.chat-menu-btn');
        const selectBtn = e.target.closest('.chat-select-btn');
        const item      = e.target.closest('.chat-item');
        if (!item) return;
        const chatId = parseInt(item.dataset.chatId, 10);
        const chat   = state.chats.find(c => c.id === chatId);

        if (menuBtn) {
            e.stopPropagation();
            // A click with no detail came from Enter or Space, not a pointer.
            toggleChatMenu(menuBtn, chatId, e.detail === 0);
        } else if (selectBtn && chat) {
            selectChat(chat);
            el.chatFlyout.hidden = true;
            el.chatFlyoutBtn.setAttribute('aria-expanded', 'false');
        }
    });

    // Row menu — acts on the chat it was opened from
    el.chatRowMenu.addEventListener('click', e => {
        const action = e.target.closest('[data-action]')?.dataset.action;
        if (!action) return;
        const chatId = parseInt(el.chatRowMenu.dataset.chatId, 10);
        const chat   = state.chats.find(c => c.id === chatId);
        const item   = el.flyoutChatList.querySelector(`[data-chat-id="${chatId}"]`);
        closeChatMenu();
        if (action === 'export') exportChat(chatId);
        else if (action === 'rename') { if (chat && item) startChatRename(item, chat); }
        else deleteChat(chatId);
    });
    // As the character menu: a click anywhere else closes it (capture phase,
    // since the ⋯ stops its clicks), and so does scrolling the rows it sits by.
    document.addEventListener('click', e => {
        if (!e.target.closest('#chat-row-menu, .chat-menu-btn')) closeChatMenu();
    }, true);
    el.flyoutChatList.addEventListener('scroll', closeChatMenu, { passive: true });
    bindRowMenuKeys(el.chatFlyout, el.chatRowMenu, '.chat-menu-btn', closeChatMenu);

    // New chat button (in flyout)
    el.flyoutNewChatBtn.addEventListener('click', () => createNewChat(true, false));
    el.flyoutImportChatBtn?.addEventListener('click', importChat);
    el.flyoutImportChatFile?.addEventListener('change', handleChatImportFile);
}

function bindMemoryHandlers() {
    // Memory flyout — Author's Note + active lorebook. Toggle, render fresh on
    // each open, close on outside click.
    el.memoryFlyoutBtn?.addEventListener('click', e => {
        e.stopPropagation();
        closeSlashCommands();
        const isOpen = !el.memoryFlyout.hidden;
        Flyouts.closeAllExcept('memory');
        if (!isOpen) {
            renderLorebookFlyout();
            loadAuthorNote();
            renderMemorySummaryCard();
        } else {
            flushAuthorNote();
        }
        el.memoryFlyout.hidden = isOpen;
        el.memoryFlyoutBtn.setAttribute('aria-expanded', String(!isOpen));
    });
    document.addEventListener('click', e => {
        if (el.memoryFlyout && !el.memoryFlyout.hidden
            && !el.memoryFlyout.contains(e.target)
            && e.target !== el.memoryFlyoutBtn
            && !el.memoryFlyoutBtn?.contains(e.target)) {
            el.memoryFlyout.hidden = true;
            el.memoryFlyoutBtn.setAttribute('aria-expanded', 'false');
            flushAuthorNote();
        }
    });
    // Author's Note — debounced autosave while typing, flush on blur.
    el.authorNoteInput?.addEventListener('input', () => {
        scheduleAuthorNoteSave();
        updateAuthorNoteCounter();
    });
    el.authorNoteInput?.addEventListener('blur', flushAuthorNote);
    el.lorebookFlyoutSelect?.addEventListener('change', onLorebookSelectChange);
    el.lorebookManageBtn?.addEventListener('click', e => {
        e.stopPropagation();
        openSettingsSection('lorebooks');
    });
    // Summary config hint — deep-link to the Summaries settings page
    el.summaryConfigHint?.querySelector('#summary-open-settings')?.addEventListener('click', e => {
        e.stopPropagation();
        openSettingsSection('summaries');
    });

    // The picker shares the preset dropdown's keyboard and touch behavior.
    el.lorebookList?.addEventListener('change', async () => {
        const [kind, id] = el.lorebookList.value.split(':');
        if (!kind || !id) return;
        // Ask only once the picker has finished moving focus, or the dialog
        // opens with focus behind it (or, after a Tab, on Discard).
        await new Promise(resolve => setTimeout(resolve));
        if (await canLeaveLorebook()) selectLorebook(kind, Number(id));
        else renderLorebookList();  // puts the picker back on the open book
    });
    document.getElementById('settings-lorebook-export').addEventListener('click', () => exportLorebook());
    document.getElementById('settings-lorebook-delete').addEventListener('click', () => deleteLorebook());
    el.lorebookNew?.addEventListener('click', newLorebook);
    // saveLorebook handles its own errors, so withBusy's restore always runs.
    el.lorebookSave?.addEventListener('click',
        () => withBusy(el.lorebookSave, 'Saving\u2026', saveLorebook));
    el.lorebookAddEntry?.addEventListener('click', addEntry);
    el.lorebookImport?.addEventListener('click', importLorebook);
    el.lorebookImportFile?.addEventListener('change', handleImportFile);
    el.lorebookEntries?.addEventListener('click', handleEntriesClick);
    el.lorebookEntrySearch?.addEventListener('input', filterEntries);
}

/**
 * Confirm a copy on the button itself. A toast in the far corner pulls the eye
 * away from where the click happened, for something the user already expected
 * to work — the tick answers in place, and only a failure is worth a toast.
 */
function flashCopied(btn) {
    clearTimeout(btn._copiedTimer);
    btn.innerHTML = icons.SAVE;
    btn.classList.add('copied');
    btn._copiedTimer = setTimeout(() => {
        btn.innerHTML = icons.COPY;
        btn.classList.remove('copied');
    }, 1600);
}

function bindMessageHandlers() {
    bindHeldActions();
    // A button in the chat, the jump to the bottom among them, leaves focus
    // where it is, as a toast does: taking it from the composer dropped a
    // phone's keyboard mid-message. Edit moves focus to its own field itself.
    el.chatHistory.parentElement.addEventListener('mousedown', e => {
        if (e.target.closest('button')) e.preventDefault();
    });
    el.chatHistory.addEventListener('click', async e => {
        // A reply's markup keeps its class names, so a card could dress a word
        // as any button below, and a click on it forked or deleted. Cozy's own
        // buttons all sit outside the rendered text.
        if (e.target.closest('.message-content, .thinking-content')) return;
        // A held bar's buttons put it away, bar the swipe arrows and Copy, whose
        // tick shows on the bar; Edit's own Save and Cancel then show in the
        // message's row (see bindHeldActions).
        if (e.target.closest('.msg-actions button:not(.swipe-btn, .copy-msg-btn)')) closeHeldActions();
        const avatar = e.target.closest('.message-container .avatar[data-has-image="true"]');
        if (avatar) {
            if (avatar.classList.contains('avatar-expanded')) {
                avatar.classList.remove('avatar-expanded');
                avatar.style.width = '';
                avatar.style.height = '';
                if (avatar.dataset.thumbSrc) {
                    avatar.style.backgroundImage = `url('${avatar.dataset.thumbSrc}')`;
                }
            } else {
                // The displayed image is a small square thumbnail, so expand
                // against the large one — it carries the card's real aspect
                // ratio and enough detail for a 300px box.
                const large = avatar.dataset.largeSrc;
                if (!large) return;
                const img = new Image();
                img.onload = () => {
                    const maxDim = 300;
                    let w = img.naturalWidth, h = img.naturalHeight;
                    if (w >= h) { h = Math.round(maxDim * (h / w)); w = maxDim; }
                    else        { w = Math.round(maxDim * (w / h)); h = maxDim; }
                    avatar.style.width = w + 'px';
                    avatar.style.height = h + 'px';
                    avatar.style.backgroundImage = `url('${large}')`;
                    avatar.classList.add('avatar-expanded');
                };
                img.src = large;
            }
            return;
        }

        let msgEl = e.target.closest('.message');
        if (!msgEl) {
            const wrapper = e.target.closest('.message-wrapper');
            if (wrapper) msgEl = wrapper.querySelector('.message');
        }
        if (!msgEl) return;
        const isEditing = msgEl.classList.contains('editing');

        if (e.target.closest('.edit-msg-btn')) {
            startEditing(msgEl);
        } else if (e.target.closest('.save-msg-btn')) {
            finishEditing(true);
        } else if (e.target.closest('.cancel-msg-btn')) {
            finishEditing(false);
        } else if (e.target.closest('.delete-msg-btn')) {
            if (!isEditing) {
                const msg = drawnMessages.get(msgEl);
                // The trash icon sits in the hover bar next to swipe/edit, so a
                // stray tap used to nuke a message outright. It asks first,
                // unless Shift is held: Discord's way to clear several in a row.
                const ok = e.shiftKey || await confirmDialog({
                    title: 'Delete this message?',
                    message: msg.swipes.length > 1
                        ? `All ${msg.swipes.length} swipes of it will be deleted. This cannot be undone.`
                        : 'This cannot be undone.',
                });
                // A re-render (chat switch, reload) during the dialog would
                // leave msgEl orphaned and state.messages pointing elsewhere.
                if (!ok || !document.contains(msgEl)) return;
                // Gone from the screen once it is gone from the server. Taken
                // off first, a delete that failed came back on the next
                // catch-up. The bin is busy meanwhile, against a second click.
                if (msg.id) {
                    try {
                        await withBusy(e.target.closest('.delete-msg-btn'), null,
                            () => trackHistorySave(API.deleteMessage(msg.id)));
                    } catch (err) {
                        console.error('Message delete failed:', err);
                        showToast('Could not delete message: ' + err.message);
                        return;
                    }
                    if (!document.contains(msgEl)) return;
                }
                const at = state.messages.indexOf(msg);
                if (at !== -1) state.messages.splice(at, 1);
                msgEl.closest('.message-container').remove();
                // The message has left the context too, which the meter and
                // the separator otherwise show only at the next keystroke.
                updateContextViews();
            }
        } else if (e.target.closest('.copy-msg-btn')) {
            const copyBtn = e.target.closest('.copy-msg-btn');
            // What the bubble says, not what is stored: the stored text carries
            // the model's reasoning and {{char}} as written.
            copyText(shownText(drawnMessages.get(msgEl).text))
                .then(ok => ok
                    ? flashCopied(copyBtn)
                    : showToast('Could not copy message'));
        } else if (e.target.closest('.fork-msg-btn')) {
            if (!state.activeChat || !msgEl.dataset.msgId) return;
            // Disabled for the duration: two fast clicks used to fork twice.
            await withBusy(e.target.closest('.fork-msg-btn'), null, async () => {
                try {
                    const newChat = await API.forkChat(state.activeChat.id, parseInt(msgEl.dataset.msgId));
                    state.chats.push(newChat);
                    renderChats();
                    await selectChat(newChat);
                    showToast('Chat forked', 'success', 2000);
                } catch (err) {
                    showToast('Could not fork chat: ' + err.message, 'error');
                }
            });
        } else if (e.target.closest('.swipe-prev') || e.target.closest('.swipe-next')) {
            const isPrev = !!e.target.closest('.swipe-prev');
            await handleSwipeAction(msgEl, isPrev);
        } else if (e.target.closest('.branch-pill')) {
            await withBusy(e.target.closest('.branch-pill'), null, () => switchBranch(msgEl));
        } else if (e.target.closest('.top-msg-btn')) {
            // Instant, as the other jumps are, to the message's top clear of
            // the chat's fade; a reply streaming below no longer pulls it down.
            const chat = el.chatHistory;
            chat.scrollTop += msgEl.getBoundingClientRect().top - chat.getBoundingClientRect().top
                - parseFloat(getComputedStyle(chat).scrollPaddingTop);
            state.autoScroll = false;
        }
    });
}

// On a touch phone a message's buttons stay hidden until it is pressed and
// held (mobile.css decides which rows hide). The bar
// opens just above the finger, or below it when the finger is too near the top
// of the transcript for the bar to fit above.
const HOLD_MS = 450;
const heldQuery = window.matchMedia('(max-width: 768px) and (hover: none), (max-height: 500px) and (hover: none)');
let heldContainer = null;

function closeHeldActions() {
    heldContainer?.classList.remove('actions-open');
    heldContainer = null;
}

function bindHeldActions() {
    let timer = 0;
    let start = null;
    document.addEventListener('touchstart', e => {
        clearTimeout(timer);
        if (heldContainer && !heldContainer.querySelector('.msg-actions').contains(e.target)) closeHeldActions();
        const container = e.target.closest('#chat-scroll .message-container');
        const bar = container?.querySelector('.msg-actions');
        if (!heldQuery.matches || !bar || getComputedStyle(bar).display !== 'none'
            || e.target.closest('button, a, .avatar, [contenteditable="true"], [contenteditable="plaintext-only"]')) return;
        const { clientX, clientY } = e.touches[0];
        start = { clientX, clientY };
        timer = setTimeout(() => {
            container.classList.add('actions-open');
            heldContainer = container;
            const message = container.querySelector('.message');
            const fingerY = start.clientY - message.getBoundingClientRect().top;
            const room = start.clientY - el.chatHistory.getBoundingClientRect().top;
            const above = room > bar.offsetHeight + 24;
            bar.style.top = `${above ? fingerY - bar.offsetHeight - 16 : fingerY + 24}px`;
        }, HOLD_MS);
    }, { passive: true });
    document.addEventListener('touchmove', e => {
        const t = e.touches[0];
        if (start && Math.hypot(t.clientX - start.clientX, t.clientY - start.clientY) > 10) clearTimeout(timer);
    }, { passive: true });
    document.addEventListener('touchend', () => clearTimeout(timer), { passive: true });
    document.addEventListener('touchcancel', () => clearTimeout(timer), { passive: true });
    el.chatHistory.addEventListener('scroll', closeHeldActions, { passive: true });
}

function bindComposerHandlers() {
    const saveDraftDebounced = debounce(saveDraft, 250);
    initSlashCommands();

    // Send / Stop
    el.sendBtn.addEventListener('click', () => {
        if (llm.abortController) stopGeneration();
        else handleSend();
    });
    el.userInput.addEventListener('keydown', e => {
        if (handleSlashKeydown(e)) return;
        // Discord's and SillyTavern's keys for an empty box: Up edits your last
        // message, Down the last reply, Left and Right swipe the latest reply.
        // Each clicks the message's own button, so its guards and states still
        // apply.
        const button = { ArrowUp: '.edit-msg-btn', ArrowDown: '.edit-msg-btn',
            ArrowLeft: '.swipe-prev', ArrowRight: '.swipe-next' }[e.key];
        if (button && !el.userInput.value && !llm.generationActive
            && !(e.shiftKey || e.altKey || e.ctrlKey || e.metaKey)) {
            const rows = el.chatHistory.querySelectorAll({ ArrowUp: '.message-container.user',
                ArrowDown: '.message-container.character' }[e.key] ?? '.message-container');
            const row = rows[rows.length - 1];
            const target = row?.querySelector(button);
            if (target && !target.disabled) {
                e.preventDefault();
                target.click();
                // A long reply can push the message Up or Down opens out of
                // sight. One already in full view stays put; one cut off by
                // either fade lands with its top just under the top fade. Left
                // and Right change the newest reply, so they show the bottom.
                if (target.matches('.edit-msg-btn')) {
                    const scroller = el.chatHistory;
                    const { paddingTop, paddingBottom } = getComputedStyle(scroller);
                    const band = scroller.clientHeight - parseFloat(paddingTop) - parseFloat(paddingBottom);
                    const rect = row.getBoundingClientRect();
                    const top = rect.top - scroller.getBoundingClientRect().top - parseFloat(paddingTop);
                    if (top < 0 || top + Math.min(rect.height, band) > band) scroller.scrollTop += top;
                } else {
                    scrollToBottom();
                }
                return;
            }
            // With your own message last, or nothing at all, there is no reply
            // to swipe, so Right asks for one, as Send does with nothing typed.
            if (e.key === 'ArrowRight' && !row?.classList.contains('character')) {
                e.preventDefault();
                handleSend('');
                return;
            }
        }
        // The on-screen keyboard always keeps Enter for line breaks.
        if (e.key === 'Enter' && !e.shiftKey && !e.isComposing
            && (state.sendWithEnter || e.metaKey || e.ctrlKey)
            && !coarsePointer.matches) {
            e.preventDefault();
            handleSend();
        }
    });
    // `/` from anywhere outside a text box goes to the chat box, without
    // typing the slash itself.
    document.addEventListener('keydown', e => {
        if (e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented
            || e.target.closest('input, textarea, select, [contenteditable]')
            || el.userInput.disabled || panelOpen() || setupOpen() || confirmOpen()) return;
        e.preventDefault();
        el.userInput.focus();
    });
    // The draft counts toward the window while the meter shows, so typing moves
    // both views. It does not need letter-level latency, hence the shared
    // debounce. Hidden, the meter leaves the draft out of both, and typing
    // skips an analysis that grows with the length of the chat.
    el.userInput.addEventListener('input', () => {
        autoResize(el.userInput);
        saveDraftDebounced();
        updateSlashCommands();
        if (state.showContextTokenMeter) updateContextViewsSoon();
    });
    autoResize(el.userInput);
}

function bindPersonaHandlers() {
    // Persona dropup
    el.userProfile.addEventListener('click', e => {
        e.stopPropagation();
        const isOpen = el.personaDropup.classList.contains('show');
        Flyouts.closeAllExcept('persona');
        if (isOpen) closePersonaDropup();
        else {
            el.personaDropup.classList.add('show');
            el.personaDropup.setAttribute('aria-hidden', 'false');
        }
    });
    document.addEventListener('click', e => {
        // Selecting a speaker replaces the clicked row before the click
        // reaches document. Its original path still goes through the picker.
        const path = e.composedPath();
        if (!path.includes(el.personaDropup) && !path.includes(el.personaRowMenu)) closePersonaDropup();
    });

    // Row menu — acts on the persona it was opened from. As the chat rows':
    // a click anywhere else closes it (capture phase, since the ⋯ stops its
    // clicks), and so does scrolling the rows it sits by.
    el.personaRowMenu.addEventListener('click', e => {
        const action = e.target.closest('[data-action]')?.dataset.action;
        if (!action) return;
        // "v" and an id is the row of one version, an id alone the persona's own.
        const key = el.personaRowMenu.dataset.personaId;
        const persona = state.personas.find(p => p.id === Number(key.replace('v', '')));
        closePersonaMenu();
        if (!persona) return;
        if (action === 'edit') showPersonaForm(persona, { editVersion: key.startsWith('v') });
        else if (action === 'version') showPersonaForm(null, { versionOf: persona });
        else if (action === 'copy') showPersonaForm(null, { copyOf: persona });
        else deletePersona(persona, key.startsWith('v'));
    });
    document.addEventListener('click', e => {
        if (!e.target.closest('#persona-row-menu, .persona-menu-btn')) closePersonaMenu();
    }, true);
    el.personaList.addEventListener('scroll', closePersonaMenu, { passive: true });
    bindRowMenuKeys(el.sidebar, el.personaRowMenu, '.persona-menu-btn', closePersonaMenu);

    el.personaCreateBtn?.addEventListener('click', e => {
        e.stopPropagation();
        showPersonaForm();
    });
}

// Older pages wait for the scrolling to pause. Drawing one has to move
// scrollTop to hold the view still, and on iOS a scrollTop write mid-fling
// stops the momentum dead.
const drawOlderSoon = debounce(drawOlderNearTop, 100);

function bindScrollHandlers() {
    // Scroll-to-bottom button
    el.scrollToBottomBtn?.addEventListener('click', () => {
        scrollToBottom();
    });

    // A streaming reply calls maybeScrollToBottom() on every token, and the
    // native 'scroll' event from a user's wheel/touch gesture is async — a
    // token can land in that gap and snap the view back down before the event
    // ever fires, which reads as the scroll being stuck (same race noted on
    // jumpToContextBoundary's autoScroll reset). Reading the gesture directly
    // lets an upward scroll win synchronously, before the next token can.
    // Whether the view has been seen away from the bottom since the reader
    // ended the follow. Until then a scroll event at the bottom is not theirs.
    let leftBottom = true;
    const breakAutoScroll = () => {
        if (state.autoScroll) leftBottom = false;
        state.autoScroll = false;
    };
    el.chatHistory.addEventListener('wheel', e => {
        if (e.deltaY < 0 && el.chatHistory.scrollHeight > el.chatHistory.clientHeight) breakAutoScroll();
    }, { passive: true });
    let touchStartY = null;
    el.chatHistory.addEventListener('touchstart', e => {
        touchStartY = e.touches[0]?.clientY ?? null;
    }, { passive: true });
    el.chatHistory.addEventListener('touchmove', e => {
        const y = e.touches[0]?.clientY;
        if (touchStartY != null && y != null && y > touchStartY
            && el.chatHistory.scrollHeight > el.chatHistory.clientHeight) breakAutoScroll();
    }, { passive: true });

    // The keys that scroll the transcript up are the reader's too, as is a
    // mouse held on it (dragging its scrollbar, or a selection that scrolls).
    document.addEventListener('keydown', e => {
        if (['PageUp', 'ArrowUp', 'Home'].includes(e.key)
            && !e.target.closest('input, textarea, select, [contenteditable]')
            && el.chatHistory.scrollHeight > el.chatHistory.clientHeight) breakAutoScroll();
        // The browser's Find only searches what is drawn, and a long chat
        // opens with its last page. Draw the rest as Find opens, so that it
        // reaches the whole chat.
        if ((e.metaKey || e.ctrlKey) && e.key === 'f') {
            drawOlderMessages(0);
        }
    });
    let mouseHeld = false;
    el.chatHistory.addEventListener('pointerdown', e => { mouseHeld = e.pointerType === 'mouse'; });
    window.addEventListener('pointerup', () => { mouseHeld = false; });

    // Reaching the bottom starts the follow. Moving up ends it only while the
    // mouse is held: every other way the reader scrolls up is caught above,
    // and the browser moves this view on its own too. Safari does it more than
    // most (scroll anchoring, a fling carrying on past a scrollTop write, a
    // scroll event reporting a stale height), and a scroll event can't tell
    // any of that from the reader.
    // The bottom here means flush with it, not the button's 60px: a trackpad
    // or finger scrolls up a few pixels per event, and restarting the follow
    // anywhere near the bottom snapped each of those back on the next draw.
    // And it means coming back to the bottom. On an iPhone the scrolling is
    // done by the app around the page, and each scrollTop the follow writes
    // is sent there and answered: until the answer comes the page is told
    // nothing of where the finger has taken the view, and the answer is a
    // scroll event at the bottom (WebKit's RemoteScrollingCoordinator). That
    // event restarted a follow the finger had just ended, the next draw wrote
    // again, and the reader could not scroll out of a reply.
    let lastScrollTop = el.chatHistory.scrollTop;
    // The chat's own box changes when a phone turns or the window is resized,
    // and a chat read at its bottom stays there. A new width reflows every
    // message, and the scrollTop that was the bottom then lands the view some
    // messages above it. The browser can report that with a scroll event
    // before the resize, so both run this first.
    const chatBox = () => `${el.chatHistory.clientWidth}x${el.chatHistory.clientHeight}`;
    let lastBox = chatBox();
    let wasAtBottom = true;
    const holdBottom = () => {
        const chat = el.chatHistory;
        if (chatBox() !== lastBox && wasAtBottom) chat.scrollTop = chat.scrollHeight;
        lastBox = chatBox();
        wasAtBottom = chat.scrollHeight - chat.scrollTop - chat.clientHeight < 1;
    };
    el.chatHistory.addEventListener('scroll', () => {
        holdBottom();
        const { scrollTop, scrollHeight, clientHeight } = el.chatHistory;
        const fromBottom = scrollHeight - scrollTop - clientHeight;
        if (mouseHeld && scrollTop < lastScrollTop && fromBottom > 1) state.autoScroll = false;
        else if (fromBottom < 1 && leftBottom) state.autoScroll = true;
        if (fromBottom >= 1 && !atGlidePosition(scrollTop)) leftBottom = true;
        lastScrollTop = scrollTop;
        updateScrollButton();
        drawOlderSoon();
    });

    // The chat also moves away from its bottom with no scroll event: a longer
    // swipe shown on the last reply, a block opened, the window resized while
    // reading further up. So the button is brought up to date whenever the
    // chat changes size, a message in it does or one leaves it, as well as on
    // scrolling. A message's Back to start button goes by the same sizes.
    const resizes = new ResizeObserver(entries => {
        holdBottom();
        updateScrollButton();
        const chatResized = entries.some(entry => entry.target === el.chatHistory);
        updateTopButtons(chatResized ? [...el.chatHistory.children] : entries.map(entry => entry.target));
    });
    resizes.observe(el.chatHistory);
    for (const child of el.chatHistory.children) resizes.observe(child);
    new MutationObserver(changes => {
        for (const { addedNodes, removedNodes } of changes) {
            addedNodes.forEach(node => node.nodeType === 1 && resizes.observe(node));
            removedNodes.forEach(node => node.nodeType === 1 && resizes.unobserve(node));
        }
        updateScrollButton();
    }).observe(el.chatHistory, { childList: true });
}

// ═══════════════════════════════════════════════════════════════════════════
// INITIALIZATION
// ═══════════════════════════════════════════════════════════════════════════
async function init() {
    initElements();
    // Enter and Esc also confirm and cancel Japanese, Chinese or Korean input
    // while a word is being composed. Those belong to the input method, so no
    // handler may send, save or close on them. Safari reports the confirming
    // Enter with isComposing already false, but keyCode 229.
    window.addEventListener('keydown', e => {
        if ((e.key === 'Enter' || e.key === 'Escape') && (e.isComposing || e.keyCode === 229)) e.stopPropagation();
    }, true);
    // A message's markup is drawn inside Cozy's own page, so a style sheet in
    // one restyles all of it: a card's greeting or a reply holding
    // <style>body{display:none}</style> left a blank window on every load.
    // A form would send the tab away, or post to Cozy's own routes. And an id
    // or name of Cozy's own (user-input, chat-history) put the card's element
    // in the way of every lookup that came after it in the page, so each one
    // is kept apart by a prefix. data- attributes are what Cozy's own controls
    // are found by (data-help opens a help page), so a message keeps none.
    // A picture from another site is how cards illustrate themselves; sound
    // and video from one are not, and can play as soon as the message is drawn.
    DOMPurify.setConfig({ FORBID_TAGS: ['style', 'form', 'audio', 'video'], SANITIZE_NAMED_PROPS: true, ALLOW_DATA_ATTR: false });
    // A link in a reply would take Cozy's own tab, and the chat with it, so
    // every rendered link opens in a new one.
    DOMPurify.addHook('afterSanitizeAttributes', node => {
        if (node.tagName === 'A' && node.hasAttribute('href')) {
            node.setAttribute('target', '_blank');
            node.setAttribute('rel', 'noopener noreferrer');
        }
    });
    setSummaryBudgetChangeHandler(updateContextViews);
    initTooltips();
    initContextMeter();
    loadPrefs();
    el.chatSize.value = state.chatSize;
    document.documentElement.dataset.chatSize = state.chatSize;
    el.sendWithEnter.checked = state.sendWithEnter;
    // Only the responses come early: loadCharacters() still waits for the
    // group below, as the comment there requires, and the prompts and presets
    // are still applied after the settings. The ids are what this browser
    // last had open; the server decides what to resume, and when another device
    // has moved on since, the early chats and messages simply go unused.
    prefetchSelection(state._savedActiveId, state._savedChatId);
    applyTheme(state.theme);
    bindResponsiveShellHandlers();

    // The loading screen stays up until all of this settles, so every serial
    // await here is a full round trip added to perceived boot time — cheap on
    // localhost, not cheap behind a remote server. These four are independent,
    // so they go out together. System prompts still follow settings so they
    // can reuse that response, but their own list was asked for above and is
    // usually back by then.
    let settings;
    await Promise.all([
        loadThemeList(),
        loadPersonas(),
        loadLLMSettings()
            .then(loaded => loadSystemPrompts(settings = loaded)),
        loadLorebooks(),
    ]);
    // Deliberately not in the group above: loadCharacters() cascades into
    // selectChat(), which ends by running the context analysis in
    // context-analysis.js — that reads state.systemPrompts and state.lorebooks,
    // and feeds updateContextBoundary() and the summary trigger. Neither is
    // recomputed after this point, so both must see fully loaded state.
    await loadCharacters();
    dropPrefetched();
    updateComposerState();
    renderLorebookList();
    renderLorebookFlyout();
    updateContextMeter();

    bindFlyoutHandlers();
    bindSheetBackdropHandlers();
    bindSidebarHandlers();
    bindSwipeToClose();
    bindPageScrollLock();
    bindSwipeToOpen();
    bindBackButton();
    bindSettingsHandlers();
    initStorageStats();
    bindBackupHandlers();
    bindCharacterHandlers();
    bindChatHandlers();
    bindMemoryHandlers();
    initSummaryHandlers();
    bindMessageHandlers();
    bindComposerHandlers();
    bindPersonaHandlers();
    bindScrollHandlers();
    enhanceSettingsSelects();
    // After the selects are themed: the setup borrows the Theme picker.
    if (settings?.setup_pending === '1') openSetup();
}

init().catch(err => {
    // Still lift the loading screen below: a spinner that never ends says
    // nothing, and a reload is the way out either way.
    console.error('Cozy failed to start:', err);
    showToast('Cozy hit an error while starting. The browser console has the details.',
        'error', 60000, { label: 'Reload', onClick: () => location.reload() });
}).then(() => {
    // Wait for all avatar images currently in the DOM to finish loading
    const imgs = document.querySelectorAll('[data-has-image="true"]');
    const imgPromises = Array.from(imgs).map(imgEl => {
        const bg = imgEl.style.backgroundImage;
        const urlMatch = bg && bg.match(/url\(['"]?([^'"]+)['"]?\)/);
        if (!urlMatch) return Promise.resolve();
        return new Promise(resolve => {
            const img = new Image();
            img.onload = resolve;
            img.onerror = resolve; // don't block on broken images
            img.src = urlMatch[1];
        });
    });
    // Also wait for web fonts
    const fontReady = document.fonts ? document.fonts.ready : Promise.resolve();
    return Promise.all([fontReady, ...imgPromises]);
}).then(() => {
    const loader = document.getElementById('loading-screen');
    if (loader) {
        loader.classList.add('fade-out');
        // transitionend on its own is not safe for a full-screen overlay: under
        // prefers-reduced-motion the fade collapses to a near-zero duration, and
        // a browser that rounds that away fires no event and leaves the loading
        // screen covering the app forever. Drop it on a timer as well.
        const drop = () => loader.remove();
        loader.addEventListener('transitionend', drop, { once: true });
        setTimeout(drop, 600);
    }
});
