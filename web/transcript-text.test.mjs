import test from 'node:test';
import assert from 'node:assert/strict';
import { readableTranscript, transcriptParts } from './transcript-text.mjs';

test('incomplete speaker spans never label the entire sentence or hide missing words',()=>{
  const turn={text:'This sounds fantastic.',speaker_spans:[{speaker:2,text:'This'}]};
  assert.deepEqual(transcriptParts(turn),[{text:turn.text,speaker:null}]);
});

test('mixed speakers and unattributed words retain their separate boundaries',()=>{
  const spans=[{speaker:0,text:'Yes. '},{speaker:1,text:'No. '},{speaker:null,text:'Maybe.'}];
  assert.deepEqual(transcriptParts({text:'Yes. No. Maybe.',speaker_spans:spans}),spans);
  assert.deepEqual(transcriptParts({text:'Yes.',speaker_id:'stream:speaker:1'}),[{text:'Yes.',speaker:1}]);
});

test('removes isolated hesitation words from visible transcript text', () => {
  assert.equal(readableTranscript('Um, I think, uh, this will work.'), 'I think, this will work.');
  assert.equal(readableTranscript('umm... uhh, um.'), '');
  assert.equal(readableTranscript('I um think the tape helps.'), 'I think the tape helps.');
});

test('retains negation, revisions, repetition and meaningful responses', () => {
  assert.equal(readableTranscript('Um, no, I mean six, uh, not sixteen.'), 'no, I mean six, not sixteen.');
  for (const text of ['Hmm, I am not sure.', 'Uh-huh. I, I think so.', 'I liked that—no, I changed my mind.']) {
    assert.equal(readableTranscript(text), text);
  }
});

test('preserves words that are quoted or explicitly discussed', () => {
  for (const text of [
    'What does "um" mean?', "She wrote 'uh' on the card.", 'He wrote “um?” on the card.', 'The word um is a hesitation.',
    'I say um when I think.', 'What does uh mean?', 'Um is a filler word.',
  ]) assert.equal(readableTranscript(text), text);
});

test('preserves acronyms, names, units and other words containing these letters', () => {
  for (const text of ['UM won the game.', 'I met Um yesterday.', 'It is 5 um wide.', 'The umbrella is enormous.']) {
    assert.equal(readableTranscript(text), text);
  }
});

test('display formatting leaves the canonical source turn untouched', () => {
  const turn = Object.freeze({text:'um, no, not seven.', transcript_version:2, turn_id:'source-1'});
  assert.equal(readableTranscript(turn.text), 'no, not seven.');
  assert.equal(turn.text, 'um, no, not seven.');
  assert.equal(readableTranscript(''), '');
});
