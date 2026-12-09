import test from 'node:test';
import assert from 'node:assert/strict';
import { inquiryCards, repeatsOpening, talkingPointParts, supportingTurns, talkingPointContext, visibleStackItems, waitsForReader } from '../web/talking-point.mjs';

test('prepared wording already in the opening is only shown once', () => {
  assert.equal(repeatsOpening('종이를 접어 보자.', '종이를 접어 보자. 어디가 더 단단할까?'), true);
  assert.equal(repeatsOpening('Fold the paper', 'Fold the paper. What changed?'), true);
  assert.equal(repeatsOpening('Fold the paper twice.', 'Fold the paper. What changed?'), false);
  assert.equal(repeatsOpening('Fold the paper.', ''), false);
});

test('the two question/action lanes select only cards that can actually be displayed', () => {
  const card=(display_id,route_kind,issued_at_ms)=>({display_id,route_kind,issued_at_ms});
  const q1=card('q1','QUESTION',10), q2=card('q2','QUESTION',30), a=card('a1','ACTION',20);
  assert.deepEqual(inquiryCards([q2,q1,a]),[q2,a]);
  assert.deepEqual(inquiryCards([q2,q1,a],new Set(['q1'])),[q1,a]);
  assert.deepEqual(inquiryCards([q2,a],new Set(['q1'])),[q2,a]);
  assert.deepEqual(inquiryCards([q2,card('peer','QUESTION',30),a]),[q2,a]);
  const boundary={...q1,boundary_support:true};
  assert.deepEqual(inquiryCards([boundary,a]),[boundary]);
});

test('a returning parent also gets the other live questions that accumulated in the same lane', () => {
  const row=(display_id, route_kind, issued_at_ms, buffered_while_hidden=false)=>
    ({display_id,route_kind,issued_at_ms,buffered_while_hidden});
  const older=row('older','QUESTION',10,true);
  const newest=row('newest','QUESTION',40,true);
  const action=row('try','ACTION',20,true);
  const previousReading=row('read','QUESTION',5);
  const returned=[previousReading,older,action,newest];
  assert.deepEqual(inquiryCards(returned),[newest,action,older]);
  assert.deepEqual(inquiryCards(returned,new Set(['read'])),[previousReading,action,older,newest]);
  assert.deepEqual(inquiryCards([previousReading,action,newest]),[newest,action]);
});

test('prepared points stay in their lanes while a newer live point is shown', () => {
  const prepared = {display_id:'compare', route_kind:'QUESTION', issued_at_ms:0, opening_material:true};
  const second = {...prepared, display_id:'what-to-measure'};
  const trial = {...prepared, display_id:'test', route_kind:'ACTION'};
  const live = {display_id:'new', route_kind:'QUESTION', issued_at_ms:1000};
  assert.deepEqual(inquiryCards([prepared,second,trial]),[prepared,trial,second]);
  assert.deepEqual(inquiryCards([prepared,second,trial,live]),[live,trial,prepared,second]);
  assert.deepEqual(inquiryCards([second,trial,live]),[live,trial,second]);
});

test('a still-admitted refinement waits while the old evidence is open',()=>{
  const panel={children:[{dataset:{displayId:'old'}, querySelector:()=>true}]};
  const previous={display_id:'old',stack_id:'s',delivery_status:'RENDER_CONFIRMED'};
  assert.equal(waitsForReader(panel,{stack_id:'s',previous_wording:previous}),true);
  assert.equal(waitsForReader(panel,{stack_id:'s'}),false);
  assert.equal(waitsForReader(panel,{stack_id:'s',previous_wording:{...previous, delivery_status:'INVALIDATED'}}),false);
});
import { ui, durationLabel } from '../web/pilot-text.mjs';

test('the Korean pilot localizes the display while preserving the actual guidance and evidence', t => {
  const previous=Object.getOwnPropertyDescriptor(globalThis,'document');
  t.after(()=>previous ? Object.defineProperty(globalThis,'document',previous) : delete globalThis.document);
  const root={lang:'en'};
  Object.defineProperty(globalThis,'document',{value:{documentElement:root},configurable:true});
  assert.equal(ui('Start recording'),'Start recording');
  assert.equal(durationLabel(10),'10 min');
  root.lang='ko';
  assert.equal(ui('Start recording'),'녹음 시작');
  assert.equal(durationLabel(10),'10분');
  const card={display_id:'k',reviewed_through_ms:65000,guidance:{message:'어느 조건을 먼저 바꿔 볼까요?',evidence_turn_ids:['c']}};
  const turns=[{turn_id:'c',transcript_status:'FINAL',text:'음, 저는 아직 잘 모르겠어요.'}];
  assert.equal(talkingPointContext(card,null),'1:05까지의 대화');
  assert.equal(talkingPointParts(card.guidance.message).lead,card.guidance.message);
  assert.equal(supportingTurns(card,turns)[0].text,turns[0].text);
});

