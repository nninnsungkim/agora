import test from 'node:test';
import assert from 'node:assert/strict';
import { PresentationCursor, nextViewDelay } from './presentation.mjs';

test('presentation stays through a WAIT and late replies cannot undo withdrawal', () => {
  const cursor = new PresentationCursor('s');
  const view = (revision, card) => ({session_id:'s', presentation:{revision, card}});
  assert.equal(cursor.accept(view(1, {display_id:'d'})), true);
  assert.equal(cursor.canAcknowledge('d'), true);
  // A WAIT is a decision; presentation still explicitly contains the same card.
  cursor.accept({...view(1, {display_id:'d'}), status:{decision:'WAIT'}});
  assert.equal(cursor.card.display_id, 'd');
  cursor.accept(view(2, null));
  assert.equal(cursor.canAcknowledge('d'), false);
  assert.equal(cursor.accept(view(1, {display_id:'d'})), false);
  assert.equal(cursor.card, null);
});

test('previous-session replies and malformed revisions cannot replace the card', () => {
  const cursor = new PresentationCursor('new');
  assert.equal(cursor.accept({session_id:'old', presentation:{revision:100, card:{display_id:'old'}}}), false);
  assert.equal(cursor.accept({session_id:'new', presentation:{card:{display_id:'bad'}}}), false);
  assert.equal(cursor.card, null);
});

test('a delayed response cannot restart the lease of an unconfirmed card', () => {
  const cursor = new PresentationCursor('s');
  cursor.accept({session_id:'s', server_now_ms:100, presentation:{revision:1,
    card:{display_id:'d', delivery_status:'ISSUED', delivery_deadline_ms:200}}},
    {sentAt:10, now:111});
  assert.equal(cursor.card, null);
});

test('layout is checked against the original lease and a confirmed card stays readable', () => {
  const cursor = new PresentationCursor('s');
  const view = {session_id:'s', server_now_ms:100, presentation:{revision:1,
    card:{display_id:'d', delivery_status:'ISSUED', delivery_deadline_ms:200}}};
  cursor.accept(view,{sentAt:10,now:20});
  assert.equal(cursor.canAcknowledge('d',111),false);
  assert.equal(cursor.canAcknowledge('d',100),true);
  cursor.confirm('d');
  cursor.accept(view,{sentAt:10,now:10000});
  assert.equal(cursor.canAcknowledge('d',10000),true);
  cursor.accept({...view,presentation:{revision:2,card:null}},{sentAt:10,now:10000});
  assert.equal(cursor.canAcknowledge('d',10000),false);
});

test('unchanged deltas preserve the card and cannot hide a missing revision', () => {
  const cursor = new PresentationCursor('s');
  assert.equal(cursor.accept({session_id:'s',presentation:{revision:2,unchanged:true}}),false);
  cursor.accept({session_id:'s',presentation:{revision:2,card:{display_id:'d'}}});
  assert.equal(cursor.accept({session_id:'s',presentation:{revision:2,unchanged:true}}),true);
  assert.equal(cursor.card.display_id,'d');
  assert.equal(cursor.accept({session_id:'s',presentation:{revision:3,unchanged:true}}),false);
  assert.equal(cursor.revision,2);
  assert.equal(nextViewDelay({pending:true}),250);
  assert.equal(nextViewDelay({research_pending:true}),250);
  assert.equal(nextViewDelay({pending:false,research_pending:false}),900);
});

test('stack views verify, update only the named slot, and cannot revive a removed point', () => {
  const cursor = new PresentationCursor('s');
  const first = {display_id:'first',stack_id:'a',delivery_status:'RENDER_CONFIRMED'};
  const second = {display_id:'second',stack_id:'b',delivery_status:'RENDER_CONFIRMED'};
  const refine = {display_id:'revision',stack_id:'a',delivery_status:'ISSUED',
    scheduled_talking_point:true,delivery_deadline_ms:1000,previous_wording:first};
  const view = (revision,rows,extra={}) => ({session_id:'s',server_now_ms:100,
    presentation:{revision},guidance_stack:rows,verify_scheduled_display:true,...extra});
  cursor.accept(view(1,[first,second]));
  const held=view(2,[refine,second]);
  assert.equal(cursor.pendingVerification(held),refine);
  cursor.accept(held);
  assert.deepEqual(cursor.cards,[first,second]);
  cursor.accept({...held,verified_display_id:'revision'});
  assert.deepEqual(cursor.cards,[refine,second]);
  assert.ok(cursor.canAcknowledge('revision',100));
  cursor.confirm('revision');
  cursor.accept(view(3,[refine]));
  assert.equal(cursor.canAcknowledge('second'),false);
  assert.equal(cursor.canAcknowledge('first'),false);
  assert.equal(cursor.accept(held),false);
  cursor.accept(view(4,[]));
  assert.deepEqual(cursor.cards,[]);
});
