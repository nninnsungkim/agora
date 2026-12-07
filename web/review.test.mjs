import test from 'node:test';
import assert from 'node:assert/strict';
import { exportReviews, finishReview } from './review.mjs';
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';

const pack = {rows:[{row_id:'one'}, {row_id:'two'}]};
const answers = {intervention:'WAIT',value:'NA',evidence:'NA',repetition:'NA',attention:'NA'};
test('opening or exporting a pack does not manufacture human judgments', () => {
  const result = exportReviews(pack,{},'Reviewer','PARENT','test-time');
  assert.equal(result.reviewed_count, 0);
  assert.equal(result.rows[0].human_review, null);
  assert.throws(() => finishReview({},'','Reviewer','PARENT','test-time'));
  assert.throws(() => exportReviews(pack,{},'','','test-time'));
});
test('only explicitly completed rows count and retain reviewer attribution', () => {
  const one = finishReview(answers,'Useful silence','Reviewer','PARENT','test-time');
  const result = exportReviews(pack,{one},'Reviewer','PARENT','export-time');
  assert.equal(result.reviewed_count, 1);
  assert.equal(result.rows[0].human_review.reviewer, 'Reviewer');
  assert.equal(result.rows[1].human_review, null);
  assert.deepEqual(pack, {rows:[{row_id:'one'}, {row_id:'two'}]});
});

test('offline reviewer boots, highlights evidence and exports only explicit completed reviews', async () => {
  // Minimal DOM exercises the actual bundled controller, without claiming
  // browser layout or human review. No network or model fixtures are invoked.
  const elements = new Map();
  class Element {
    constructor() {this.children=[]; this.value=''; this.textContent='';}
    set id(value) {this._id=value; elements.set(value,this);}
    get id() {return this._id;}
    append(...items) {this.children.push(...items);}
    add(item) {this.append(item);}
    replaceChildren(...items) {this.children=items;}
    click() {}
  }
  const get = id => {if (!elements.has(id)) {const item=new Element(); item.id=id;} return elements.get(id);};
  const row = id => ({row_id:id,source_id:'s',topic:'An inquiry',context_version:1,
    conversation:[{speaker:'CHILD',turn_id:'t1',text:'My own thought.'}], previous_guidance:[],
    provided_knowledge:{}, model_output:{guidance:{message:'A fixture insight.',evidence_turn_ids:['t1']}},
    engine_result:{decision:'SHOW',reason_codes:[]}, human_review:null});
  get('review-data').textContent=JSON.stringify({sources:[{source_id:'s'}],rows:[row('one'),row('two')]});
  let exported;
  runInNewContext(readFileSync(new URL('./review.mjs', import.meta.url),'utf8').replaceAll('export function ','function '), {
    document:{getElementById:get,createElement:() => new Element()},
    Option:function(text,value){this.text=text; this.value=value;}, Blob, Date, Set,
    URL:{createObjectURL:blob => {exported=blob; return 'blob:fixture';}, revokeObjectURL:() => {}},
    setTimeout:callback => callback(),
  });
  assert.equal(get('guidance').textContent,'A fixture insight.');
  assert.equal(get('review-app').hidden,false);
  assert.equal(get('static-review').hidden,true);
  assert.equal(get('conversation').children[0].className,'turn evidence');
  assert.equal(get('row-status').textContent,'미검토');
  get('complete').onclick();
  assert.match(get('message').textContent,/모두 선택/);
  assert.equal(get('reviewer-settings').open,true);
  get('reviewer').value='Reviewer'; get('reviewer-role').value='PARENT';
  for (const [key,value] of Object.entries(answers)) get(key).value=value;
  get('complete').onclick();
  get('comment').value='Revised view'; get('comment').oninput();
  get('download').onclick();
  assert.equal(JSON.parse(await exported.text()).reviewed_count,0);
  get('complete').onclick();
  get('next').onclick();
  assert.equal(get('value').value,'');
  get('download').onclick();
  const result=JSON.parse(await exported.text());
  assert.equal(result.reviewed_count,1);
  assert.equal(result.rows[0].human_review.comment,'Revised view');
  assert.equal(result.rows[1].human_review,null);
});
