import assert from 'node:assert/strict';
import test from 'node:test';
import {asksForReminder, confirmedSchedule, quietNow, suggestedTime} from '../companion-web/src/reminder-time.mjs';

process.env.TZ = 'America/New_York';

test('spoken date suggestions leave unknown times for the child to choose', () => {
    const thursday = new Date(2026,11,3,23,45);
    assert.deepEqual(suggestedTime('Remind me in 30 minutes.',thursday),{day:'2026-12-04',time:'00:15'});
    assert.deepEqual(suggestedTime('내일 오후 4시 15분에 알려줘.',thursday),{day:'2026-12-04',time:'16:15'});
    assert.deepEqual(suggestedTime('Remind me Saturday after school.',thursday),{day:'2026-12-05',time:''});
    assert.deepEqual(suggestedTime('Remind me to try both versions.',thursday),{day:'',time:''});
    assert.equal(asksForReminder('Could you remind me Saturday?'),true);
    assert.equal(asksForReminder('내일 다시 들어보라고 알려줘.'),true);
    assert.equal(asksForReminder('달이 왜 뜨는지 다시 알려줘.'),false);
    assert.equal(asksForReminder('Remind me what the rules are.'),false);
});

test('quiet hours and daylight saving transitions require a different time', () => {
    const date = new Date(2026,0,1,14);
    assert.deepEqual(confirmedSchedule('2026-10-03','22:00',date),{error:'quiet',next:{day:'2026-10-04',time:'08:00'}});
    assert.equal(confirmedSchedule('2026-03-08','02:30',date).error,'invalid');
    assert.equal(confirmedSchedule('2026-11-01','01:30',date).error,'ambiguous');
    assert.deepEqual(confirmedSchedule('2026-12-04','16:00',date),
        {due_at:'2026-12-04T21:00:00.000Z',local_time:'2026-12-04T16:00',zone:'America/New_York'});
    assert.equal(quietNow(new Date(2026,11,4,7,59)),true);
    assert.equal(quietNow(new Date(2026,11,4,8)),false);
});
