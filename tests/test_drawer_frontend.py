from tests.helpers import run_node_module


def test_the_sidebar_carries_on_at_the_fingers_speed():
    """The slide starts at the speed it is given, never runs past its end, and
    from a tap starts from rest."""
    run_node_module(r"""
        import assert from 'node:assert/strict';
        import { springEasing } from './static/js/drawer.js';

        const points = speed => springEasing(speed).match(/[\d.]+/g).map(Number);
        const startSpeed = speed => (points(speed)[1] - points(speed)[0]) / (0.45 / 30);

        assert.ok(startSpeed(0) < 3);
        assert.ok(startSpeed(12) > 9 && startSpeed(12) < 13);
        for (const speed of [0, 5, 12, 60, -5]) {
            const all = points(speed);
            assert.equal(all[0], 0);
            assert.equal(all.at(-1), 1);
            assert.ok(all.every(point => point >= 0 && point <= 1), `speed ${speed} left the way`);
        }
    """)


def test_a_short_pull_or_a_flick_is_enough_either_way():
    run_node_module(r"""
        import assert from 'node:assert/strict';
        import { endsOpen } from './static/js/drawer.js';

        // Let go at rest: pulled from shut, then from open.
        assert.equal(endsOpen(0.05, 0, 0), false);
        assert.equal(endsOpen(0.2, 0, 0), true);
        assert.equal(endsOpen(0.9, 0, 1), true);
        assert.equal(endsOpen(0.7, 0, 1), false);
        // Thrown: a flick counts from less, and one back the other way undoes the pull.
        assert.equal(endsOpen(0.06, 1.5, 0), true);
        assert.equal(endsOpen(0.94, -1.5, 1), false);
        assert.equal(endsOpen(0.4, -2, 0), false);
        assert.equal(endsOpen(0.6, 2, 1), true);
    """)


def test_a_finger_throws_a_panel_only_if_it_is_moving_as_it_lifts():
    run_node_module(r"""
        import assert from 'node:assert/strict';
        import { fingerSpeed } from './static/js/drawer.js';

        const trail = [{ at: 0, time: 0 }, { at: 10, time: 100 }, { at: 60, time: 150 }];
        const lift = (timeStamp, type = 'pointerup') => ({ type, timeStamp });

        // Over its last moments, not the whole drag.
        assert.equal(fingerSpeed(trail, lift(160)), 1000);
        // Held still before it lifted, taken away by the browser, or never moved.
        assert.equal(fingerSpeed(trail, lift(400)), 0);
        assert.equal(fingerSpeed(trail, lift(160, 'pointercancel')), 0);
        assert.equal(fingerSpeed(trail.slice(0, 1), lift(5)), 0);
    """)
