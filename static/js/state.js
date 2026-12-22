// ═══════════════════════════════════════════════════════════════════════════
// STATE
// ═══════════════════════════════════════════════════════════════════════════
export const state = {
    theme:            'cozy',
    chatSize:         'medium',
    sendWithEnter:    true,
    themes:           [],
    characters:       [],
    activeCharacter:  null,     // full character object
    chats:            [],       // chats for the active character
    activeChat:       null,     // full chat object
    loadingChat:      null,     // current history request, until the transcript is ready
    messages:         [],       // client-side cache of current chat's messages
    currentEdit:      null,
    _savedActiveId:   null,     // what this browser last had open: a prefetch guess only
    _savedChatId:     null,
    personas:         [],
    activePersona:    null,
    openFamilies:     [],       // family ids whose versions are open in the persona menu
    lastVersions:     {},       // family id → last version chosen for that persona
    _savedPersonaId:  null,
    apiModel:         '',
    systemPrompts:       [],
    activeSystemPromptId: null,
    autoScroll:          true,
    modelContextLength:  null,
    contextMaxTokens:    '32768',
    showContextTokenMeter: false,
    useCharacterPrompts: false,
    modelDetails:        {},    // id → context_length (populated on model refresh)
    activeSamplers:      null,  // Set<string> of active sampler keys, null = all active
    apiPresets:          [],
    activeConnectionId:  null,   // a preset's id too, once the connection is saved as one
    settingsSection:     'general',
    lorebooks:           [],     // standalone DB lorebooks (summary list)
    extraRequestParams: '',
    // Auto Summaries — summarizer config (per-chat enablement lives on activeChat)
    summaryApiEndpoint:  '',
    summaryApiKeySet:    false,
    summaryApiModel:     '',
    summaryCapPct:       '10',
    _summaryPollTimer:   null,   // interval id while a run is polling
};

// A chat update returns the whole row. Only its own fields are current:
// the user may have picked a different speaker while the save was in flight.
export function applyChatFields(updated, ...fields) {
    for (const chat of [state.activeChat, state.chats.find(c => c.id === updated.id)]) {
        if (chat?.id !== updated.id) continue;
        for (const field of fields) chat[field] = updated[field];
        chat.updated_at = updated.updated_at;
    }
}

// Active LLM request controller — mutable ref shared across modules.
// Aborting it only stops this page listening: a reply the server has been
// asked for is written and saved there regardless, and `stopRequested` marks
// the explicit Stop that ends it.
export const llm = {
    abortController: null,
    stopRequested: false,
    // The chat whose reply the server is writing for this page to follow, from
    // the moment it is asked for.
    replyChatId: null,
    generationId: null,
    reconnect: null,
    // Claimed synchronously before any send/regen preflight can yield. The
    // controller alone cannot guard that earlier window because it does not
    // exist yet for an ordinary send.
    generationActive: false,
    // The chat whose reply this page watched fail, until the server's copy of
    // that failure is taken back, so that followReply() doesn't say it twice.
    failureShownFor: null,
};

export const SEND_SVG = `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><line x1="22" y1="2" x2="11" y2="13"></line><polygon points="22 2 15 22 11 13 2 9 22 2"></polygon></svg>`;
export const STOP_SVG = `<svg width="20" height="20" viewBox="0 0 24 24" fill="currentColor"><rect x="5" y="5" width="14" height="14" rx="2"/></svg>`;

// ═══════════════════════════════════════════════════════════════════════════
// DOM ELEMENTS
// ═══════════════════════════════════════════════════════════════════════════
export const el = {};

