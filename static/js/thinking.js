// ═══════════════════════════════════════════════════════════════════════════
// THINKING TAG PARSER
// ═══════════════════════════════════════════════════════════════════════════
import { growingMarkdown } from './growing-markdown.js';

// Known thinking tag pairs — checked in order, first match wins
const THINKING_TAG_PAIRS = [
    { open: '<think>',       close: '</think>' },
    { open: '<thinking>',    close: '</thinking>' },
    { open: '<|thinking|>',  close: '<|/thinking|>' },
];

export function parseThinkingContent(text) {
    if (!text) return { thinking: null, response: text, hasThinking: false };

    // Find the first matching open tag
    let bestOpen = -1, matched = null;
    for (const pair of THINKING_TAG_PAIRS) {
        const idx = text.indexOf(pair.open);
        if (idx !== -1 && (bestOpen === -1 || idx < bestOpen)) {
            bestOpen = idx;
            matched = pair;
        }
    }
    if (!matched) {
        // A template that opens the block itself (QwQ, R1 distills on a
        // backend that doesn't split reasoning out) leaves only the close tag
        // in the reply; everything before it is the reasoning.
        const orphan = THINKING_TAG_PAIRS.find(pair => text.includes(pair.close));
        if (!orphan) return { thinking: null, response: text, hasThinking: false };
        return parseThinkingContent(orphan.open + text);
    }

    const closeIdx = text.indexOf(matched.close, bestOpen + matched.open.length);
    if (closeIdx === -1) {
        // Tag opened but not closed (still streaming)
        return {
            thinking: text.slice(bestOpen + matched.open.length),
            response: text.slice(0, bestOpen),
            incomplete: true,
            hasThinking: true,
            // Edits need a complete segment to reattach. Closing an interrupted
            // block here prevents the edited response from becoming reasoning.
            thinkingSegment: text.slice(bestOpen) + matched.close,
        };
    }
    const thinking = text.slice(bestOpen + matched.open.length, closeIdx);
    const response = text.slice(0, bestOpen) + text.slice(closeIdx + matched.close.length);
    // thinkingSegment keeps the tags so callers can reassemble the full text
    const thinkingSegment = text.slice(bestOpen, closeIdx + matched.close.length);
    return {
        thinking: thinking.trim(),
        response: response.trim(),
        thinkingSegment,
        hasThinking: true,
    };
}

/**
 * Advance a streaming reveal cutoff past any thinking tag it landed inside,
 * so a partial `<think>` or `</think>` does not briefly render as visible text.
 */
export function revealPastThinkingTag(text, cutoff) {
    for (const pair of THINKING_TAG_PAIRS) {
        for (const tag of [pair.open, pair.close]) {
            const from = Math.max(0, cutoff - tag.length + 1);
            const idx = text.indexOf(tag, from);
            if (idx !== -1 && idx < cutoff && cutoff < idx + tag.length) {
                return idx + tag.length;
            }
        }
    }
    return cutoff;
}

// The reasoning each thinking block was last drawn from, and what draws it
// while it grows. A streaming reply is redrawn many times a second, and once
// its reasoning has closed only the answer below it is still growing.
const drawnThinking = new WeakMap();

/** Render or update the thinking block above message content. */
export function renderThinkingBlock(msgBody, parsed, { collapse = false } = {}) {
    let block = msgBody.querySelector('.thinking-block');
    if (!parsed.hasThinking) {
        if (block) block.remove();
        return;
    }
    if (!block) {
        block = document.createElement('div');
        block.className = 'thinking-block';
        block.innerHTML = `
            <button class="thinking-toggle">
                <span class="chevron">&#9654;</span>
                <span class="thinking-label">Thinking\u2026</span>
            </button>
            <div class="thinking-content"></div>`;
        block.querySelector('.thinking-toggle').addEventListener('click', () => {
            block.querySelector('.thinking-toggle').classList.toggle('open');
            block.querySelector('.thinking-content').classList.toggle('open');
        });
        const contentEl = msgBody.querySelector('.message-content');
        msgBody.insertBefore(block, contentEl);
    }
    const label = block.querySelector('.thinking-label');
    label.textContent = parsed.incomplete ? 'Thinking\u2026' : 'Thinking';
    const thinkContent = block.querySelector('.thinking-content');
    const thinking = parsed.thinking || '';
    const last = drawnThinking.get(thinkContent);
    if (last?.thinking !== thinking) {
        const draw = parsed.incomplete ? last?.draw || growingMarkdown(thinkContent) : null;
        if (draw) draw(thinking);
        else thinkContent.innerHTML = DOMPurify.sanitize(marked.parse(thinking));
        drawnThinking.set(thinkContent, { thinking, draw });
    }
    if (collapse) {
        block.querySelector('.thinking-toggle').classList.remove('open');
        thinkContent.classList.remove('open');
    }
}
