// ═══════════════════════════════════════════════════════════════════════════
// PERSONA FAMILIES — a persona and its versions
// ═══════════════════════════════════════════════════════════════════════════
// A version is a persona of its own: a chat, a tick and a message name it by
// its id. What makes several of them one persona is the family_id they share,
// with the name and the picture. Pure logic, free of DOM and app state so it
// stays importable under bare `node` (see Testing gotchas in CLAUDE.md).

/** The personas as families in the menu's order, each one's versions oldest first. */
export function personaFamilies(personas) {
    const families = new Map();
    for (const p of personas) {
        if (!families.has(p.family_id)) families.set(p.family_id, []);
        families.get(p.family_id).push(p);
    }
    return [...families.values()].map(versions => versions.sort((a, b) => a.id - b.id));
}

/** The one version a family's row stands for: the first of the ids `inUse` that is one of them, else the first. */
export function shownVersion(versions, inUse) {
    return inUse.map(id => versions.find(v => v.id === id)).find(Boolean) || versions[0];
}

/** The speaking card shows a version label instead of a tagline, even with company. */
export function versionLine(p, versions, company = '') {
    if (versions.length === 1) return company || p.tagline || p.description || '';
    return [p.version_name, company].filter(Boolean).join(' · ');
}

/**
 * What /persona can name. Each persona by its name, which stands for the
 * version its row shows, and each version of a persona that has several, as
 * "Matt Fantasy". Versions are listed only once `typed` has reached their
 * persona's name, so a bare /persona offers one line per persona.
 */
export function personaTargets(personas, inUse, typed = '') {
    const families = personaFamilies(personas);
    const reached = typed.trim().toLowerCase();
    return [
        ...families.map(versions => ({ name: versions[0].name, persona: shownVersion(versions, inUse) })),
        ...families
            .filter(versions => versions.length > 1 && reached.startsWith(versions[0].name.toLowerCase()))
            .flatMap(versions => versions.map(v => ({ name: `${v.name} ${v.version_name}`, persona: v }))),
    ];
}
