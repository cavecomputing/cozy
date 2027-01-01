from tests.helpers import run_node_module


def test_settled_blocks_read_the_same_apart_from_the_rest():
    """However much of a text has arrived, what is set aside and what is parsed
    again have to come to what parsing it whole does."""
    run_node_module(r"""
        import assert from 'node:assert/strict';
        import { createRequire } from 'node:module';
        import { settledBlocks } from './static/js/growing-markdown.js';

        const marked = createRequire(process.cwd() + '/')('./static/vendor/marked.min.js');
        marked.use({ breaks: true, gfm: true });
        const html = source => marked.parser(marked.lexer(source));

        const texts = [
            // A list goes on over blank lines, and a "3" is one until its dot arrives.
            'Before.\n\n1. one\n\n2. two\n\n3. three\n\n   more of three\n\nAfter.\n\n- a\n  - b\n- c\n\nEnd.\n\nLast.',
            // Blank lines in code, and a fence nothing has closed yet.
            'Before.\n\n```js\nlet a;\n\n\n- b\n```\n\nBetween.\n\n    indented\n\n    still\n\nEnd.\n\nLast.',
            // Lines that turn the paragraph above them into something else.
            'Title\n===\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\nSub\n---\n\n> quote\nlazy\n\n***\n\nEnd.\n\nLast.',
        ];
        for (const text of texts) {
            let most = 0;
            for (let end = 1; end <= text.length; end++) {
                const soFar = text.slice(0, end);
                const tokens = marked.lexer(soFar);
                const settled = tokens.slice(0, settledBlocks(tokens)).map(token => token.raw).join('');
                assert.ok(soFar.startsWith(settled));
                assert.equal(html(settled) + html(soFar.slice(settled.length)), html(soFar));
                assert.equal(html(settled) + html(text.slice(settled.length)), html(text));
                most = Math.max(most, settled.length);
            }
            assert.ok(most > text.length / 2, 'most of the text was set aside');
        }

        // The definition below a link is what makes it one.
        assert.equal(settledBlocks(marked.lexer('A [link].\n\nMore.\n\nMore.\n\n[link]: /there')), 0);
    """)