/** Populate el with DOM references. Call once when DOM is ready. */
export function initElements() {
    Object.assign(el, {
        sidebar:         document.getElementById('sidebar'),
        charList:        document.getElementById('char-list'),
        recentChars:     document.getElementById('recent-chars'),
        recentList:      document.getElementById('recent-list'),
        recentBtn:       document.getElementById('recent-btn'),
        charRowMenu:     document.getElementById('char-row-menu'),
        personaRowMenu:  document.getElementById('persona-row-menu'),
        chatRowMenu:     document.getElementById('chat-row-menu'),
        chatFlyout:      document.getElementById('chat-flyout'),
        chatFlyoutBtn:   document.getElementById('chat-flyout-btn'),
        flyoutChatList:  document.getElementById('flyout-chat-list'),
        flyoutNewChatBtn:document.getElementById('flyout-new-chat-btn'),
        flyoutImportChatBtn: document.getElementById('flyout-import-chat-btn'),
        flyoutImportChatFile: document.getElementById('flyout-import-chat-file'),
        newCharBtn:      document.getElementById('new-char-btn'),
        emptyNewCharBtn: document.getElementById('empty-new-char-btn'),
        mainContent:     document.getElementById('main-content'),
        currentCharName: document.getElementById('current-char-name'),
        chatHistory:     document.getElementById('chat-scroll'),
        emptyState:      document.getElementById('empty-state'),
        emptyStateTitle: document.getElementById('empty-state-title'),
        emptyStateText:  document.getElementById('empty-state-text'),
        userInput:       document.getElementById('user-input'),
        sendBtn:         document.getElementById('send-btn'),
        inputContainer:  document.getElementById('input-container'),
        inputWrapper:    document.getElementById('input-wrapper'),
        userProfile:     document.getElementById('user-profile'),
        personaDropup:   document.getElementById('persona-dropup'),
        settingsBtn:       document.getElementById('settings-btn'),
        settingsFlyout:    document.getElementById('settings-flyout'),
        settingsCloseBtn:  document.getElementById('settings-close-btn'),
        settingsSavedTick: document.getElementById('settings-saved-tick'),
        settingsBackBtn:   document.getElementById('settings-back-btn'),
        settingsShell:     document.getElementById('settings-shell'),
        settingsNav:       document.getElementById('settings-nav'),
        settingsPane:      document.getElementById('settings-pane'),
        chatSize:          document.getElementById('settings-chat-size'),
        sendWithEnter:     document.getElementById('settings-send-enter'),
        settingsThemeSelect: document.getElementById('settings-theme-select'),
        backupBtn:         document.getElementById('about-backup-btn'),
        backupMenu:        document.getElementById('about-backup-menu'),
        backupExport:      document.getElementById('about-backup-export'),
        backupRestore:     document.getElementById('about-backup-restore'),
        backupFile:        document.getElementById('about-backup-file'),
        settingsContextMeterToggle: document.getElementById('settings-context-meter-toggle'),
        mobileMenuBtn:     document.getElementById('mobile-menu-btn'),
        mobileBackdrop:    document.getElementById('mobile-backdrop'),
        apiEndpoint:       document.getElementById('settings-api-endpoint'),
        apiEndpointHint:   document.getElementById('api-endpoint-hint'),
        samplerCard:       document.getElementById('sampler-card'),
        apiKey:            document.getElementById('settings-api-key'),
        apiModel:          document.getElementById('settings-model'),
        refreshModels:     document.getElementById('settings-refresh-models'),
        modelPickerMenu:   document.getElementById('model-picker-menu'),
        testApi:           document.getElementById('settings-test-api'),
        syspromptSelect:   document.getElementById('settings-sysprompt-select'),
        syspromptContent:  document.getElementById('settings-sysprompt-content'),
        syspromptNew:      document.getElementById('settings-sysprompt-new'),
        syspromptRename:   document.getElementById('settings-sysprompt-rename'),
        syspromptDelete:   document.getElementById('settings-sysprompt-delete'),
        syspromptPreview:  document.getElementById('settings-sysprompt-preview'),
        syspromptIoBtn:      document.getElementById('settings-sysprompt-io-btn'),
        syspromptIoMenu:     document.getElementById('sysprompt-io-menu'),
        syspromptImport:     document.getElementById('settings-sysprompt-import'),
        syspromptExport:     document.getElementById('settings-sysprompt-export'),
        syspromptImportFile: document.getElementById('settings-sysprompt-import-file'),
        promptBuilderTabs:   document.getElementById('prompt-builder-tabs'),
        useCharacterPrompts: document.getElementById('settings-use-character-prompts'),
        promptCardCallout:   document.getElementById('prompt-card-callout'),
        promptCardText:      document.getElementById('prompt-card-text'),
        promptCardNone:      document.getElementById('prompt-card-none'),
        postHistoryContent:  document.getElementById('settings-posthistory-content'),
        promptRenderedBtn:    document.getElementById('prompt-rendered-btn'),
        promptRenderedModal:  document.getElementById('prompt-rendered-modal'),
        promptRenderedBody:   document.getElementById('prompt-rendered-body'),
        promptRenderedExport: document.getElementById('prompt-rendered-export'),
        promptPreviewModal:   document.getElementById('prompt-preview-modal'),
        promptPreviewContent: document.getElementById('prompt-preview-content'),
        promptPreviewExport:  document.getElementById('prompt-preview-export'),
        samplerTemperature:    document.getElementById('settings-sampler-temperature'),
        samplerDyntempRange:   document.getElementById('settings-sampler-dynatemp-range'),
        samplerDyntempExp:     document.getElementById('settings-sampler-dynatemp-exponent'),
        samplerTopP:           document.getElementById('settings-sampler-top-p'),
        samplerTopK:           document.getElementById('settings-sampler-top-k'),
        samplerMinP:           document.getElementById('settings-sampler-min-p'),
        samplerTopNSigma:      document.getElementById('settings-sampler-top-n-sigma'),
        samplerRepPenalty:     document.getElementById('settings-sampler-rep-penalty'),
        samplerRepeatLastN:    document.getElementById('settings-sampler-repeat-last-n'),
        samplerPresencePen:    document.getElementById('settings-sampler-presence-penalty'),
        samplerFrequencyPen:   document.getElementById('settings-sampler-frequency-penalty'),
        samplerDryMult:        document.getElementById('settings-sampler-dry-multiplier'),
        samplerDryBase:        document.getElementById('settings-sampler-dry-base'),
        samplerDryAllowed:     document.getElementById('settings-sampler-dry-allowed-length'),
        samplerDryLastN:       document.getElementById('settings-sampler-dry-penalty-last-n'),
        samplerXtcProb:        document.getElementById('settings-sampler-xtc-probability'),
        samplerXtcThresh:      document.getElementById('settings-sampler-xtc-threshold'),
        samplerMaxTokens:      document.getElementById('settings-sampler-max-tokens'),
        samplerSeed:           document.getElementById('settings-sampler-seed'),
        samplerDefaultsBtn:    document.getElementById('sampler-defaults-btn'),
        samplerConfigureBtn:   document.getElementById('sampler-configure-btn'),
        samplerPopover:        document.getElementById('sampler-popover'),
        samplerCoreEmpty:      document.getElementById('sampler-core-empty'),
        samplerAdvanced:       document.getElementById('sampler-advanced'),
        personaList:     document.getElementById('persona-list'),
        personaForm:     document.getElementById('persona-inline-form'),
        personaCreateBtn: document.getElementById('persona-create-btn'),
        userName:        document.querySelector('#user-profile .user-name'),
        userTagline:     document.querySelector('#user-profile .user-tagline'),
        userAvatar:      document.querySelector('#user-profile .user-avatar'),
        scrollToBottomBtn:   document.getElementById('scroll-to-bottom-btn'),
        settingsContextTokens: document.getElementById('settings-context-tokens'),
        contextSizeWarning:  document.getElementById('context-size-warning'),
        contextTokenMeter:   document.getElementById('context-token-meter'),
        contextTokenLabel:   document.getElementById('context-token-label'),
        contextTokenBar:     document.getElementById('context-token-bar'),
        apiPreset:           document.getElementById('settings-api-preset'),
        presetNew:           document.getElementById('settings-preset-new'),
        presetRename:        document.getElementById('settings-preset-rename'),
        presetDelete:        document.getElementById('settings-preset-delete'),
        memoryFlyout:        document.getElementById('memory-flyout'),
        memoryFlyoutBtn:     document.getElementById('memory-flyout-btn'),
        authorNoteInput:     document.getElementById('author-note-input'),
        authorNoteCounter:   document.getElementById('author-note-counter'),
        lorebookFlyoutSelect: document.getElementById('lorebook-flyout-select'),
        lorebookManageBtn:   document.getElementById('lorebook-flyout-manage'),
        lorebookList:        document.getElementById('settings-lorebook-list'),
        lorebookNew:         document.getElementById('settings-lorebook-new'),
        lorebookImport:      document.getElementById('settings-lorebook-import'),
        lorebookImportFile:  document.getElementById('settings-lorebook-import-file'),
        lorebookMeta:        document.getElementById('settings-lorebook-meta'),
        lorebookEmptyMeta:   document.getElementById('settings-lorebook-empty-meta'),
        lorebookName:        document.getElementById('settings-lorebook-name'),
        lorebookDescription: document.getElementById('settings-lorebook-description'),
        lorebookScanDepth:   document.getElementById('settings-lorebook-scan-depth'),
        lorebookMaxEntries:  document.getElementById('settings-lorebook-max-entries'),
        lorebookEntries:     document.getElementById('settings-lorebook-entries'),
        lorebookEntriesCard: document.getElementById('settings-lorebook-entries-card'),
        lorebookEntriesCount: document.getElementById('settings-lorebook-entries-count'),
        lorebookEntrySearch: document.getElementById('settings-lorebook-entry-search'),
        lorebookAddEntry:    document.getElementById('settings-lorebook-add-entry'),
        lorebookSave:        document.getElementById('settings-lorebook-save'),
        lorebookDestination: document.getElementById('settings-lorebook-destination'),
        extraParams: document.getElementById('settings-extra-params'),
        // Auto Summaries — per-chat memory card (inside the memory flyout)
        summaryToggle:       document.getElementById('summary-enable-toggle'),
        summaryStatus:       document.getElementById('summary-status'),
        summaryLines:        document.getElementById('summary-lines'),
        summaryCancelBtn:    document.getElementById('summary-cancel-btn'),
        summaryResetBtn:     document.getElementById('summary-reset-btn'),
        summaryBody:         document.getElementById('summary-body'),
        summaryConfigHint:   document.getElementById('summary-config-hint'),
        // Auto Summaries — summarizer settings tab
        summaryEndpoint:     document.getElementById('settings-summary-endpoint'),
        summaryKey:          document.getElementById('settings-summary-key'),
        summaryModel:        document.getElementById('settings-summary-model'),
        summaryRefreshModels: document.getElementById('settings-summary-refresh-models'),
        summaryModelPickerMenu: document.getElementById('summary-model-picker-menu'),
        summaryCapInput:     document.getElementById('settings-summary-cap-pct'),
    });
}

