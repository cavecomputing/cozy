from tests.helpers import run_node_module


def test_a_tap_always_shows_and_a_scroll_never_does():
    """A button lights up at once and a row in a list after a wait, so that a
    finger starting to scroll does not light it. The quickest tap still shows."""
    run_node_module(r"""
        import assert from 'node:assert/strict';

        const listeners = {};
        globalThis.document = { addEventListener: (type, run) => { listeners[type] = run; } };
        globalThis.getComputedStyle = node => ({ overflowY: node.overflowY });
        const { bindPressFeedback } = await import('./static/js/press.js');
        bindPressFeedback();

        const button = list => {
            const classes = new Set();
            const node = {
                offsetWidth: 44, dataset: {}, disabled: false,
                parentElement: { scrollHeight: list ? 900 : 300, clientHeight: 300, overflowY: 'auto' },
                classList: { add: name => classes.add(name), remove: name => classes.delete(name) },
                matches: selector => node.disabled && selector.startsWith(':disabled'),
                closest: selector => selector.startsWith('button') ? node : null,
                get pressed() { return classes.has('pressed'); },
            };
            return node;
        };
        const send = (type, target, y = 0, pointerType = 'touch') =>
            listeners[type]({ target, clientX: 0, clientY: y, isPrimary: true, pointerType });
        const wait = ms => new Promise(resolve => setTimeout(resolve, ms));

        // Outside a list: at once, for as long as the finger stays, then back to nothing.
        const send44 = button(false);
        send('pointerdown', send44);
        assert.ok(send44.pressed);
        assert.equal(send44.dataset.pressSize, 'icon');
        await wait(150);
        assert.ok(send44.pressed);
        send('pointerup');
        await wait(30);
        assert.ok(!send44.pressed);
        assert.equal(send44.dataset.pressSize, 'icon');
        await wait(400);
        assert.equal(send44.dataset.pressSize, undefined);

        // In a list: not for a scroll, whether the browser or Nanook moves the page.
        const row = button(true);
        for (const [type, y] of [['pointercancel', 0], ['pointermove', 30]]) {
            send('pointerdown', row);
            send(type, row, y);
            await wait(120);
            assert.ok(!row.pressed);
        }
        // Held until it opened something, the row lets go with the finger still down.
        send('pointerdown', row);
        await wait(120);
        assert.ok(row.pressed);
        send('held');
        await wait(30);
        assert.ok(!row.pressed);
        // A tap shorter than the wait shows all the same.
        send('pointerdown', row);
        assert.ok(!row.pressed);
        send('pointerup');
        assert.ok(row.pressed);
        await wait(150);
        assert.ok(!row.pressed);

        // A second tap before the first has settled keeps its whole release.
        send('pointerdown', send44);
        send('pointerup');
        await wait(110);
        send('pointerdown', send44);
        await wait(400);
        assert.ok(send44.pressed);
        assert.equal(send44.dataset.pressSize, 'icon');
        send('pointerup');

        // A mouse has :active, and a disabled button does nothing.
        const off = button(false);
        send('pointerdown', off, 0, 'mouse');
        assert.ok(!off.pressed);
        off.disabled = true;
        send('pointerdown', off);
        assert.ok(!off.pressed);
    """)
