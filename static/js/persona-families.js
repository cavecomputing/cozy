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

/** The one version a family's row stands for: the one speaking, else the one in the chat, else the first. */
export function shownVersion(versions, speakerId, sceneIds = []) {
    return versions.find(v => v.id === speakerId) || versions.find(v => sceneIds.includes(v.id)) || versions[0];
}

/** `text` with the version's name in front, for a persona that has several: "Fantasy · Knight". */
export function versionLine(p, versions, text) {
    return versions.length > 1 ? [p.version_name, text].filter(Boolean).join(' · ') : text;
}

/**
 * What /persona can name. Each persona by its name, which stands for the
 * version its row shows, and each version of a persona that has several, as
 * "Matt Fantasy". Versions are listed only once `typed` has reached their
 * persona's name, so a bare /persona offers one line per persona.
 */
export function personaTargets(personas, speakerId, sceneIds, typed = '') {
    const families = personaFamilies(personas);
    const reached = typed.trim().toLowerCase();
    return [
        ...families.map(versions => ({ name: versions[0].name, persona: shownVersion(versions, speakerId, sceneIds) })),
        ...families
            .filter(versions => versions.length > 1 && reached.startsWith(versions[0].name.toLowerCase()))
            .flatMap(versions => versions.map(v => ({ name: `${v.name} ${v.version_name}`, persona: v }))),
    ];
}