// ═══════════════════════════════════════════════════════════════════════════
// SVG ICONS
// ═══════════════════════════════════════════════════════════════════════════
export const icons = {
    EDIT:       `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="M17 3a2.828 2.828 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5L17 3z"></path></svg>`,
    SAVE:       `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"></polyline></svg>`,
    CANCEL:     `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>`,
    TRASH:      `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><polyline points="3 6 5 6 21 6"></polyline><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"></path></svg>`,
    COPY:       `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2" ry="2"></rect><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path></svg>`,
    STAR:       `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26"></polygon></svg>`,
    STAR_FILLED:`<svg viewBox="0 0 24 24" fill="currentColor" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26"></polygon></svg>`,
    MORE:       `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="1"></circle><circle cx="19" cy="12" r="1"></circle><circle cx="5" cy="12" r="1"></circle></svg>`,
    CHEVLEFT:   `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="15 18 9 12 15 6"></polyline></svg>`,
    CHEVRIGHT:  `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="9 18 15 12 9 6"></polyline></svg>`,
    CHEVDOWN:   `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="6 9 12 15 18 9"></polyline></svg>`,
    PLUS:       `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><line x1="12" y1="5" x2="12" y2="19"></line><line x1="5" y1="12" x2="19" y2="12"></line></svg>`,
    ARROWUP:    `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><line x1="12" y1="19" x2="12" y2="5"></line><polyline points="5 12 12 5 19 12"></polyline></svg>`,
    FORK:       `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><line x1="6" y1="3" x2="6" y2="15"></line><circle cx="18" cy="6" r="3"></circle><circle cx="6" cy="21" r="3"></circle><path d="M18 9a9 9 0 0 1-9 9"></path></svg>`,
};
