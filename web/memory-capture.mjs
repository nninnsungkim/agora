import {ui} from './pilot-text.mjs';
import {BrowserMicrophone, voiceWav} from './library-audio.js';
import {preparePhoto} from './material-photo.mjs';

export function setupMemoryCapture({api,getSession,getReview,onHomeSave}){
  const $=id=>document.getElementById(id);
  let capture=null, photoMode=false, homeVersion=0, starTarget=null, starred='';
  const save=$('save-memory-input'), pick=$('memory-inbox-child'), inbox=$('memory-inbox-text');
  const closing=$('closing-text'), star=$('star-child-turn');
  function message(error){
    const label={
      MEMORY_EVIDENCE_UNAVAILABLE:'That line changed, or we couldn’t tell who said it.',
      REVIEW_UNAVAILABLE:'The conversation changed. Open the review again.',
      PHOTO_RECOGNITION_UNAVAILABLE:'We couldn’t read the photo. You can write a description instead.',
      INVALID_NOTEBOOK_TEXT:'Write a line of up to 500 characters.',
      SESSION_NOT_FOUND:'This conversation has closed.',
      PERSON_NOT_IN_FAMILY:'Choose a child from this family.',
      SOURCE_NOT_FOUND:'That line has been removed.'
    }[error.message]||error.message;
    return ui(label);
  }
  function task(button,status,action){
    button.onclick=async()=>{
      if(button.disabled)return;
      button.disabled=true;
      try{await action();}catch(error){status.textContent=message(error);}
      finally{button.disabled=false;}
    };
  }
  function resetHome(){
    ++homeVersion;
    photoMode=false;inbox.value='';$('memory-photo').value='';
    $('memory-inbox-status').textContent='';save.textContent=ui('Save question');
  }
  async function abandon(){
    const item=capture;
    capture=null;
    if(!item)return;
    clearTimeout(item.timer);
    try{await item.mic.stop();}
    finally{for(const bytes of item.chunks)new Uint8Array(bytes).fill(0);
      item.button.textContent=ui(item.label);}
  }
  function recorder(button,input,status,label,kind,childId,seconds){
    task(button,status,async()=>{
      const child=childId();
      if(!child||getSession())return;
      if(capture){
        const item=capture;
        if(item.button!==button)return;
        clearTimeout(item.timer);
        try{
          await item.mic.stop();
          if(capture!==item)return;
          const audio=voiceWav(item.chunks,item.frames);
          const result=await api('/family/voice-note',audio,{'X-Agora-Subject':child,'X-Agora-Note-Kind':kind});
          if(capture!==item||child!==childId())return;
          input.value=result.text;
          status.textContent=ui(result.text?'Check the words, then save.':'No clear words came through.');
        }finally{if(capture===item)capture=null;button.textContent=ui(label);}
        return;
      }
      const ready=await api('/family/audio-readiness',{verify:true});
      if(!ready.enabled)throw Error(ready.message);
      const item={button,chunks:[],frames:0,label};
      item.mic=new BrowserMicrophone(({data})=>{
        if(capture!==item)return;
        const frames=Math.min(data.byteLength/2,seconds*16000-item.frames);
        if(frames>0){item.chunks.push(frames*2===data.byteLength?data:data.slice(0,frames*2));item.frames+=frames;}
      });
      capture=item;
      try{
        await item.mic.start();
        if(capture!==item){await item.mic.stop();return;}
        button.textContent=ui('Finish recording');
        item.timer=setTimeout(()=>button.click(),seconds*1000);
      }catch(error){if(capture===item)await abandon();throw error;}
    });
  }
  recorder($('question-mic'),inbox,$('memory-inbox-status'),'Say the question','OPEN_QUESTION',()=>pick.value,30);
  recorder($('closing-mic'),closing,$('closing-status'),'Record up to 10 seconds','CHILD_REFLECTION',()=>getReview()?.session.child_id,10);
  pick.onchange=()=>{void abandon();resetHome();};
  $('memory-photo').onchange=async()=>{
    const version=++homeVersion,file=$('memory-photo').files[0],child=pick.value;
    if(!file||!child)return;
    save.disabled=true;
    const status=$('memory-inbox-status');
    status.textContent=ui('Reading the photo…');
    try{
      const photo=await preparePhoto(file,document);
      const result=await api('/family/memory/photo',{child_id:child,photo});
      if(homeVersion!==version)return;
      photoMode=true;inbox.value=result.text;
      save.textContent=ui('Save description');
      status.textContent=ui('Check the description, then save.');
    }catch(error){if(homeVersion===version)status.textContent=message(error);}
    finally{save.disabled=false;$('memory-photo').value='';}
  };
  task(save,$('memory-inbox-status'),async()=>{
    if(!inbox.value.trim()){inbox.focus();return;}
    const version=homeVersion;
    await api('/family/memory/save',{mode:'add',child_id:pick.value,kind:photoMode?'EXPERIENCE':'OPEN_QUESTION',
      text:inbox.value.trim(),event_id:crypto.randomUUID()});
    if(version!==homeVersion)return;
    resetHome();$('memory-inbox-status').textContent=ui('Saved in the notebook.');
    await onHomeSave();
  });
  task($('save-closing'),$('closing-status'),async()=>{
    const review=getReview();
    if(!review||!closing.value.trim()){closing.focus();return;}
    await api('/family/memory/review',{action:'closing_line',session_id:review.session.session_id,
      text:closing.value.trim(),event_id:crypto.randomUUID()});
    if(getReview()!==review)return;
    closing.value='';$('closing-status').textContent=ui('Saved in the notebook.');
  });
  task(star,$('star-status'),async()=>{
    const current=getSession(),turn=starTarget;
    if(!turn||!current)return;
    await api('/family/memory/highlight',{session_id:current.session_id,turn_id:turn.turn_id,
      transcript_version:turn.transcript_version});
    if(getSession()!==current||starTarget?.turn_id!==turn.turn_id)return;
    starred=turn.turn_id+':'+turn.transcript_version;star.textContent=ui('★ Thought saved');
  });
  window.addEventListener('pagehide',()=>void abandon());
  return {
    home(family){
      const kids=(family.people||[]).filter(p=>p.kind==='CHILD'),old=pick.value;
      pick.replaceChildren(...kids.map(p=>new Option(p.name,p.id)));
      if(kids.some(p=>p.id===old))pick.value=old;
      else {resetHome();if(family.companion_child_id)pick.value=family.companion_child_id;}
      pick.closest('label').hidden=kids.length<2;
      const record=family.voice_note_available;
      $('question-mic').hidden=!record;$('closing-mic').hidden=!record;
      $('memory-inbox').hidden=!family.consent||!kids.length;
    },
    leave(view){if(view!=='companion'&&capture?.button===$('question-mic'))void abandon();
      if(view!=='conversation'&&capture?.button===$('closing-mic'))void abandon();},
    close(){if(capture?.button===$('closing-mic'))void abandon();closing.value='';$('closing-status').textContent='';},
    review(current){closing.value='';$('closing-status').textContent='';
      $('closing-line').open=false;$('closing-line').hidden=!current.context_consent_active||!current.child_id;},
    live(turns){
      const current=getSession();
      const last=turns.filter(t=>t.speaker==='CHILD'&&['FINAL','CORRECTED'].includes(t.transcript_status)).at(-1);
      starTarget=last;
      star.hidden=!current?.context_consent_active||!last;
      if(last){star.title=last.text+'\n'+ui('You can also say “Remember that.”');
        star.textContent=ui(starred===last.turn_id+':'+last.transcript_version?'★ Thought saved':'☆ Keep this thought');}
    },
    addDecision(section,key,point,review){
      const actions=document.createElement('div'),status=document.createElement('p');
      actions.className='actions';status.setAttribute('role','status');
      const edit=document.createElement('textarea');
      edit.hidden=true;edit.maxLength=500;edit.value=point.message;
      edit.setAttribute('aria-label',ui('Your wording'));
      for(const [action,label] of [['confirm','That fits'],['dismiss','Leave this out'],['edit','Change wording']]){
        const button=document.createElement('button');
        button.type='button';button.className='secondary';button.textContent=ui(label);
        task(button,status,async()=>{
          if(action==='edit'&&edit.hidden){edit.hidden=false;button.textContent=ui('Save wording');edit.focus();return;}
          if(action==='edit'&&!edit.value.trim()){edit.focus();return;}
          await api('/family/memory/review',{action,section:key,session_id:review.session.session_id,
            ...(action==='edit'?{text:edit.value.trim()}:{}),event_id:crypto.randomUUID()});
          if(getReview()!==review)return;
          if(action==='dismiss'){section.remove();return;}
          if(action==='edit')section.querySelector('p').textContent=edit.value.trim();
          edit.remove();actions.remove();status.textContent=ui('Saved with this conversation.');
        });
        actions.append(button);
      }
      section.append(edit,actions,status);
    }
  };
}
