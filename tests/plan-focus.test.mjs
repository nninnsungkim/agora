import test from 'node:test';
import assert from 'node:assert/strict';
import {setTimeout as nextTurn} from 'node:timers/promises';
import {recheckPlanOnReturn} from '../web/conundrums.js';

test('focus in a project preview stays in the plan while leaving still hides and verifies it', async () => {
    const tab = Object.assign(new EventTarget(), {setTimeout, clearTimeout});
    let focused = true;
    const doc = Object.assign(new EventTarget(), {defaultView:tab, hidden:false, hasFocus:() => focused});
    const events = [];
    const guard = recheckPlanOnReturn(doc, {
        active:() => true,
        cover:hidden => events.push(hidden ? 'hide' : 'show'),
        verify:async () => events.push('check'),
        unavailable:error => { throw error; },
    });
    try {
        tab.dispatchEvent(new Event('blur'));
        await nextTurn(0);
        assert.deepEqual(events, []);

        focused = false;
        tab.dispatchEvent(new Event('blur'));
        await nextTurn(0);
        assert.deepEqual(events, ['hide']);

        focused = true;
        tab.dispatchEvent(new Event('focus'));
        await nextTurn(0);
        assert.deepEqual(events, ['hide', 'check', 'show']);
    } finally {
        guard.dispose();
    }
});
