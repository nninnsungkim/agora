import React, { useEffect, useRef, useState } from 'react';
import { Alert, AppState, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { requestRecordingPermissionsAsync, useAudioStream } from 'expo-audio';
import { File, Paths } from 'expo-file-system';
import * as Sharing from 'expo-sharing';
import { encodeVoiceNote, clearVoiceNote, NOTE_MAX_FRAMES } from './voice-note.mjs';

function Button({children,onPress,disabled}){return <Pressable accessibilityRole="button" disabled={disabled} onPress={onPress} style={[s.button,disabled&&{opacity:.5}]}><Text style={s.buttonText}>{children}</Text></Pressable>;}
export default function FamilyLibrary({request,onConversation}){
 const [data,setData]=useState(null),[error,setError]=useState(''),[parent,setParent]=useState('Parent'),[child,setChild]=useState(''),[consent,setConsent]=useState(false),[text,setText]=useState(''),[kind,setKind]=useState('PARENT_NOTE'),[subject,setSubject]=useState(null),[question,setQuestion]=useState(''),[answer,setAnswer]=useState(null),[selected,setSelected]=useState(null),[busy,setBusy]=useState(false),[recording,setRecording]=useState(false),[message,setMessage]=useState('');
 const buffers=useRef([]),active=useRef(false),frames=useRef(0),timer=useRef(null),stopRef=useRef(null);
 const [editText,setEditText]=useState(''),[selectedChild,setSelectedChild]=useState(null),[topic,setTopic]=useState('');
 const {stream}=useAudioStream({sampleRate:16000,channels:1,encoding:'int16',onBuffer:buffer=>{
  if(!active.current)return;
  if(buffer.sampleRate!==16000||buffer.channels!==1){void stopRef.current?.(true);return;}
  const copy=buffer.data.slice(0),count=copy.byteLength/2;
  if(frames.current+count>NOTE_MAX_FRAMES){new Uint8Array(copy).fill(0);void stopRef.current?.(false);return;}
  buffers.current.push(copy);frames.current+=count;
 }});
 async function run(fn){setBusy(true);setError('');try{await fn();}catch(e){setError(e.message);}finally{setBusy(false);}}
 async function load(){const value=await request('/family/library',{});setData(value);setSubject(old=>old||value.people?.find(p=>p.kind==='PARENT')?.id);if(value.consent)setSelectedChild(old=>old===null?(value.people?.find(p=>p.kind==='CHILD')?.id||''):old);}
 useEffect(()=>{void run(load);return()=>{active.current=false;clearTimeout(timer.current);clearVoiceNote(buffers.current);};},[]);
 useEffect(()=>{const listener=AppState.addEventListener('change',state=>{if(state!=='active'&&active.current)void stopRef.current?.(true);});return()=>listener.remove();},[]);
 useEffect(()=>()=>{if(stream.isStreaming)stream.stop();},[stream]);
 async function voice(){
  if(active.current){await stopRef.current(false);return;}
  const ready=await request('/family/audio-readiness',{});if(!ready.enabled)throw Error(ready.message);
  const permission=await requestRecordingPermissionsAsync();if(!permission.granted)throw Error('Allow microphone access to record a parent note.');
  clearVoiceNote(buffers.current);frames.current=0;active.current=true;setRecording(true);await stream.start();timer.current=setTimeout(()=>void run(()=>stopRef.current(false)),60000);
 }
 stopRef.current=async discard=>{
  if(!active.current)return;active.current=false;clearTimeout(timer.current);stream.stop();setRecording(false);
  try{if(!discard){const wav=encodeVoiceNote(buffers.current);await request('/family/voice-note',wav,{'X-Agora-Subject':subject,'X-Agora-Note-Kind':kind});setMessage('Voice note saved.');await load();}}
  finally{clearVoiceNote(buffers.current);frames.current=0;}
 };
 const person=id=>data?.people?.find(p=>p.id===id)?.name||'Family';
 const selectedSource=data?.sources?.find(r=>r.id===selected);
 const owner=data?.people?.find(p=>p.kind==='PARENT');
 useEffect(()=>{setEditText(selectedSource?.text||'');},[selectedSource?.id,selectedSource?.revision]);
 useEffect(()=>{setAnswer(null);},[data?.version]);
 useEffect(()=>{if(!data?.jobs?.some(j=>['PENDING','RUNNING','RETRY'].includes(j.status)))return;const timerId=setTimeout(()=>void run(load),1500);return()=>clearTimeout(timerId);},[data?.jobs]);
 async function exportNotes(){
  if(!await Sharing.isAvailableAsync())throw Error('File sharing is not available on this device.');
  const value=await request('/family/export',{}),file=new File(Paths.cache,`little-agora-context-${Date.now()}.zip`);
  const bytes=Uint8Array.from(atob(value.zip_base64),c=>c.charCodeAt(0));
  try{file.create({overwrite:true});file.write(bytes);await Sharing.shareAsync(file.uri,{mimeType:'application/zip',UTI:'public.zip-archive',dialogTitle:'Export Family Context'});}
  finally{bytes.fill(0);if(file.exists)file.delete();}
 }
 return <ScrollView contentContainerStyle={s.page} keyboardShouldPersistTaps="handled">
 <Text style={s.brand}>Agora</Text><Text style={s.title}>Your conversations, connected.</Text>
 {error?<Text accessibilityRole="alert" style={s.error}>{error}</Text>:null}
 {!data?<Text>Opening your family space…</Text>:!data.consent?<View style={s.panel}>
 <Text>Your name</Text><TextInput accessibilityLabel="Your name" value={parent} onChangeText={setParent} style={s.input}/><Text>Child's name</Text><TextInput accessibilityLabel="Child's name" value={child} onChangeText={setChild} style={s.input}/>
 <Pressable accessibilityRole="checkbox" accessibilityState={{checked:consent}} onPress={()=>setConsent(!consent)}><Text>{consent?'☑':'☐'} Keep transcripts and context from sessions we start to personalize coaching. Delete audio after processing. I can correct or delete records and withdraw permission.</Text></Pressable>
 <Button disabled={busy||!consent||!child.trim()} onPress={()=>run(async()=>{await request('/family/setup',{context_consent_active:true,parent_name:parent,child_name:child});await load();})}>Create family space</Button>
 </View>:<>
 <View style={s.panel}><Text style={s.heading}>Start with an idea</Text><TextInput accessibilityLabel="Conversation topic" style={s.input} placeholder="What makes a rule fair?" value={topic} onChangeText={setTopic} maxLength={500}/>
 <View style={s.row}>{[...data.people.filter(p=>p.kind==='CHILD'),{id:'',name:'Parent only'}].map(p=><Button key={p.id||'parent'} onPress={()=>setSelectedChild(p.id)}>{(selectedChild===p.id?'✓ ':'')+p.name}</Button>)}</View>
 <Button disabled={busy||!topic.trim()} onPress={()=>onConversation({context:true,topic,inputKind:'SYNTHETIC_TEXT',childId:selectedChild,parentOnly:!selectedChild})}>Start text conversation</Button>
 <Button disabled={busy||!topic.trim()} onPress={()=>run(async()=>{const ready=await request('/family/audio-readiness',{});if(!ready.enabled)throw Error(ready.message);onConversation({context:true,topic,inputKind:'ADULT_AUDIO',childId:selectedChild,parentOnly:!selectedChild});})}>Start voice conversation</Button></View>
 <View style={s.panel}><Text style={s.heading}>Something worth remembering</Text><View style={s.row}>{data.people.map(p=><Button key={p.id} onPress={()=>setSubject(p.id)}>{(subject===p.id?'✓ ':'')+p.name}</Button>)}</View>
 <View style={s.row}>{[['PARENT_NOTE','Note'],['GROWTH_OBSERVATION','Something noticed'],['PHILOSOPHY','My approach']].map(([value,label])=><Button key={value} onPress={()=>{setKind(value);if(value==='PHILOSOPHY')setSubject(owner.id);}}>{(kind===value?'✓ ':'')+label}</Button>)}</View>
 <TextInput accessibilityLabel="Family note" style={s.input} multiline value={text} onChangeText={setText} placeholder="What did you notice, or what matters to you?" maxLength={24000}/>
 <Button disabled={busy||!text.trim()} onPress={()=>run(async()=>{await request('/family/note',{text,kind,subject_id:subject,event_id:`note-${Date.now()}-${Math.random()}`});setText('');setMessage('Saved. Connections will appear as context is organized.');await load();})}>Save note</Button>
 <Button disabled={busy} onPress={()=>run(voice)}>{recording?'Finish voice note':'Record a voice note'}</Button>
 {kind==='PHILOSOPHY'&&text.trim()?<Button onPress={()=>onConversation({context:true,parentOnly:true,topic:text.slice(0,500),inputKind:'SYNTHETIC_TEXT'})}>Discuss my approach</Button>:null}
 {message?<Text>{message}</Text>:null}</View>
 <View style={s.panel}><Text style={s.heading}>Find a connection</Text><TextInput accessibilityLabel="Question about family history" style={s.input} value={question} onChangeText={setQuestion} placeholder="When did fairness come up?"/>
 <Button disabled={busy||!question.trim()} onPress={()=>run(async()=>setAnswer(await request('/family/search',{question})))}>Find it</Button>
 {answer?<><Text>{answer.answer||(answer.sources.length?'Original records found. A generated answer is not connected.':'No supporting records found.')}</Text>{answer.sources.map(r=><Pressable key={r.id} onPress={()=>setSelected(r.id)}><Text style={s.link}>{r.text}</Text></Pressable>)}</>:null}</View>
 {selectedSource?<View style={s.panel}><Text style={s.heading}>{person(selectedSource.subject_id)}</Text><Text>{selectedSource.text}</Text>
 {data.claims.filter(c=>c.source_refs.some(r=>r.source_id===selected)&&c.text!==selectedSource.text).map(c=><Text key={c.id}>{c.basis==='INFERRED'?'Tentative: ':''}{c.text}</Text>)}
 {data.links.filter(l=>l.from_id===selected||l.to_id===selected).map(l=>{const other=l.from_id===selected?l.to_id:l.from_id;const entity=data.entities.find(e=>e.id===other);const original=data.sources.find(r=>r.id===other);return original?<Pressable key={l.id} onPress={()=>setSelected(other)}><Text style={s.link}>{original.text}</Text></Pressable>:entity?<Text key={l.id}>Related idea: {entity.name}</Text>:null;})}
 <TextInput accessibilityLabel="Correct original record" value={editText} onChangeText={setEditText} multiline style={s.input}/>
 <Button disabled={busy||!editText.trim()||editText===selectedSource.text} onPress={()=>run(async()=>{await request('/family/note',{record_id:selectedSource.id,revision:selectedSource.revision,text:editText});await load();})}>Save correction</Button>
 <Button onPress={()=>onConversation({context:true,topic:selectedSource.text.slice(0,500),fromSourceId:selectedSource.id,inputKind:'SYNTHETIC_TEXT',childId:data.people.find(p=>p.id===selectedSource.subject_id&&p.kind==='CHILD')?.id})}>Explore this again</Button>
 <Button disabled={busy} onPress={()=>Alert.alert('Delete this record?','Its derived connections will also be removed.',[{text:'Cancel',style:'cancel'},{text:'Delete',style:'destructive',onPress:()=>run(async()=>{await request('/family/delete',{record_id:selectedSource.id,revision:selectedSource.revision});setSelected(null);await load();})}])}>Delete record</Button></View>:null}
 <Text style={s.heading}>Family history</Text><Text>{data.jobs.some(j=>j.status==='NOT_CONFIGURED')?'Your records are saved. Automatic organization is not connected.':'Original words and connected context.'}</Text>
 {!data.sources.length?<Text>Your history starts with a conversation or a note.</Text>:data.sources.map(r=>{
  const observedDate=r.data?.date_unknown?'Date not supplied':
    r.data?.source_date?.slice(0,10)||new Date(r.occurred_at).toLocaleDateString();
  return <Pressable key={r.id} style={s.panel} onPress={()=>setSelected(r.id)}><Text style={s.caption}>{person(r.subject_id)} · {observedDate}</Text><Text>{r.text}</Text></Pressable>;
 })}
 <Button disabled={busy} onPress={()=>run(load)}>Refresh history</Button>
 {data.next_cursor?<Button disabled={busy} onPress={()=>run(async()=>{const older=await request('/family/library',{cursor:data.next_cursor});setData({...data,sources:[...data.sources,...older.sources],next_cursor:older.next_cursor});})}>Load older records</Button>:null}
 <Button disabled={busy} onPress={()=>run(exportNotes)}>Export for Obsidian</Button>
 <Button disabled={busy} onPress={()=>Alert.alert('Delete family history?','Storage permission will be withdrawn and your service records deleted.',[{text:'Cancel',style:'cancel'},{text:'Withdraw and delete',style:'destructive',onPress:()=>run(async()=>{if(recording)await stopRef.current(true);await request('/family/setup',{context_consent_active:false});setSelected(null);setAnswer(null);setSubject(null);setSelectedChild(null);await load();})}])}>Withdraw storage permission and delete service records</Button>
 <Text style={s.caption}>Parent owns the screen. Child owns the thinking.</Text>
 </>}
 </ScrollView>;
}
const s=StyleSheet.create({page:{padding:22,paddingBottom:50,gap:16,backgroundColor:'#faf8f2'},brand:{fontSize:20,fontWeight:'700',color:'#294d38'},title:{fontSize:30,fontWeight:'600',color:'#213b2d'},heading:{fontSize:19,fontWeight:'600'},panel:{padding:18,gap:12,backgroundColor:'#fffefb',borderWidth:1,borderColor:'#e1e5da',borderRadius:12},row:{flexDirection:'row',flexWrap:'wrap',gap:8},input:{borderWidth:1,borderColor:'#b8c5b7',borderRadius:8,padding:12,minHeight:48},button:{backgroundColor:'#294d38',padding:12,borderRadius:8,minHeight:44},buttonText:{color:'white',fontWeight:'600'},caption:{fontSize:12,color:'#667761'},error:{color:'#8a3d32'},link:{color:'#294d38',textDecorationLine:'underline',padding:8}});
