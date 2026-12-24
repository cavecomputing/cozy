// ═══════════════════════════════════════════════════════════════════════════
// GROWING MARKDOWN — drawing text again and again as more of it arrives
//
// A streaming reply is redrawn many times a second. Parsing all of it for each
// draw made every new word cost more than the one before. Its earlier blocks
// stop changing soon after the next ones begin, so they are drawn once and set
// aside, and a draw parses only the end of the text.
// ═══════════════════════════════════════════════════════════════════════════

/**
 * How many of `tokens`, the top-level blocks of a text still growing, can no
 * longer change. The last block is being written, and what it turns out to be
 * can still join it to the one before: a "2" that becomes "2. " carries on the
 * list above it. A link definition can turn up below the links it is for, so a
 * text that has one is never settled.
 */
export function settledBlocks(tokens) {
    if (Object.keys(tokens.links).length) return 0;
    let open = 0;
    for (let i = tokens.length - 1; i >= 0; i--) {
        if (tokens[i].type !== 'space' && ++open === 2) return i;
    }
    return 0;
}

/** The top-level nodes of `tokens`, each with its markup and the length of its text. */
function parseBlocks(tokens, after = '') {
    const parsed = document.createElement('div');
    parsed.innerHTML = DOMPurify.sanitize(marked.parser(tokens) + after);
    return [...parsed.childNodes].map(node =>
        ({ node, markup: node.outerHTML ?? node.data, length: node.textContent.length }));
}

const textLength = nodes => nodes.reduce((sum, { length }) => sum + length, 0);

/**
 * Draw a growing text into `target`, which nothing else may write to. Returns
 * the function that draws the text as it now stands and replaces only the
 * blocks that changed. That gives back the top-level nodes it added and how
 * much text comes before them.
 */
export function growingMarkdown(target) {
    let settled = '';
    let settledLength = 0;
    // What parseBlocks() gave for the nodes drawn after the settled blocks.
    let drawn = null;
    // How much there has to be to settle before it is tried, see below.
    let worthTrying = 0;

    return text => {
        let tokens = text.startsWith(settled) && marked.lexer(text.slice(settled.length));
        // Text that was settled has changed, or has a link definition after all.
        if (settled && (!tokens || Object.keys(tokens.links).length)) {
            settled = '';
            drawn = null;
            tokens = marked.lexer(text);
        }
        if (!drawn) {
            target.replaceChildren();
            settledLength = 0;
            worthTrying = 0;
            drawn = [];
        }

        const nodes = parseBlocks(tokens);
        let kept = 0;
        while (kept < drawn.length && kept < nodes.length && drawn[kept].markup === nodes[kept].markup) kept++;
        // A text node the fader split leaves its pieces after it, so clear to the end.
        for (let node = drawn[kept]?.node; node;) {
            const next = node.nextSibling;
            node.remove();
            node = next;
        }
        const added = nodes.slice(kept).map(({ node }) => node);
        target.append(...added);
        drawn = [...drawn.slice(0, kept), ...nodes.slice(kept)];
        const before = settledLength + textLength(drawn.slice(0, kept));

        const done = tokens.slice(0, settledBlocks(tokens));
        const source = done.map(({ raw }) => raw).join('');
        if (source.length > worthTrying && text.startsWith(source, settled.length)) {
            // HTML in a reply can leave a tag open over the blocks below it. A
            // paragraph put after these shows it: it comes out changed, or
            // inside, or changes them. A tag can stay open for the whole reply,
            // so the next try waits until there is twice as much.
            const alone = parseBlocks(done, '<p>.</p>').map(({ markup }) => markup);
            const last = alone.pop();
            if (last === '<p>.</p>' && alone.every((markup, i) => markup === drawn[i]?.markup)) {
                settled += source;
                settledLength += textLength(drawn.splice(0, alone.length));
                worthTrying = 0;
            } else {
                worthTrying = source.length * 2;
            }
        }
        return { added, before };
    };
}