test('new and refined wording keep the admitted reading order regardless of issue times', () => {
  const card=(stack_id,issued_at_ms)=>({stack_id,issued_at_ms,guidance:{message:stack_id}});
  const reading=card('ownership',100), other=card('access',200), updated=card('access',350), extra=card('care',300);
  assert.deepEqual(visibleStackItems([reading,other],()=>true),[reading,other]);
  assert.deepEqual(visibleStackItems([reading,updated,extra],()=>true),[reading,updated,extra]);
  assert.deepEqual(visibleStackItems([updated,extra],()=>true),[updated,extra]);
});

test('separates the model-authored lead without inventing or shortening text', () => {
  const message='What else could the camera reveal?\n\nImagine it shows who eats alone.\n\nWho gets to see that?';
  const parts=talkingPointParts(message);
  assert.equal([parts.lead,...parts.detail].join('\n\n'),message);
});
test('a saved single-paragraph card stays complete, including punctuation and markup-like text', () => {
  const message='Consider “A < B.” Does that change your rule?';
  assert.deepEqual(talkingPointParts(message),{lead:message,detail:[]});
});
test('only cited final or corrected turns become evidence; never nearby partial speech', () => {
  const turns=[
    {turn_id:'t1',transcript_status:'FINAL',text:'Original words'},
    {turn_id:'t2',transcript_status:'PARTIAL',text:'Still changing'},
    {turn_id:'t3',transcript_status:'RETRACTED',text:'Withdrawn'},
    {turn_id:'t4',transcript_status:'CORRECTED',text:'Corrected words'},
    {turn_id:'t5',transcript_status:'FINAL',text:'Not cited'},
  ];
  const card={guidance:{evidence_turn_ids:['t1','t2','t3','t4','absent']}};
  assert.deepEqual(supportingTurns(card,turns).map(t=>t.text),['Original words','Corrected words']);
});

test('the context time stays anchored to the displayed point, not the current poll', () => {
  const card={display_id:'shown',reviewed_through_ms:65000};
  for(let i=0;i<100;i++)assert.equal(talkingPointContext(card,null),'Context through 1:05');
});

test('new speech is described as being considered only while work is actually pending', () => {
  const card={display_id:'shown',reviewed_through_ms:65000};
  const context={display_id:'shown',context_through_ms:65000,newer_completed_speech:true};
  assert.equal(talkingPointContext(card,context,true),'Context through 1:05 · Considering newer speech');
  assert.equal(talkingPointContext(card,context,false),'Context through 1:05');
  assert.equal(talkingPointContext(card,{...context,newer_completed_speech:false},true),'Context through 1:05');
});

test('an unrelated draft cannot lend its context or status to the displayed point', () => {
  const card={display_id:'shown',reviewed_through_ms:65000};
  const unrelated={display_id:'unshown-draft',context_through_ms:90000,newer_completed_speech:true};
  assert.equal(talkingPointContext(card,unrelated,true),'Context through 1:05');
});

test('zero is a real context time and missing legacy context is not invented', () => {
  assert.equal(talkingPointContext({display_id:'d',reviewed_through_ms:0}),'Context through 0:00');
  assert.equal(talkingPointContext({display_id:'d',reference_delivery:{reviewed_through_ms:12000}}),'Context through 0:12');
  assert.equal(talkingPointContext({display_id:'d'}),'');
});

test('invalid context times cannot become a false currentness label', () => {
  for(const value of [-1,NaN,Infinity,'5000',true])
    assert.equal(talkingPointContext({display_id:'d',reviewed_through_ms:value}),'');
});

test('only the still-authorized wording of a held refinement stays visible', () => {
  const old={display_id:'a',stack_id:'a',guidance:{message:'Old'},delivery_status:'RENDER_CONFIRMED'};
  const next={display_id:'a2',stack_id:'a',guidance:{message:'New'},previous_wording:old};
  const peer={display_id:'b',stack_id:'b',guidance:{message:'Different'}};
  const held=card=>card!==next;
  assert.deepEqual(visibleStackItems([next,peer],held),[old,peer]);
  assert.deepEqual(visibleStackItems([next,peer],()=>true),[next,peer]);
  assert.deepEqual(visibleStackItems([peer],held),[peer]);
  for(const fallback of [null,{...old,stack_id:'other'},{...old,delivery_status:'INVALIDATED'}]){
    assert.deepEqual(visibleStackItems([{...next,previous_wording:fallback},peer],card=>card===peer),[peer]);
  }
});
