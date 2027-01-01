// ═══════════════════════════════════════════════════════════════════════════
// PRESET MATCH — name lookup for the slash commands that pick by name
// ═══════════════════════════════════════════════════════════════════════════
// Pure logic, free of DOM and app state so it stays importable under bare
// `node` (see Testing gotchas in CLAUDE.md).

// A version is <major>.<minor>, digits only: "4.0", "2.10".
export const VERSION_RE = /^\d+\.\d+$/;

// "NanoBear v4.0" is NanoBear at version 4.0: a name may end in " v" and a
// version. Mirrors VERSIONED_NAME_RE in nanook/defaults.py.
const VERSIONED_NAME_RE = /^(.+?) v(\d+\.\d+)$/;

/** A name as [the name before its version, the version], '' when it has none. */
export function splitVersion(name) {
    const match = VERSIONED_NAME_RE.exec(name);
    return match ? [match[1], match[2]] : [name, ''];
}

/**
 * Order a preset by the version its name ends in, the way nanook/defaults.py's
 * version_key() does: the two halves as integers, a name without one lowest.
 */
function versionKey(preset) {
    const [, version] = splitVersion(String(preset?.name ?? ''));
    if (!version) return [-1, 0];
    const [major, minor] = version.split('.');
    return [Number(major), Number(minor)];
}

/** The newest of *list*, keeping the first entry when versions tie. */
export function newestPreset(list) {
    return list.reduce((best, p) => {
        const [bMajor, bMinor] = versionKey(best);
        const [pMajor, pMinor] = versionKey(p);
        return pMajor > bMajor || (pMajor === bMajor && pMinor > bMinor) ? p : best;
    });
}

const names = list => list.map(p => p.name);
const title = preset => splitVersion(preset.name)[0].toLowerCase();

/**
 * Resolve a typed name against [{id, name}, …], case-insensitively.
 *
 * A whole name wins. Otherwise the name without its version, then the start
 * of a name, picks the newest edition among the presets it reaches, as long as
 * they all share one name: "nanobear" is the newest NanoBear, never NanoBear
 * Story. Anything else resolves to an error carrying the names the caller
 * should offer.
 */
export function matchPresetByName(presets, query) {
    const list = Array.isArray(presets) ? presets.filter(p => typeof p?.name === 'string') : [];
    const typed = String(query ?? '').trim().toLowerCase();
    if (!typed) return { error: 'missing', candidates: names(list) };

    const whole = list.find(p => p.name.toLowerCase() === typed);
    if (whole) return { preset: whole };
    let pool = list.filter(p => title(p) === typed);
    if (!pool.length) pool = list.filter(p => p.name.toLowerCase().startsWith(typed));
    if (!pool.length) return { error: 'unknown', candidates: names(list) };
    if (new Set(pool.map(title)).size > 1) return { error: 'ambiguous', candidates: names(pool) };
    return { preset: newestPreset(pool) };
}
