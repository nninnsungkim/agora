import assert from 'node:assert/strict';
import test from 'node:test';
import {liveCoachContext} from '../web/live-coach-context.mjs';

const source = (id) => ({id, title: id, url: `https://example.org/${id}`, publisher: 'Archive', text: id});
const view = {workspace_context: {
  flow: [{id: 't1', label: 'Child', text: 'I saw two tracks.'}],
  card_sources: {first: [source('tracks')], pending: [source('feathers')], other: [source('tracks')]},
  session_source: source('museum'),
}};

test('only visible wording contributes sources, including the old wording of a pending refinement', () => {
  const result = liveCoachContext(view, [{display_id: 'first'}]);
  assert.deepEqual(result.flow, view.workspace_context.flow);
  assert.deepEqual(result.knowledge.map(item => item.id), ['tracks', 'museum']);
  assert.deepEqual(liveCoachContext(view, [{display_id: 'pending'}]).knowledge.map(item => item.id), ['feathers', 'museum']);
});

test('a source shared by two current cards or by the session only appears once', () => {
  const same = {workspace_context: {...view.workspace_context, session_source: source('tracks')}};
  const result = liveCoachContext(same, [{display_id: 'first'}, {display_id: 'other'}]);
  assert.equal(result.knowledge.length, 1);
});

test('a returned public reference is visible during a WAIT and disappears on invalidation', () => {
  const arrived = {workspace_context: {...view.workspace_context, session_source: null, lookup_sources: [source('tracks')]}};
  assert.deepEqual(liveCoachContext(arrived).knowledge, [source('tracks')]);
  assert.deepEqual(liveCoachContext(arrived, [{display_id: 'first'}]).knowledge, [source('tracks')]);
  assert.deepEqual(liveCoachContext({workspace_context:{flow: [], card_sources: {}}}).knowledge, []);
});

test('legacy, cleared, and subsequent views cannot revive evidence from an earlier snapshot', () => {
  const result = liveCoachContext({turns: [{speaker:'CHILD', text:'Unverified'}], delivered_cards:[{id:'old'}]});
  assert.deepEqual(result, {flow: [], knowledge: []});
  assert.deepEqual(liveCoachContext({workspace_context:{flow:[],card_sources:{},session_source:null}}, [{display_id:'first'}]), result);
});

test('a retired pair stays empty and distinct facts can share an authoritative source', () => {
  const a = source('lunar-phases'), b = {...a, text:'Second passage'};
  const v = {workspace_context:{flow:[], inquiry_routes:[], plan_facts:[a,b,{...b,url:'javascript:bad'}],
    lookup_sources:[a], session_source:{...a, text:''}}};
  assert.deepEqual(liveCoachContext(v), {flow:[], knowledge:[a,b], inquiryRoutes:[]});
});
