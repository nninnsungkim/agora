import test from 'node:test';
import assert from 'node:assert/strict';
import {encodeVoiceNote,clearVoiceNote} from './voice-note.mjs';
test('parent voice note WAV has the declared PCM format and wipes captured buffers',()=>{
 const chunk=new ArrayBuffer(3200);new Int16Array(chunk).fill(45);const wav=encodeVoiceNote([chunk]),view=new DataView(wav);
 assert.equal(view.getUint32(24,true),16000);assert.equal(view.getUint32(40,true),3200);assert.equal(view.getInt16(44,true),45);
 assert.ok(new Uint8Array(chunk).every(v=>v===0));
});
test('abandoned voice notes are wiped without upload',()=>{const chunks=[new Uint8Array([1,2]).buffer];const saved=chunks[0];clearVoiceNote(chunks);assert.equal(chunks.length,0);assert.deepEqual([...new Uint8Array(saved)],[0,0]);});
test('voice notes cannot exceed the bounded duration',()=>assert.throws(()=>encodeVoiceNote([new ArrayBuffer(16000*61*2)])));
