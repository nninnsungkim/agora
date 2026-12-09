export const NOTE_MAX_FRAMES = 16000 * 60;
export function encodeVoiceNote(chunks) {
  const frames=chunks.reduce((n,c)=>n+c.byteLength/2,0);
  if(!Number.isInteger(frames)||frames<1600||frames>NOTE_MAX_FRAMES)throw new Error('Record between 0.1 and 60 seconds.');
  const output=new ArrayBuffer(44+frames*2),bytes=new Uint8Array(output),view=new DataView(output);
  const str=(at,s)=>{for(let i=0;i<s.length;i++)bytes[at+i]=s.charCodeAt(i);};
  str(0,'RIFF');view.setUint32(4,36+frames*2,true);str(8,'WAVEfmt ');view.setUint32(16,16,true);view.setUint16(20,1,true);view.setUint16(22,1,true);view.setUint32(24,16000,true);view.setUint32(28,32000,true);view.setUint16(32,2,true);view.setUint16(34,16,true);str(36,'data');view.setUint32(40,frames*2,true);
  let at=44;for(const chunk of chunks){bytes.set(new Uint8Array(chunk),at);at+=chunk.byteLength;new Uint8Array(chunk).fill(0);}return output;
}
export function clearVoiceNote(chunks){for(const chunk of chunks)new Uint8Array(chunk).fill(0);chunks.length=0;}
