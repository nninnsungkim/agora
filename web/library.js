import { LiveAudioCapture } from '/live.mjs';
import { BrowserMicrophone, ConversationWakeLock, requireMicrophoneOrigin, voiceWav } from '/library-audio.js';
import { readableTranscript, transcriptParts } from '/transcript-text.mjs';
import { mountConundrums, renderSessionGuide, recheckPlanOnReturn } from '/conundrums.js';
import { foregroundPaintQueue, observeServerClock, paintMeasurement, guidanceVisibility, timingText, transcriptionMeasurements } from '/coaching-timing.mjs';
import { inquiryCards, renderInquiryTracks, renderTalkingPoint, renderTalkingPointStack, repeatsOpening, updateTalkingPointContext, visibleStackItems, waitsForReader } from '/talking-point.mjs';
import { liveCoachContext } from '/live-coach-context.mjs';
import { ui, isKorean } from './pilot-text.mjs';
import { setupNotebook } from './child-notebook.mjs';
import { setupMemoryCapture } from './memory-capture.mjs';

const $=id=>document.getElementById(id);
const familyMemory=setupMemoryCapture({api, getSession:()=>session, getReview:()=>finishedReview,
  onHomeSave:()=>run(load)});
const screenWakeLock = new ConversationWakeLock(unavailable => {
  const note = $('wake-lock-note');
  if (!note) return;
  setText(note, unavailable ? ui('Your screen may turn off. Check your computer’s sleep settings for a longer conversation.') : '');
  note.hidden = !unavailable;
});
const entry=new URLSearchParams(location.search);
const experience=entry.get('experience')==='1';
const companionEntry=entry.get('companion')==='1';
const friendPilot=companionEntry&&entry.get('pilot')==='1';
const publicBeta=companionEntry&&entry.get('beta')==='1';
const hostedPilot=friendPilot||publicBeta;
let accountDevice;
$('beta-browser-support').hidden=!hostedPilot;
$('beta-recording-tip').hidden=!hostedPilot;
// Capture authored UI labels before any family content or transcript is rendered.
const pilotLabels=[];
if(companionEntry){
 for(const zone of document.querySelectorAll('main > header, #connect, #onboarding, #workspace nav, #history, #note, #recording-form, #family-recording-settings, #child-notebook, #memory-inbox, #live, #session-review, #workspace footer')){
   const walker=document.createTreeWalker(zone,NodeFilter.SHOW_TEXT);
   while(walker.nextNode()){
     const node=walker.currentNode, copy=node.data.trim();
     if(copy && (ui(copy,'ko')!==copy || ui(copy,'en')!==copy)){
       const original=node.data;
       pilotLabels.push(lang=>{node.data=original.replace(copy,ui(copy,lang));});
     }
   }
   for(const attr of ['aria-label','placeholder']){
     for(const node of [zone,...zone.querySelectorAll('['+attr+']')]){
       const copy=node.getAttribute(attr);
       if(copy && (ui(copy,'ko')!==copy || ui(copy,'en')!==copy))pilotLabels.push(lang=>node.setAttribute(attr,ui(copy,lang)));
     }
   }
 }
 for(const update of pilotLabels)update(document.documentElement.lang);
}
function showFamilyLanguage(value){
 const lang=value==='ko'?'ko':'en';
 if(document.documentElement.lang!==lang){
   document.documentElement.lang=lang;
   for(const update of pilotLabels)update(lang);
   const parentName=$('parent-name');
   if(!parentName.dataset.edited)parentName.value=ui('Parent',lang);
 }
 $('family-language').value=lang;
 $('parent-account').textContent=lang==='ko'?'부모 계정':'Parent account';
 $('parent-account').href=lang==='ko'?'/account#ko':'/account';
}
$('parent-name').addEventListener('input',()=>{$('parent-name').dataset.edited='true';});
$('family-language').onchange=()=>run(async()=>{
 const picker=$('family-language'), previous=library?.language||'en';
 picker.disabled=true;
 try{
   const saved=await api('/family/language',{language:picker.value});
   companionApp?.carryFeedToLanguage?.(saved.language);
   showFamilyLanguage(saved.language);
   if(library?.consent && history.state?.agoraKey && companionEntry){location.reload();return;}
   companionApp?.dispose();companionApp=null;library=null;
   await load();
 }catch(error){showFamilyLanguage(previous);throw error;}
 finally{picker.disabled=false;}
});
const leftRecordingKey='agora.paused-recording.'+(companionEntry?'companion':'library');
if(companionEntry){
 document.body.classList.add('companion-app');
 const style=document.createElement('link');style.rel='stylesheet';style.href='/companion.css';document.head.append(style);
}
if(experience){
 document.body.classList.add('experience');
 const style=document.createElement('link');style.rel='stylesheet';style.href='/experience.css';document.head.append(style);
}
let key='',library=null,session=null,selected=null,paused=false,poll=null,libraryPoll=null,requestNumber=0,lastGuidance=null,mic=null,capture=null,noteChunks=[],noteFrames=0,noteTimer=null,lastNote=null,sessionEpoch=0;
let inquiryRequest=0;
let viewRequest=0;
const cardPaints=foregroundPaintQueue(window);
const transcriptRows=new Map();
let comparisonResult=null;
let finishedReview=null;
let companionApp=null, companionMount=null, companionModule=null;
let familyOnboarding=null;
let companionRecording=null;
const recordingFormHome=$('recording-form').parentElement;
let transcriptionOnlyOffered=false;
let liveCoachModule=null, liveWorkspace=null;
let preparationPoll=null;
const recordingPlanAccess=recheckPlanOnReturn(document,{
 active:()=>!!companionRecording&&!session&&!$('recording-form').hidden,
 cover(hidden){
   const form=$('recording-form');
   form.inert=hidden;form.style.visibility=hidden?'hidden':'';
 },
 async verify(){
   if(!companionRecording||session)return;
   const preview=companionRecording;
   if(preview.project){
     const current=await api('/recording/prepare',preview.selection);
     if(companionRecording===preview&&current.starter_id!==preview.starter_id){
       throw Error(ui('This project changed. Open it again to start a conversation.'));
     }
   }else await api('/family/plans/preview',preview.selection);
 },
 unavailable(error){
   if(!companionRecording||session)return;
   returnToCompanion();
   $('error').textContent=error.message;$('error').hidden=false;
 },
});
const recordingRoutes=new Set(['/start','/family/audio-readiness','/family/coaching-readiness',
 '/family/recording-readiness',
 '/preparation/status',
 '/control','/session/view','/session/chat','/session/review','/session/review/plan',
 '/recording/export','/guidance/rendered','/correct','/speakers/assign']);
const comparisonVersions={};
function el(tag,text='',className=''){const node=document.createElement(tag);node.textContent=text;node.className=className;return node;}
function setText(node,text){if(node.textContent!==text)node.textContent=text;}
async function api(path,payload={},headers={},options={}){
  const binary=payload instanceof ArrayBuffer;
  if(companionRecording&&(recordingRoutes.has(path)||path.startsWith('/stream/')))path='/recording'+path;
  try {
    const access=hostedPilot?{}:{'X-Agora-Key':key};
    const response=await fetch(path,{method:'POST',headers:{...access,'Content-Type':binary?'audio/wav':'application/json',...headers},body:binary?payload:JSON.stringify(payload),signal:options.signal,keepalive:options.keepalive});
    const value=await response.json();
    if(!response.ok){
      if(publicBeta&&(value.code==='ACCOUNT_REQUIRED'||(accountDevice&&response.status===401))){
        location.replace($('parent-account').getAttribute('href'));
      }
      throw Object.assign(Error(value.error||'Please try again.'),{status:response.status});
    }
    return value;
  }finally{if(binary)new Uint8Array(payload).fill(0);}
}
async function run(fn){$('error').hidden=true;try{await fn();}catch(e){$('error').textContent=ui(e.message);$('error').hidden=false;if(companionRecording)$('error').focus();}}
const conundrums=mountConundrums($('conundrum-picker'),{api,visibleCount:experience?3:6,
 getChildId:()=>library?.consent&&!library.recording_test?$('session-child').value:null,
 onBusy:busy=>{$('start-recording').disabled=busy;},onSelect:brief=>{
  delete $('start-form').dataset.project;delete $('start-form').dataset.source;
  $('topic').value=brief?(brief.parent_request||(brief.question?brief.title+': '+brief.question:brief.title)):'';
  if(experience&&library?.recording_test){
    $('recording-form').hidden=!brief;
    $('own-conversation').hidden=!!brief;
    $('experience-step').textContent=brief?'READY WHEN YOU ARE':'YOUR CONVERSATION';
    if(!brief)conundrums.open();
  }
}});
$('own-conversation').onclick=()=>{
 $('recording-form').hidden=false;
 $('own-conversation').hidden=true;
 $('experience-step').textContent='READY WHEN YOU ARE';
};
$('topic').oninput=()=>{const text=$('topic').value;conundrums.clear();$('topic').value=text;};
function refreshStartingPoints(){
 if(companionRecording)return;
 if(library?.speech?.comparison||!(library?.consent||library?.recording_test))return;
 const parentOnly=!library.recording_test&&!$('session-child').value;
 $('conundrum-picker').hidden=parentOnly;
 if(parentOnly)return;
 if(companionEntry&&library.companion_pilot)void conundrums.load();
 void conundrums.refresh(library.version??0);
}
function show(view){
 familyMemory.leave(view);
 if(['history','note','projects'].includes(view)&&!$('companion').hidden)companionApp?.leavePlan?.();
 for(const name of ['history','note','conversation','companion','projects'])$(name).hidden=name!==view;
 document.body.classList.toggle('companion-open',view==='companion');
 document.querySelectorAll('[data-view]').forEach(button=>{
   if(button.dataset.view==='conversation'&&companionEntry&&library?.companion_pilot){
     button.textContent=ui(session||companionRecording||finishedReview?'Return to the conversation':'Plan a session');
   }
   const active=button.dataset.view===view;
   button.classList.toggle('selected',active);
   if(active)button.setAttribute('aria-current','page');else button.removeAttribute('aria-current');
 });
 if(view==='conversation'&&!$('conversation-setup').hidden)refreshStartingPoints();
 if(view==='history'&&companionEntry&&library?.companion_pilot&&library.consent)void run(renderLoadedHistory);
 if(view==='companion')void run(showCompanion);
 if(view==='projects')void run(showProjects);
}
let projectsApp, requestedProject;
async function showProjects(){
 const {mountProjects}=await loadCompanionModule();
 if(!library?.consent||!library.projects_available||$('projects').hidden)return;
 projectsApp??=mountProjects($('projects'),api,prepareProjectRecording);
 const preferred=requestedProject;
 requestedProject=null;
 await projectsApp.show(library.people,library.project_directions_available,preferred,
   library.family_voice&&library.companion_recording);
}
function loadCompanionModule(){
 companionModule??=import('/companion.js').catch(error=>{companionModule=null;throw error;});
 return companionModule;
}
async function showFamilyOnboarding(){
 const {mountFamilyOnboarding}=await loadCompanionModule();
 if(!library||library.consent)return;
 familyOnboarding??=mountFamilyOnboarding($('onboarding-flow'),async payload=>{
   const language=$('family-language');
   language.disabled=true;
   const desktop=library.workbench&&!accountDevice;
   try{
     await api('/family/setup',payload);
     await load();
     if(desktop)await run(openWorkbenchNotes);
   }
   finally{language.disabled=false;}
 });
 familyOnboarding.render(library.language,hostedPilot,library.uses_recording_preferences,library.workbench,!!accountDevice);
}
function loadLiveCoach(){
 if(!liveCoachModule){
   if(!document.querySelector('link[href="/live-coach.css"]')){
     const css=document.createElement('link');
     css.rel='preload';css.as='style';css.href='/live-coach.css';document.head.append(css);
   }
   liveCoachModule=import('/live-coach.js').catch(error=>{liveCoachModule=null;throw error;});
 }
 return liveCoachModule;
}
function closeLiveWorkspace(){
 liveWorkspace?.destroy();
 liveWorkspace=null;
 $('live-coach-root').hidden=true;
 document.body.classList.remove('landscape-coach','guided-conversation');
}
function rememberLeftRecording(current){
 // Store only the live server handle and UI switches. Recover conversation
 // content from the authorized server; never cache audio, text or the key.
 const marker={id:current.session_id,routed:!!companionRecording,mode:current.stt_mode,
   review:!!current.session_review_available,recordedMs:current.recordedMs+
     (current.recordingStartedAt===null?0:performance.now()-current.recordingStartedAt),
   stopped:!!current.recordingStopped,workspace:!!liveWorkspace};
 try{localStorage.setItem(leftRecordingKey,JSON.stringify(marker));}catch{}
}
function forgetLeftRecording(id){
 try{
   const marker=JSON.parse(localStorage.getItem(leftRecordingKey));
   if(marker?.id===id)localStorage.removeItem(leftRecordingKey);
 }catch{}
}
async function restoreLeftRecording(){
 if(session||companionRecording||document.hidden)return false;
 let marker;
 try{marker=JSON.parse(localStorage.getItem(leftRecordingKey));}catch{return false;}
 if(!marker?.id)return false;
 const prefix=marker.routed?'/recording':'';
 let view;
 try{
   await api(prefix+'/control',{session_id:marker.id,action:'pause'});
   view=await api(prefix+'/session/view',{session_id:marker.id,include_turns:true});
 }catch(error){
   if(!error.message.includes('This session has ended'))throw error;
   forgetLeftRecording(marker.id);return false;
 }
 const coachUI=marker.workspace?await loadLiveCoach():null;
 if(session)return session.session_id===marker.id;
 if(marker.routed){
   companionRecording={recording_library:library};
   document.body.classList.add('companion-recording');
 }
 show('conversation');
 const recovered=openSession({...view,topic:ui('Your conversation'),stt_mode:marker.mode,
   input_kind:'ADULT_AUDIO',session_review_available:marker.review},{liveRecording:true,
   guidedPilot:library.guided_pilot===true,coachUI,parentOnly:false,inputKind:'ADULT_AUDIO',resuming:true});
 recovered.recordedMs=marker.recordedMs||0;
 if(marker.stopped){
   recovered.recordingStopped=true;
   $('pause').hidden=true;
   $('end').textContent=ui('End conversation');
   $('recording-export').hidden=!!view.comparison;
 }
 renderRecordingStatus(recovered);
 forgetLeftRecording(marker.id);
 return true;
}
async function showCompanion(){
 if(!library?.companion_pilot)return;
 if(companionApp){await companionApp.refresh?.();return;}
 companionMount??=mountCompanionWithInbox().finally(()=>{companionMount=null;});
 await companionMount;
}
async function mountCompanionWithInbox(){
 const [{mountCompanion},initialInbox]=await Promise.all([
   loadCompanionModule(),api('/companion/inbox').then(value=>({value}),error=>({error}))
 ]);
 if(!library?.companion_pilot||!library.consent||$('companion').hidden)return;
 companionApp=mountCompanion($('companion-root'),{api,initialInbox,
   onProject:library.project_challenges_available ? (childId,projectId)=>{
     requestedProject={childId,projectId};show('projects');
   } : null,
   onStart:async(choice,childId)=>{
   if(session)throw Error('End the current conversation first.');
   if(library.companion_recording){
     return prepareCompanionRecording(choice,childId);
   }
   prepareConversation(childId,'');
   try{
     await start(false,'SYNTHETIC_TEXT',{id:choice.id});
     $('session-starting-point').open=!liveWorkspace;
     $('turn-text').focus();
   }catch(error){show('companion');throw error;}
 }});
}
function renderRecordingPreferences(){
 const panel=$('family-recording-settings');
 panel.hidden=!(library?.consent&&library.uses_recording_preferences);
 if(panel.hidden)return;
 const choices=library.recording_preferences;
 const signature=JSON.stringify(choices);
 if(panel.dataset.choices===signature)return;
 panel.dataset.choices=signature;
 $('family-recording-coach').checked=choices?.coaching??true;
 $('family-recording-review').checked=choices?.review??true;
}
async function saveRecordingChoices(choices){
 const {recording_preferences}=await api('/family/recording-preferences',choices);
 library.recording_preferences=recording_preferences;
 if(companionRecording){
   const current=companionRecording.recording_library;
   current.recording_preferences=recording_preferences;
   configureRecordingControls(current);
 }
 renderRecordingPreferences();
}
$('family-recording-form').onsubmit=event=>{
 event.preventDefault();
 void run(async()=>{
   const button=event.submitter||$('family-recording-form').querySelector('button');
   button.disabled=true;
   setText($('family-recording-status'),'');
   try{
     await saveRecordingChoices({coaching:$('family-recording-coach').checked,review:$('family-recording-review').checked});
     setText($('family-recording-status'),ui('Recording settings saved.'));
   }finally{button.disabled=false;}
 });
};
for(const [id,enabled] of [['enable-recording-features',true],['recording-only-default',false]]){
 $(id).onclick=()=>run(async()=>{
   const buttons=$('choose-recording-settings').querySelectorAll('button');
   if($(id).disabled)return;
   for(const button of buttons)button.disabled=true;
   try{await saveRecordingChoices({coaching:enabled,review:enabled});$('recording-assent').focus();}
   finally{for(const button of buttons)button.disabled=false;}
 });
}
function configureRecordingControls(recordingLibrary){
 const managed=recordingLibrary.uses_recording_preferences===true;
 const choices=recordingLibrary.recording_preferences;
 const needsChoice=managed&&!choices;
 $('choose-recording-settings').hidden=!needsChoice;
 $('recording-assent-option').hidden=needsChoice;
 $('start-recording').hidden=needsChoice;
 if(managed){
   $('recording-coach').checked=choices?.coaching===true&&recordingLibrary.coach_available;
   $('recording-review').checked=choices?.review===true&&recordingLibrary.session_review_available;
 }
 setTranscriptionOnlyOffer(false);
 setText($('recording-primer-end'),ui(managed?'Tap End conversation when you’re done. When review is on, Agora prepares it after you finish.':
   'Tap End conversation when you’re done. If you turn on the review below, Agora prepares it after you finish.'));
 let sawFirstRecording=false;
 try{sawFirstRecording=localStorage.getItem('agora.first-recording')==='started';}catch{}
 $('first-recording-preview').hidden=!recordingLibrary.family_voice||sawFirstRecording;
 const updateKnowledgeOption=()=>{
   const enabled=recordingLibrary.knowledge_lookup_available===true&&recordingLibrary.coach_available&&$('recording-coach').checked;
   $('recording-knowledge-option').hidden=!enabled;
   $('recording-knowledge').disabled=!enabled;
   if(!enabled)$('recording-knowledge').checked=false;
 };
 $('recording-coach').onchange=()=>{setTranscriptionOnlyOffer(false);updateKnowledgeOption();};
 $('recording-review').onchange=()=>setTranscriptionOnlyOffer(false);
 updateKnowledgeOption();
 $('recording-coach-option').hidden=managed||!recordingLibrary.coach_available;
 $('coaching-connection').hidden=!recordingLibrary.coach_available;
 $('recording-review-option').hidden=managed||!recordingLibrary.session_review_available;
 $('guided-pilot-note').hidden=!(recordingLibrary.guided_pilot&&recordingLibrary.session_review_available);
 const comparing=recordingLibrary.speech?.comparison===true;
 const soniox=recordingLibrary.speech?.provider==='SONIOX_STT_LIVE_SERVICE';
 const cloud=soniox||comparing||recordingLibrary.speech?.provider==='XAI_STT_LIVE_SERVICE';
 $('recording-provider').textContent=recordingLibrary.family_voice?ui('Speak in English. Transcripts are saved to your family history and used for future questions and coaching under your storage permission. Audio is processed by Soniox and is not saved. You can correct or delete the text.'):soniox?ui('Speak in English. Soniox processes the audio without storing it. This practice transcript stays in memory until you start another conversation or close the app server.'):cloud?'Speak in English. Audio goes to xAI after the zero-retention check.':'Speak in English. Audio is transcribed on this PC and discarded.';
 $('recording-assent-text').textContent=managed?ui('Everyone taking part is ready to record.'):
   recordingLibrary.family_voice?ui('Everyone taking part, including the child, agrees to this session being transcribed by Soniox and kept in our family history.'):cloud?ui(`All participants are adults and agree to live transcription by ${soniox?'Soniox':'xAI'}.`):'All participants are adults and agree to live transcription.';
 return comparing;
}
async function prepareCompanionRecording(choice,childId){
 void loadLiveCoach().catch(()=>{});
 const selection={starter:{id:choice.id},child_id:childId};
 const prepared=await api('/recording/prepare',selection);
 const preview={...prepared,selection,choice};
 if(prepared.recording_library.inline_recording_setup)return {mount:slot=>mountRecordingSetup(slot,preview),
   canCancel:()=>!preview.starting};
 showStandaloneRecording(preview);
}
async function prepareProjectRecording(project){
 if(session||finishedReview)throw Error(ui('Finish the current conversation first.'));
 void loadLiveCoach().catch(()=>{});
 const {id,child_id}=project;
 const selection={project_id:id,child_id};
 const prepared=await api('/recording/prepare',selection);
 if(!$('projects').hidden)showStandaloneRecording({...prepared,selection,project:{id,child_id}});
}
function showStandaloneRecording(preview){
 const {session_brief:brief,recording_library:recordingLibrary,choice,project}=preview;
 companionRecording=preview;
 $('recording-form').reset();
 $('recording-extras').open=true;
 $('recording-settings').open=false;
 $('coaching-connection-status').textContent='';
 configureRecordingControls(recordingLibrary);
 $('setup-heading').hidden=true;
 $('companion-recording-controls').hidden=false;
 $('companion-recording-title').textContent=brief.title;
 $('companion-plan-version').textContent=choice?.plan_id?(isKorean()?'저장한 버전 ':'Saved version ')+choice.version:'';
 setText($('back-to-companion'),ui(project?'Back to project':'Back to ideas'));
 $('review-recording-plan').hidden=!!project;
 const share=$('recording-coach-option').querySelector('small');
 setText(share,ui(project?'Everyone agrees to send the current project notes and transcript to OpenAI for coaching.':
   'Everyone agrees to send the topic and transcript to OpenAI for coaching.'));
 renderPreviewOpening(preview.opening_guide);
 if(!project)watchPreparation(preview);
 const guide=$('companion-recording-guide');
 guide.replaceChildren();
 if(brief.session_guide)renderSessionGuide(guide,brief,false);
 if(brief.prepared_investigations?.length){
   const followUps=el('details');
   const moves=el('ul');
   moves.append(...brief.prepared_investigations.map(option=>el('li',option.move)));
   followUps.append(el('summary',ui('Possible follow-ups')),moves);
   guide.append(followUps);
 }
 $('companion-recording-starting-point').hidden=false;
 $('recording-form').hidden=false;
 $('start-form').hidden=true;
 $('session-participants').hidden=true;
 $('conundrum-picker').hidden=true;
 document.body.classList.add('companion-recording');
 show('conversation');
 $('companion-recording-title').focus({preventScroll:true});
}
function mountRecordingSetup(slot,preview){
 const form=$('recording-form');
 companionRecording=preview;
 form.reset();
 $('recording-extras').open=false;
 $('recording-settings').open=true;
 $('coaching-connection-status').textContent='';
 configureRecordingControls(preview.recording_library);
 setText($('recording-coach-option').querySelector('small'),ui('Everyone agrees to send the topic and transcript to OpenAI for coaching.'));
 $('guided-pilot-note').hidden=true;
 $('companion-recording-starting-point').hidden=true;
 $('companion-recording-controls').hidden=false;
 form.hidden=false;
 slot.append(form);
 document.body.classList.add('companion-recording');
 requestAnimationFrame(()=>{
   if(companionRecording===preview&&form.parentElement===slot){
     ($('choose-recording-settings').hidden?$('recording-assent'):$('enable-recording-features')).focus();
   }
 });
 const config=preview.recording_library;
 const checkCoach=config.uses_recording_preferences?$('recording-coach').checked||$('recording-review').checked:
   config.coach_available===true;
 void recordingReadiness(preview,{checkCoach}).catch(()=>{});
 return ()=>{
   recordingFormHome.append(form);
   form.hidden=true;
   if(companionRecording===preview&&!session){
     recordingPlanAccess.reset();
     companionRecording=null;
     document.body.classList.remove('companion-recording');
   }
 };
}
function renderPreviewOpening(guide){
 $('companion-opening-guide').hidden=!guide?.opening;
 setText($('companion-recording-opening'),guide?.opening||'');
 const extra=$('companion-recording-follow-up');
 extra.hidden=!guide?.follow_up;
 setText(extra.querySelector('p'),guide?.follow_up||'');
}
function watchPreparation(preview){
 clearTimeout(preparationPoll);
 const showStatus=value=>{
  const pending=['QUEUED','PREPARING'].includes(value?.status);
  const failed=['ERROR','BUDGET_EXHAUSTED','DISCARDED'].includes(value?.status);
  setText($('preparation-status'),pending?ui('Preparing follow-up questions. You can start now.'):failed?ui('Follow-up questions are unavailable. You can start with the opening.'):'');
  $('preparation-status').hidden=!(pending||failed);
  return pending;
 };
 const check=async()=>{
  if(companionRecording!==preview||session)return;
  try{
   const status=await api('/preparation/status',{starter_id:preview.starter_id});
   if(companionRecording!==preview||session)return;
   if(Object.hasOwn(status,'opening_guide'))renderPreviewOpening(status.opening_guide);
   if(showStatus(status))preparationPoll=setTimeout(check,700);
  }catch{if(companionRecording===preview)showStatus({status:'ERROR'});}
 };
 if(showStatus(preview.preparation))preparationPoll=setTimeout(check,700);
}
function returnToCompanion({toProject=true}={}){
 const project=toProject&&companionRecording?.project;
 if($('recording-form').parentElement!==recordingFormHome)companionApp?.leavePlan?.();
 recordingPlanAccess.reset();
 clearTimeout(preparationPoll);$('preparation-status').hidden=true;
 companionRecording=null;
 document.body.classList.remove('companion-recording');
 $('setup-heading').hidden=false;
 $('companion-recording-controls').hidden=true;
 $('companion-recording-starting-point').hidden=true;
 $('companion-recording-title').textContent='';$('companion-plan-version').textContent='';renderPreviewOpening(null);
 $('companion-recording-guide').replaceChildren();
 $('recording-form').hidden=true;
 $('start-form').hidden=false;
 $('session-participants').hidden=false;
 if(project){requestedProject={childId:project.child_id,projectId:project.id};show('projects');}
 else{show('companion');$('agora-recommendations')?.focus({preventScroll:true});}
}
$('back-to-companion').onclick=returnToCompanion;
$('review-recording-plan').onclick=()=>{
 const choice=companionRecording?.choice;
 if(!choice)return;
 returnToCompanion();
 void companionApp?.review(choice);
};
function person(id){return library?.people.find(p=>p.id===id)?.name||ui('Family');}
const updateNotebook=setupNotebook({api,ui,run,openRecord:id=>{
 show('history');
 return detail(id,true);
}});
function options(id,people,empty){const node=$(id),old=node.value;node.replaceChildren();if(empty)node.add(new Option(empty,''));for(const p of people)node.add(new Option(p.name,p.id));if([...node.options].some(o=>o.value===old))node.value=old;}

let workbenchNotes=null, notesRead=0;
const notesDialog=$('workbench-onboarding');
function enterChildWorkbench(grant){
 accountDevice?.notifyAccountChange();
 if(accountDevice)sessionStorage.setItem('agora.account.workbench','1');
 sessionStorage.removeItem('agora.feed.language-transfer');
 sessionStorage.removeItem('agora.local.gallery');
 history.replaceState(null,'',location.pathname+location.search);
 key='';
 location.replace('/workbench#'+grant);
}
function closeWorkbenchNotes(){
 ++notesRead;
 if(notesDialog.open)notesDialog.close();
 workbenchNotes?.dispose();
 workbenchNotes=null;
}
async function openWorkbenchNotes(){
 const child=$('workbench-child').value;
 if(!library?.consent||!library.workbench||!child)return;
 const request=++notesRead;
 const [{mountWorkbenchNotes}, initial]=await Promise.all([loadCompanionModule(),api('/workbench/onboarding/view',{child_id:child})]);
 if(request!==notesRead||!library?.consent||$('workbench-child').value!==child)return;
 workbenchNotes?.dispose();
 workbenchNotes=mountWorkbenchNotes($('workbench-notes-root'),{
    language:library.language,childName:$('workbench-child').selectedOptions[0]?.textContent,initial,
    save:({version,observation,parent_wish,shared_idea,remember})=>api('/workbench/onboarding/save',
        {child_id:child,version,observation,parent_wish,shared_idea,remember}),
    close:closeWorkbenchNotes,reload:()=>void run(openWorkbenchNotes),
    handoff:async()=>{
      const {grant}=await api('/workbench/open',{child_id:child});
      if(request!==notesRead||!library?.consent||!notesDialog.open)return;
      // This tab becomes the child's. The launcher can reopen the parent space.
      enterChildWorkbench(grant);
    },
    plan:library.companion_child_id===child ? async notes=>{
      if(request!==notesRead||!library?.consent)return;
      show('companion');
      await showCompanion();
      const ko=library.language==='ko';
      const memo=[notes.observation && (ko?'내가 본 장면: ':'What I saw: ')+notes.observation,
          notes.parent_wish && (ko?'부모로서 해보고 싶은 일: ':'Something I want to try as a parent: ')+notes.parent_wish].filter(Boolean).join('\n');
      if(!await companionApp?.planFromParentNotes(child,memo))throw Error('PLANNING_UNAVAILABLE');
      closeWorkbenchNotes();
    } : null,
 });
 if(!notesDialog.open)notesDialog.showModal();
}
notesDialog.oncancel=event=>{event.preventDefault();closeWorkbenchNotes();};
$('workbench-onboarding-edit').onclick=()=>void run(openWorkbenchNotes);
$('workbench-child').addEventListener('change', closeWorkbenchNotes);
function kind(record){return ui(({TRANSCRIPT:'Conversation',SESSION_DIGEST:'Session summary',PHILOSOPHY:'Parenting philosophy',GROWTH_OBSERVATION:'Observation',PARENT_NOTE:'Family note',VOICE_NOTE:'Voice note',SAVED_INQUIRY:'Saved question'})[record.kind]||'Record');}
$('workbench-entry').onsubmit=event=>{
 event.preventDefault();
 void run(async()=>{
   const {grant}=await api('/workbench/open',{child_id:$('workbench-child').value});
   if(accountDevice){enterChildWorkbench(grant);return;}
   const link=$('workbench-link');
   link.href='/workbench#'+grant;
   link.hidden=false;
   link.click();
 });
};
$('workbench-gallery-open').onclick=()=>void run(async()=>{
 const {grant}=await api('/workbench/gallery/open');
 const link=$('workbench-gallery-link');
 link.href='/workbench-gallery#'+grant;
 link.hidden=false;
 link.click();
});
async function load(){
 clearTimeout(libraryPoll);
 const previous=library?.version;
 const hadConsent=library?.consent;
 if(previous===undefined&&companionEntry)void loadCompanionModule().catch(()=>{});
 library=await api('/family/library');$('connect').hidden=true;
 $('desktop-rehearsal').hidden=!(library.desktop_rehearsal||library.adult_codex_rehearsal);
 if(library.desktop_rehearsal) $('desktop-rehearsal').textContent=library.language==='ko'
   ? '연습 모드 · 예시 대화와 답변을 사용해요. 마이크는 꺼져 있어요.'
   : 'Rehearsal · Uses sample dialogue and replies. Your microphone stays off.';
 if(library.adult_codex_rehearsal) $('desktop-rehearsal').textContent=library.language==='ko'
   ? '성인 리허설 · 이름은 가명으로 쓰세요. 녹음은 동의한 성인끼리만 진행해 주세요.'
   : 'Adult rehearsal · Use fictional names. Only consenting adults should take part in recordings.';
 $('workbench-entry').hidden=!library.workbench||!library.consent;
 if($('workbench-entry').hidden&&workbenchNotes)closeWorkbenchNotes();
 if(!$('workbench-entry').hidden){
   options('workbench-child',library.people.filter(person=>person.kind==='CHILD'));
   const ko=library.language==='ko';
   $('workbench-child-label').textContent=ko?'자녀':'Child';
   $('workbench-open').textContent=ko?'작업실 열기':'Open workbench';
   $('workbench-onboarding-edit').textContent=ko?'부모 메모':'Parent notes';
   $('workbench-link').textContent=ko?'새 탭에서 열기':'Open in a new tab';
   $('workbench-gallery-open').textContent=ko?'가족 작품집':'Family gallery';
   $('workbench-gallery-link').textContent=ko?'새 탭에서 작품집 열기':'Open gallery in a new tab';
 }
 renderRecordingPreferences();
 if(companionEntry && library.companion_pilot){
   showFamilyLanguage(library.language);
   const control=$('family-language-control');
   const home=library.consent?$('companion'):$('onboarding');
   if(control.parentElement!==home)home.prepend(control);
   control.hidden=false;
 }
 if(previous!==undefined&&previous!==library.version){
   companionApp?.invalidatePlans?.();
   if(companionRecording&&!session)await recordingPlanAccess.checkNow();
 }
 if(library.family_voice){
  const consentLabel=$('consent').parentElement;
  const copy=accountDevice
    ? (library.language==='ko'
      ? '가족 계정에 대화 기록과 작품을 저장해요. Soniox가 음성을 글로 옮기고, OpenAI가 계획·코칭·회고와 아이의 작품 만들기를 돕습니다. 원본 음성은 보관하지 않아요. 기록을 고치거나 지우고 저장 동의를 철회할 수 있어요.'
      : 'Save written conversations and projects in our family account. Soniox transcribes speech. OpenAI processes text for plans, coaching, reviews and project requests. Agora discards raw audio. I can correct or delete records and withdraw permission.')
    : hostedPilot
    ? (library.language==='ko'
      ? '받아쓴 대화와 가족 기록은 파일럿 운영자의 PC에 남아요. 음성은 Cloudflare를 거쳐 Soniox가 글로 옮겨요. OpenAI는 계획·코칭·회고에 그 글을 써요. 앱은 원본 음성을 남기지 않아요. 기록을 고치거나 지우고 동의를 철회할 수 있어요.'
      : 'Keep transcripts and family context on the pilot host’s PC. Audio passes through Cloudflare and is transcribed by Soniox. OpenAI processes text for plans, coaching and review. The app discards raw audio. I can correct or delete records and withdraw permission.')
    : ui('Keep transcripts and family context. Soniox transcribes our audio; OpenAI organizes the text for future questions and coaching. Audio is not saved. I can correct or delete records and withdraw this permission.');
  if(consentLabel.lastChild.nodeType===Node.TEXT_NODE)consentLabel.lastChild.textContent=' '+copy;
 }
 if(library.recording_test){
   document.title='Agora · Live conversation';
   $('onboarding').hidden=true;
   $('workspace').hidden=false;
   document.querySelector('nav').hidden=true;
   document.querySelector('footer').hidden=true;
   $('setup-heading').textContent='Start recording';
   $('start-form').hidden=true;
   $('recording-form').hidden=false;
   const comparing=configureRecordingControls(library);
   if(library.coach_available)void checkCoachingConnection().catch(()=>{});
   if(comparing){
     document.title='Agora · Compare transcription';
     $('setup-heading').textContent='Compare live transcription';
     $('recording-provider').textContent='Speak naturally in English. The same microphone audio goes to xAI and to Moonshine on this PC. Audio is not saved; the transcripts stay here until you start a new conversation or close the server.';
   }
   $('conundrum-picker').hidden=comparing;
   if(experience&&!comparing){
     document.title='Agora · Pick an idea';
     $('setup-heading').textContent='Choose a topic';
     document.querySelector('header > p').textContent='Session ideas';
     for(const id of ['experience-step','experience-intro','experience-ready','experience-scope','own-conversation'])$(id).hidden=false;
     $('recording-form').hidden=true;
     $('recording-settings').open=false;
     conundrums.open();
   }
   if(await restoreLeftRecording())return;
   show('conversation');
   if(!comparing)await conundrums.load();
   return;
 }
 $('onboarding').hidden=library.consent;$('workspace').hidden=!library.consent;
 updateNotebook(library);
 const guidedSetup=!library.consent&&library.family_voice&&library.companion_pilot&&companionEntry;
 if(companionEntry&&library.companion_pilot){
   document.title=guidedSetup?'Agora · '+ui('First-time setup'):'Agora';
 }
 $('onboarding-legacy').hidden=guidedSetup;
 $('onboarding-flow').hidden=!guidedSetup;
 document.body.classList.toggle('family-onboarding-open',!!guidedSetup);
 if(library.consent&&familyOnboarding){familyOnboarding.dispose();familyOnboarding=null;}
 document.querySelector('[data-view="companion"]').hidden=!(companionEntry&&library.companion_pilot);
 document.querySelector('[data-view="projects"]').hidden=!(companionEntry&&library.projects_available&&library.people.some(p=>p.kind==='CHILD'));
 if(companionEntry&&library.companion_pilot){
   const header=document.querySelector('main > header');
   header.classList.add('app-header');
   header.append(document.querySelector('nav'));
   const brand=document.querySelector('.brand');
   brand.href=hostedPilot?location.pathname+location.search:'/library?companion=1';
   brand.onclick=event=>{
     event.preventDefault();
     if(!session&&!finishedReview&&!companionRecording)show('companion');
   };
 }
 document.querySelector('.app-header nav')?.toggleAttribute('hidden',!library.consent);
 if(previous!==library.version)$('search-results').replaceChildren();
 if(!library.consent){
   if(session){await stopMicrophone();closeLiveWorkspace();session=null;requestNumber++;clearTimeout(poll);}
   selected=null;$('detail').replaceChildren();$('detail').hidden=true;$('timeline').replaceChildren();
   companionApp?.dispose?.();companionApp=null;show('history');
   projectsApp?.dispose();projectsApp=null;
   conundrums.resetContext();
   if(guidedSetup){
     try{await showFamilyOnboarding();}
     catch(error){
       $('onboarding-legacy').hidden=false;
       $('onboarding-flow').hidden=true;
       document.body.classList.remove('family-onboarding-open');
       throw error;
     }
   }
   return;
 }
 const childSelect=$('session-child'),priorChild=childSelect.value;
 if(!childSelect.hasAttribute('form')){
   childSelect.setAttribute('form','start-form');
   $('conundrum-picker').before(childSelect.closest('label'));
 }
 options('filter',library.people,ui('Everyone'));options('note-person',library.people);options('session-child',library.people.filter(p=>p.kind==='CHILD'),ui('Parent-only conversation'));
 $('voice-note').hidden=!library.voice_note_available;
 familyMemory.home(library);
 if(!$('session-child').dataset.chosen&&library.people.filter(p=>p.kind==='CHILD').length===1)$('session-child').value=library.people.find(p=>p.kind==='CHILD').id;
 if(priorChild!==$('session-child').value)conundrums.resetContext();
 const pilot=companionEntry&&library.companion_pilot;
 if(await restoreLeftRecording())return;
 const pending=library.jobs.some(j=>['PENDING','RUNNING','RETRY'].includes(j.status));
 if(pending&&!session&&!document.hidden)libraryPoll=setTimeout(()=>void run(load),1500);
 if((previous===undefined||!hadConsent)&&pilot){show('companion');return;}
 if(pilot&&!$('companion').hidden)await showCompanion();
 if(!$('conversation').hidden&&!$('conversation-setup').hidden)refreshStartingPoints();
 if(!pilot||!$('history').hidden)await renderLoadedHistory();
 if(!pilot)await conundrums.load();
}
async function renderLoadedHistory(){
 const pending=library.jobs.some(j=>['PENDING','RUNNING','RETRY'].includes(j.status));
 const failed=library.jobs.some(j=>['NOT_CONFIGURED','FAILED'].includes(j.status));
 const status=$('organization-status');
 status.hidden=!pending&&!failed;
 status.textContent=pending?ui('Saved. Updating related records…'):failed?ui('Records are saved. Related notes could not be updated.'):'';
 const vault=library.vault;
 $('vault-status').hidden=!vault;
 if(vault){
   const label=({SYNCED:'Obsidian synced',DISABLED:'Obsidian disconnected',WAITING_FOR_CONSENT:'Obsidian sync is off',
     VAULT_SYNC_RETRY:'Retrying Obsidian sync…'})[vault.status]||'Could not sync with Obsidian';
   $('vault-status').textContent=ui(label)+(vault.last_success?' · '+ui('Last sync')+' '+new Date(vault.last_success).toLocaleString(document.documentElement.lang):'');
 }
 $('older').hidden=!library.next_cursor;renderTimeline();if(selected)await detail(selected);
 if(vault)await renderInquiries();else $('inquiries').hidden=true;
}

function prepareConversation(child,topic,project=null,source=null){
 const childSelect=$('session-child'), priorChild=childSelect.value;
 childSelect.value=child||'';
 if(priorChild!==childSelect.value)conundrums.resetContext();
 else conundrums.clear();
 const data=$('start-form').dataset;
 delete data.project;delete data.source;
 if(project)data.project=project;
 if(source)data.source=source;
 $('topic').value=topic;
 show('conversation');$('topic').focus();
}

function goToPlanner(){
 companionApp?.leavePlan();
 show('companion');
 return showCompanion().then(()=>$('companion-root').querySelector('.agora-search-bar input[type=text]')?.focus());
}

async function planFromRecord(child,source,topic=source.text){
 const id=source.source_id||source.id;
 if(!companionEntry||library?.companion_child_id!==child){
   prepareConversation(child,topic.slice(0,500),null,id);
   return;
 }
 const {choice}=await api('/family/plans/from-source',{child_id:child,record_id:id,revision:source.revision});
 show('companion');
 await showCompanion();
 await companionApp?.review(choice);
}

function labeledInput(label,maxLength){
 const wrapper=el('label',label),input=el('input');
 input.required=true;input.maxLength=maxLength;wrapper.append(input);
 return {wrapper,input};
}

async function renderInquiries(){
 const request=++inquiryRequest;
 const child=library.people.find(p=>p.id===$('filter').value&&p.kind==='CHILD')||
   library.people.find(p=>p.kind==='CHILD');
 if(!child){$('inquiries').hidden=true;return;}
 const data=await api('/family/inquiry',{child_id:child.id});
 if(request!==inquiryRequest||!library?.consent||!library?.vault)return;
 $('inquiries').hidden=false;
 const panel=$('inquiry-actions');
 // Preserve a parent's unfinished project form when background compilation refreshes the library.
 const key=JSON.stringify([child.id,data]);
 if(panel.dataset.version===key)return;
 const openProjects=new Set(Array.from(panel.querySelectorAll('details[open][data-project-id]'),item=>item.dataset.projectId));
 panel.dataset.version=key;panel.replaceChildren();
 const fresh=el('button',ui('Start a new question'),'secondary');
 fresh.onclick=()=>companionEntry&&library?.companion_child_id===child.id
   ?run(goToPlanner):prepareConversation(child.id,'');panel.append(fresh);
 if(data.suggestion){
   const idea=data.suggestion;
   const more=el('details');more.append(el('summary',ui('Return to an earlier question')),el('p',idea.prompt),
     el('p',`${person(child.id)} · “${idea.evidence[0].text}”`,'muted'));
   const discuss=el('button',ui('Continue the conversation'),'secondary');
   discuss.onclick=()=>run(()=>planFromRecord(child.id,idea.evidence[0],idea.prompt));
   more.append(discuss);
   const form=el('form');
   const goal=labeledInput(ui('What does your child want to make or find out?'),500);
   const finish=labeledInput(ui('How will you know it is finished?'),500);
   form.append(goal.wrapper,finish.wrapper,el('button',ui('Start this project')));
   form.onsubmit=event=>{event.preventDefault();void run(async()=>{
     const project=await api('/family/project/start',{child_id:child.id,candidate_id:idea.id,
       goal:goal.input.value,finish_when:finish.input.value});
     await load();prepareConversation(child.id,project.goal,project.id);
   });};
   more.append(form);panel.append(more);
 }
 const stepLabels={ATTEMPT:'An attempt',REVISION:'A changed approach',RESULT:'A finished result'};
 for(const project of data.projects){
   const item=el('details');item.dataset.projectId=project.id;item.open=openProjects.has(project.id);
   item.append(el('summary',project.goal),el('p',ui('Done when')+' · '+project.finish_when));
   if(project.steps.length){
     const history=el('ol');
     for(const step of project.steps.slice(-3)){
       const entry=el('li');
       const remove=el('button',ui('Remove step'),'link');
       remove.onclick=()=>{
         if(!confirm(ui('Remove this project step? The conversation will stay in your history.')+'\n\n'+step.evidence.text.slice(0,160)))return;
         void run(async()=>{await api('/family/project/remove-step',{project_id:project.id,step_id:step.id});await load();});
       };
       entry.append(el('strong',ui(stepLabels[step.kind])),el('p',step.evidence.text),remove);
       history.append(entry);
     }
     item.append(history);
   }
   if(project.status==='COMPLETED')item.append(el('p',ui('Completed'),'muted'));
   else {
     if(project.next_step)item.append(el('p',ui('Next step')+' · '+project.next_step));
     const resume=el('button',ui('Continue this project'),'secondary');
     resume.onclick=()=>prepareConversation(child.id,project.next_step||project.goal,project.id);
     item.append(resume);
     const evidence=project.recordable;
     if(evidence.length){
       const form=el('form'),line=el('select'),kind=el('select');
       for(const source of evidence)line.add(new Option(source.text.slice(0,160),source.source_id));
       for(const [value,label] of Object.entries(stepLabels))
         kind.add(new Option(ui(label),value));
       const evidenceLabel=el('label',ui('Supporting words'));evidenceLabel.append(line);
       const kindLabel=el('label',ui('What happened?'));kindLabel.append(kind);
       const next=labeledInput(ui('What does your child want to try next?'),500);
       kind.onchange=()=>{next.wrapper.hidden=kind.value==='RESULT';next.input.required=!next.wrapper.hidden;};
       form.append(evidenceLabel,kindLabel,next.wrapper,el('button',ui('Save progress')));
       form.onsubmit=event=>{event.preventDefault();void run(async()=>{
         const source=evidence.find(row=>row.source_id===line.value);
         const confirmed=kind.value==='RESULT'&&confirm(ui('Does this meet the goal you set?'));
         if(kind.value==='RESULT'&&!confirmed)return;
         await api('/family/project/step',{project_id:project.id,source_id:source.source_id,revision:source.revision,
           kind:kind.value,next_step:next.input.value,confirmed});await load();
       });};
       item.append(form);
     }
   }
   panel.append(item);
 }
}
function sourceCard(source){
 const card=el('button','','record');
 const observedDate=source.data?.date_unknown?ui('Date unknown'):
   source.data?.source_date?.slice(0,10)||new Date(source.occurred_at).toLocaleString(document.documentElement.lang);
 card.append(el('span',`${person(source.subject_id)} · ${kind(source)}`,'eyebrow'),el('time',observedDate),el('p',source.text.slice(0,220)));
 card.onclick=()=>run(()=>detail(source.id,true));
 return card;
}
function conversationJournal(groups, opened){
 const entities=new Map(library.entities.map(item=>[item.id,item]));
 const sourceSessions=new Map(library.sources.map(row=>[`${row.id}:${row.revision}`,row.session_id]));
 const summaries=new Map();
 for(const claim of library.claims){
   if(claim.kind!=='SESSION_SUMMARY')continue;
   const sessionId=(claim.source_refs||[]).map(ref=>sourceSessions.get(`${ref.source_id}:${ref.revision}`)).find(Boolean);
   if(sessionId&&!summaries.has(sessionId))summaries.set(sessionId,claim);
 }
 return groups.map(group=>{
   if(!group.turns)return sourceCard(group);
   const {id,turns}=group;
   const article=el('article','','record session-journal');
   const date=new Date(turns.at(-1).occurred_at);
   const summary=summaries.get(id);
   article.append(el('time',date.toLocaleDateString(document.documentElement.lang,{dateStyle:'medium'})),
     el('h2',entities.get(id)?.name||ui('Conversation')));
   if(summary?.text)article.append(el('p',summary.text,'session-journal-summary'));
   const cited=new Set((summary?.source_refs||[]).map(ref=>`${ref.source_id}:${ref.revision}`));
   const quote=turns.find(turn=>turn.data?.speaker==='CHILD'&&cited.has(`${turn.id}:${turn.revision}`));
   if(quote){
     const sample=el('blockquote',quote.text);
     sample.prepend(el('small',ui('In your child’s words')));
     article.append(sample);
   }
   const transcript=el('details');
   transcript.dataset.journalSession=id;
   transcript.open=opened.has(id);
   transcript.append(el('summary',ui('Read the transcript')));
   const showTurns=()=>{
     if(transcript.open&&transcript.childElementCount===1){for(const turn of [...turns].reverse())transcript.append(sourceCard(turn));}
   };
   transcript.ontoggle=showTurns;
   showTurns();
   article.append(transcript);
   return article;
 });
}
function renderTimeline(){
 const filter=$('filter').value, rows=library.sources.filter(s=>!filter||s.subject_id===filter);
 const timeline=$('timeline'), journal=companionEntry&&library.family_voice;
 $('family-retention').hidden=!journal;
 if(!rows.length){timeline.replaceChildren(el('div',ui('No records yet.'),'panel'));return;}
 if(!journal){timeline.replaceChildren(...rows.map(sourceCard));return;}
 const opened=new Set([...timeline.querySelectorAll('[data-journal-session][open]')].map(node=>node.dataset.journalSession));
 const sessions=new Map(), groups=[];
 for(const row of rows){
   if(row.kind!=='TRANSCRIPT'||!row.session_id){groups.push(row);continue;}
   if(!sessions.has(row.session_id)){
     const group={id:row.session_id,turns:[]};
     sessions.set(row.session_id,group);groups.push(group);
   }
   sessions.get(row.session_id).turns.push(row);
 }
 timeline.replaceChildren(...conversationJournal(groups,opened));
}
async function detail(id,focus=false){
 selected=id;
 const panel=$('detail'),entity=library.entities.find(e=>e.id===id);
 let source=library.sources.find(s=>s.id===id);
 if(!source&&!entity){
   // A search result can refer to a record outside the current history page.
   const currentLibrary=library;
   panel.hidden=true;
   try{source=await api('/family/source',{record_id:id});}
   catch(error){
     if(selected!==id||currentLibrary!==library)return;
     panel.replaceChildren();
     if(error.message!=='SOURCE_NOT_FOUND')throw error;
   }
   if(selected!==id||currentLibrary!==library||!library.consent)return;
 }
 const previous=panel.querySelector('textarea');
 const sameRevision=source && panel.dataset.source===id && panel.dataset.revision===String(source.revision);
 const draft=sameRevision&&previous?.value!==source.text?previous?.value:undefined;
 const editing=previous && document.activeElement===previous;
 const selection=editing?[previous.selectionStart,previous.selectionEnd]:null;
 panel.dataset.source=id; panel.dataset.revision=String(source?.revision??'');
 panel.replaceChildren(); panel.hidden=false;
 if(!source&&!entity){selected=null;panel.append(el('p',ui('Record no longer available.')));return;}
 panel.append(el('h2',source?kind(source):entity.name));
 if(source){
   panel.append(el('p',person(source.subject_id)));
   const body=source.kind==='SESSION_DIGEST'?source.data.summary:source.text;
   if(body)panel.append(el('pre',body));
   if(source.kind!=='SESSION_DIGEST'){
     for(const claim of library.claims.filter(c=>c.source_refs.some(r=>r.source_id===id)&&c.text!==source.text)){panel.append(el('h3',ui('Related note')),el('p',claim.text),el('small',ui(claim.basis==='INFERRED'?'Possible interpretation':'Based on this record')));}
   }
   if(source.data?.origin==='OBSIDIAN_MARKDOWN')panel.append(el('p',ui('Edit the original in Obsidian.'),'muted'));
   else{
     if(source.kind==='SESSION_DIGEST'){
       if(source.data.parent_reflection)panel.append(el('h3',ui('Your note after the conversation')),
         el('p',source.data.parent_reflection));
       for(const quote of source.data.quotes||[]){
         const line=el('blockquote',quote.text);
         const remove=el('button',ui('Remove this quote'),'link');
         remove.onclick=()=>run(async()=>{
           if(!confirm(ui('Remove this quote and any notes drawn from it?')))return;
           await api('/family/delete',{record_id:quote.source_id,revision:quote.revision});
           await load();
         });
         line.append(remove);panel.append(line);
       }
     }else{
     const edit=el('textarea');edit.value=draft??source.text;edit.rows=4;edit.maxLength=24000;edit.setAttribute('aria-label',ui('Edit original record'));
     const save=el('button',ui('Save correction'),'secondary');save.onclick=()=>run(async()=>{await api('/family/note',{record_id:id,revision:source.revision,text:edit.value,event_id:crypto.randomUUID()});if(finishedReview?.session.session_id===source.session_id)closeSessionReview();await load();});
     panel.append(edit,save);
     if(sameRevision && editing && !focus){edit.focus({preventScroll:true});edit.setSelectionRange(...selection);}
     }
     const del=el('button',ui('Delete record'),'link');del.onclick=()=>run(async()=>{if(!confirm(ui('Delete this record and its related context?')))return;await api('/family/delete',{record_id:id,revision:source.revision});if(finishedReview?.session.session_id===source.session_id)closeSessionReview();selected=null;panel.replaceChildren(el('p',ui('Record deleted.')));await load();});panel.append(del);
   }
   const next=el('button',ui('Explore this again'),'link');next.onclick=()=>run(()=>planFromRecord(
     library.people.some(p=>p.id===source.subject_id&&p.kind==='CHILD')
       ?source.subject_id:library.companion_child_id||$('session-child').value,source));panel.append(next);
 }
 const refs=entity?.source_refs||[];
 const ids=new Set(refs.map(r=>r.source_id));for(const link of library.links){if(link.from_id===id)ids.add(link.to_id);if(link.to_id===id)ids.add(link.from_id);}
 for(const related of ids){const item=library.sources.find(s=>s.id===related)||library.entities.find(e=>e.id===related);if(!item)continue;const button=el('button',item.name||item.text.slice(0,90),'link');button.onclick=()=>run(()=>detail(related,true));panel.append(button);}
 if(focus)panel.focus();
}
$('connection').onsubmit=e=>{e.preventDefault();key=$('key').value;void run(load);};
$('older').onclick=()=>run(async()=>{const page=await api('/family/library',{cursor:library.next_cursor});library.sources=[...library.sources,...page.sources.filter(s=>!library.sources.some(old=>old.id===s.id))];library.next_cursor=page.next_cursor;$('older').hidden=!page.next_cursor;renderTimeline();});
$('setup').onsubmit=e=>{e.preventDefault();void run(async()=>{await api('/family/setup',{context_consent_active:$('consent').checked,parent_name:$('parent-name').value,child_name:$('child-name').value});await load();});};
document.querySelectorAll('[data-view]').forEach(button=>button.onclick=()=>{
 if(button.dataset.view==='conversation'&&companionEntry&&library?.companion_pilot&&
    !session&&!companionRecording&&!finishedReview){
   void run(goToPlanner);
   return;
 }
 show(button.dataset.view);
});
$('filter').onchange=()=>{
 renderTimeline();if(library?.vault)void run(renderInquiries);
};$('refresh').onclick=()=>run(load);
$('note-kind').onchange=()=>{if($('note-kind').value==='PHILOSOPHY')$('note-person').value=library.people.find(p=>p.kind==='PARENT').id;};
$('session-child').onchange=()=>{
 $('session-child').dataset.chosen='true';
 conundrums.resetContext();
 refreshStartingPoints();
};
$('note-form').onsubmit=e=>{e.preventDefault();void run(async()=>{lastNote=await api('/family/note',{kind:$('note-kind').value,subject_id:$('note-person').value,text:$('note-text').value,event_id:crypto.randomUUID()});$('note-text').value='';$('note-status').textContent=ui('Note saved.');$('reflect').hidden=lastNote.kind!=='PHILOSOPHY';await load();});};
$('reflect').onclick=()=>run(async()=>{prepareConversation(null,lastNote.text.slice(0,500));await start(true);});
$('search').onsubmit=e=>{e.preventDefault();void run(async()=>{const result=await api('/family/search',{question:$('question').value,subject_id:$('filter').value||null});const box=$('search-results');box.replaceChildren();box.append(el('p',result.answer|| (result.status==='NO_EVIDENCE'?ui('No matching records.'):ui('Matching records'))));for(const source of result.sources){const b=el('button',source.text.slice(0,180),'record');b.onclick=()=>run(()=>detail(source.id,true));box.append(b);}});};
async function start(parentOnly=false,inputKind='SYNTHETIC_TEXT',companionStarter=null){
 if(session)throw Error('End the current conversation first.');
 const recordingLibrary=companionRecording?.recording_library||library;
 const liveRecording=recordingLibrary.recording_test===true||!!companionRecording;
 const guidedPilot=liveRecording&&recordingLibrary.guided_pilot===true;
 const useWorkspace=!recordingLibrary.speech?.comparison&&(!liveRecording||guidedPilot||companionRecording||$('recording-coach').checked);
 // Load before opening a server session or requesting the microphone.
 const coachUI=useWorkspace?await loadLiveCoach():null;
 const starter=companionRecording?{id:companionRecording.starter_id}:companionStarter||conundrums.selection();
 const shareLive=liveRecording&&recordingLibrary.coach_available&&$('recording-coach').checked;
 const lookup=shareLive&&recordingLibrary.knowledge_lookup_available===true&&$('recording-knowledge').checked;
 const result=await api('/start',liveRecording?{adult_script_consent:$('recording-assent').checked,input_kind:inputKind,share_recording_transcript:shareLive,
   ...(lookup?{allow_knowledge_lookup:true}:{}),share_session_review:recordingLibrary.session_review_available&&$('recording-review').checked,starter}:
   {adult_script_consent:inputKind==='SYNTHETIC_TEXT'||$('audio-assent').checked,input_kind:inputKind,topic:$('topic').value,child_id:$('session-child').value||null,child_assent:$('audio-assent').checked,parent_only:parentOnly||!$('session-child').value,from_source_id:$('start-form').dataset.source||null,project_id:$('start-form').dataset.project||null,starter});
 delete $('start-form').dataset.source;delete $('start-form').dataset.project;
 const current=openSession(result,{liveRecording,guidedPilot,coachUI,parentOnly,inputKind});
 if($('recording-form').parentElement!==recordingFormHome){
   show('conversation');
   companionApp?.leavePlan?.();
   $('session-topic').focus({preventScroll:true});
 }
 return current;
}
function openSession(result,{liveRecording,guidedPilot,coachUI,parentOnly,inputKind,resuming=false}){
 session={...result,liveRecording,recordedMs:0,recordingStartedAt:null,audioClocks:[],displayMeasurements:{},paintedIds:new Set(),renderAckIds:new Set()};
 session.visibilityTime=Date.now();
 cardPaints.clear();
 $('live').toggleAttribute('data-awaiting-foreground',document.hidden);
 const recordingLibrary=companionRecording?.recording_library||library;
 session.guidedLayout=Boolean(coachUI&&liveRecording&&(guidedPilot||companionRecording));
 session.endWithRecording=liveRecording&&(recordingLibrary.family_voice===true||result.session_review_available===true);
 closeSessionReview();
 sessionEpoch=performance.now()-(result.diagnostics?.server_now_ms||0);
 requestNumber++;
 lastGuidance=null;
 transcriptRows.clear();
 comparisonResult=null;
 for(const name of Object.keys(comparisonVersions))delete comparisonVersions[name];
 paused=resuming;
 $('conversation-setup').hidden=true;
 conundrums.present(result.session_brief,$('session-starting-point'),$('session-starting-content'));
 $('live').hidden=false;
 $('live-project').open=false;
 $('live-project').hidden=true;
 $('live-project-form').reset();
 $('live-project-form').hidden=true;
 $('live-project-turn').replaceChildren();
 $('live-project-status').textContent='';
 $('turns').replaceChildren();
 $('coaching').replaceChildren();
 $('coaching').hidden=false;
 delete $('coaching').dataset.inquiryBoard;
 $('card-timing').hidden=true;$('timing-explanation').hidden=true;
 $('coaching-history').hidden=true;$('coaching-history-cards').replaceChildren();
 delete $('coaching-history-cards').dataset.version;
 $('coach-diagnostics').open=false;$('coaching-history').open=false;
 const comparing=result.stt_mode==='XAI_MOONSHINE_COMPARISON';
 $('comparison').hidden=!comparing;
 $('session-layout').hidden=comparing;
 $('session-layout').classList.toggle('transcription-only',result.stt_mode==='SONIOX_STT_LIVE_SERVICE'&&result.coach_mode!=='REAL_LLM');
 $('comparison-export').hidden=true;
 $('recording-export').hidden=true;
 if(comparing){$('xai-transcript').replaceChildren();$('moonshine-transcript').replaceChildren();}
 $('turn-role').value=parentOnly?'PARENT':'CHILD';
 $('pause').textContent=paused?ui('Resume'):ui('Pause');
 $('pause').hidden=false;
 $('end').textContent=liveRecording&&result.session_review_available&&!session.guidedLayout?ui('End & review'):
   liveRecording&&!session.endWithRecording?ui('Stop recording'):ui('End conversation');
 $('session-topic').textContent=result.session_brief?.title||result.topic;
 $('session-mode').textContent=liveRecording?(result.stt_mode==='SONIOX_STT_LIVE_SERVICE'?ui('Soniox live transcription'):result.stt_mode==='XAI_STT_LIVE_SERVICE'?'xAI live transcription':ui('On-device transcription')):inputKind==='ADULT_AUDIO'?ui('Voice conversation'):ui('Text conversation');
 if(comparing){$('session-mode').textContent='Same audio · xAI and Moonshine';$('session-topic').textContent='Your conversation, side by side';}
 if(liveRecording&&result.coach_mode==='REAL_LLM')$('session-mode').textContent+=' · '+ui('Live coaching');
 $('recording-export').textContent=result.coach_mode==='REAL_LLM'?ui('Save conversation and coaching'):ui('Save transcript for review');
 $('recording-status').hidden=!liveRecording;
 $('capture-error').hidden=true;
 $('input-level').value=-80;
 $('input-level-text').textContent=ui('Waiting for microphone audio.');
 renderRecordingStatus(session);
 $('session-status').textContent=result.coach_mode==='REAL_LLM'?ui('Live coaching is on.'):liveRecording?ui('Transcription only.'):ui('Coaching is unavailable.');
 $('session-status').hidden=false;
 if(experience||companionRecording)$('session-starting-point').open=experience&&!!result.session_brief;
 $('turn-form').hidden=inputKind!=='SYNTHETIC_TEXT';
 $('conversation-transcript').open=!!companionRecording||inputKind==='SYNTHETIC_TEXT';
 if(coachUI){
   const current=session;
   const root=$('live-coach-root');
   root.hidden=false;
   document.body.classList.add('landscape-coach');
   document.body.classList.toggle('guided-conversation',current.guidedLayout);
   const opening=workspaceOpening(current,result.opening_guide,result);
   liveWorkspace=coachUI.mountLiveCoach(root,{
     showChat:!guidedPilot,
     initialData:{...liveCoachContext(result),opening,guided:current.guidedLayout,sessionId:current.session_id,
       recordingClock:liveRecording?$('recording-clock').textContent:null},
     slots:{guidance:document.querySelector('#session-layout .coach-panel'),transcript:$('conversation-transcript'),
       ...(current.guidedLayout?{project:$('live-project')}:{})},
     onAsk:async({question,sessionId})=>{
       if(session!==current||sessionId!==current.session_id||current.stopping)throw Error('This conversation has ended.');
       return api('/session/chat',{session_id:sessionId,question});
     }
   });
   $('session-layout').hidden=true;
   $('conversation-transcript').open=inputKind==='SYNTHETIC_TEXT'||(!current.guidedLayout&&!Array.isArray(result.session_brief?.inquiry_routes));
   $('session-starting-point').open=false;
 }
 $('listen').hidden=liveRecording||inputKind!=='ADULT_AUDIO';
 if(companionRecording)$('session-topic').focus({preventScroll:true});
 clearTimeout(poll);
 void pollSession(session);
 return session;
}
$('start-form').onsubmit=e=>{e.preventDefault();void run(()=>start());};
$('start-voice').onclick=()=>run(async()=>{if(!$('start-form').reportValidity())return;const ready=await api('/family/audio-readiness');if(!ready.enabled)throw Error(ready.message);await start(false,'ADULT_AUDIO');});

async function pollSession(current){
  if(session!==current||current.recordingStopped||current.pollingView||document.hidden||navigator.onLine===false)return;
  clearTimeout(poll);
  const request=new AbortController();
  current.pollingView=request;
  const requestedRevision=current.announcedPresentationRevision||0;
  try{
    await readView(request.signal);
  }catch{
    if(session===current&&!request.signal.aborted){
      current.waitableCoachWork=false;
      current.coachReleaseAt=null;
      $('session-status').textContent=ui('Reconnecting…');
      $('session-status').hidden=false;
    }
  }finally{
    if(current.pollingView===request)current.pollingView=null;
    if(!request.signal.aborted&&session===current&&!current.recordingStopped&&!document.hidden&&navigator.onLine!==false){
      const newerPresentation=current.announcedPresentationRevision>Math.max(requestedRevision,current.presentationRevision||0);
      const regularDelay=current.liveRecording||capture?240:500;
      const delay=current.coachReleaseAt==null?regularDelay:
        Math.max(1,Math.min(regularDelay,current.coachReleaseAt-performance.now()));
      poll=setTimeout(()=>void pollSession(current),newerPresentation||current.waitableCoachWork?0:delay);
    }
  }
}

// The opening is session setup. It never counts as a rendered coaching card.
function workspaceOpening(current,guide,view={},visibleCards=[]){
 if(!document.hidden&&visibleCards.some(card=>!card.opening_material))current.sawLiveGuidance=true;
 const childTurns=new Set((view.turns||[]).filter(turn=>turn.speaker==='CHILD'&&
   ['FINAL','CORRECTED'].includes(turn.transcript_status)).map(turn=>turn.turn_id));
 if(view.workspace_context?.flow?.some(item=>childTurns.has(item.id)))current.childStarted=true;
 const opening=guide?.opening&&!current.sawLiveGuidance&&!current.childStarted?guide:null;
 $('live-coach-root').toggleAttribute('data-opening',!!opening);
 $('session-starting-point').hidden=!guide?.opening;
 return opening;
}
function renderTranscript(turns){
  familyMemory.live(turns);
  const list=$('turns'), retained=new Set();
  let next=list.firstElementChild;
  for(const turn of turns.slice(-16).reverse()){
    const visibleText=session.stt_mode==='SONIOX_STT_LIVE_SERVICE'?turn.text:readableTranscript(turn.text);
    if(!visibleText)continue;
    const provisional=turn.transcript_status==='PARTIAL';
    const localSpeaker=turn.speaker_id?.match(/^speaker-(\d+)$/)?.[1];
    const cloudSpeaker=turn.speaker_id?.match(/:speaker:(\d+)$/)?.[1];
    const speakerNumber=localSpeaker??(cloudSpeaker===undefined?null:String(Number(cloudSpeaker)+1));
    const label=session.liveRecording?(speakerNumber?`${ui('Speaker')} ${speakerNumber}`:provisional?'Transcribing':'Speaker'):
      {PARENT:'Parent',CHILD:'Child',OTHER:'Speaker'}[turn.speaker]||'Transcribing';
    let row=transcriptRows.get(turn.turn_id);
    if(!row){
      row=el('div','','session-turn');
      row.append(el('small'),el('p'));
      transcriptRows.set(turn.turn_id,row);
    }
    row.classList.toggle('provisional',provisional);
    setText(row.firstElementChild,provisional&&label!=='Transcribing'?`${ui(label)} · ${ui('Transcribing')}`:ui(label));
    setText(row.lastElementChild,visibleText);
    retained.add(turn.turn_id);
    if(row===next)next=row.nextElementSibling;else list.insertBefore(row,next);
  }
  for(const [id,row] of transcriptRows){
    if(!retained.has(id)){row.remove();transcriptRows.delete(id);}
  }
}

async function readView(signal){
 const current=session;
 if(!current||document.hidden)return;
 const number=requestNumber;
 const sequence=++viewRequest;
 const payload={session_id:current.session_id,include_turns:true,
   browser_hidden:false,visibility_time_ms:current.visibilityTime};
 if(signal&&current.waitableCoachWork){
   payload.wait_for_coach=true;
   payload.after_state_version=current.coachingViewState;
   payload.after_presentation_revision=current.presentationRevision;
 }
 if(liveWorkspace)payload.include_parent_chat=true;
 if(companionRecording){
   payload.include_diagnostics=$('coach-diagnostics').open;
   payload.include_history=$('coaching-history').open;
 }
 const isCurrent=()=>session===current&&number===requestNumber&&sequence===viewRequest&&!document.hidden;
 const viewCard=view=>view.presentation?.active_card||view.presentation?.card||view.presentation?.active_guidance;
 const needsPaintVerification=(view,card)=>card?.guidance&&
   (card.delivery_status==='BUFFERED'||(card.delivery_status==='ISSUED'&&
     (card.buffered_while_hidden||(view.verify_scheduled_display===true&&card.scheduled_talking_point&&
       !current.paintedIds.has(card.display_id)))));
 const getView=async(request)=>{
   const sentAt=performance.now();
   const result=await api('/session/view',request,{},{signal});
   current.serverClock=observeServerClock(
     current.serverClock,sentAt,performance.now(),result.server_now_ms);
   return result;
 };
 let value=await getView(payload);
 if(!isCurrent())return;
 const readerHasPrevious=card=>waitsForReader($('coaching'),card);
 const reading=new Set([...$('coaching').querySelectorAll('.talking-point-evidence[open]')]
   .map(details=>details.closest('.stack-point')?.dataset.displayId));
 const plannedFrame=view=>Boolean(liveWorkspace&&view.coach_mode==='REAL_LLM'&&Array.isArray(view.workspace_context?.inquiry_routes));
 const latest=viewCard(value);
 const offered=value.guidance_stack??value.presentation?.guidance_stack??(latest?[latest]:[]);
 const choices=plannedFrame(value)?inquiryCards(offered,reading):offered;
 const buffered=choices.filter(card=>card.buffered_while_hidden&&needsPaintVerification(value,card)&&!readerHasPrevious(card))
   .map(card=>card.display_id).slice(0,10);
 const proposed=choices.find(card=>!card.buffered_while_hidden&&needsPaintVerification(value,card)&&!readerHasPrevious(card)&&
   (!plannedFrame(value)||card.display_id===latest?.display_id||
     (card.automatic_set_id&&card.automatic_set_id===latest?.automatic_set_id)))||(!plannedFrame(value)&&latest);
 const verifyLead=needsPaintVerification(value,proposed)&&!proposed.buffered_while_hidden&&!readerHasPrevious(proposed);
 if(buffered.length||verifyLead){
   renderTranscript(value.turns||[]);
   value=await getView({...payload,wait_for_coach:false,...(verifyLead?{verify_display_id:proposed.display_id}:{}),
     ...(buffered.length?{verify_display_ids:buffered}:{})});
   if(!isCurrent())return;
 }
 current.coachingViewState=value.state_version;
 current.waitableCoachWork=value.waitable_coach_work===true;
 current.coachReleaseAt=value.prepared_release_in_ms>0?performance.now()+value.prepared_release_in_ms:null;
 if(Number.isInteger(value.presentation?.revision))current.presentationRevision=value.presentation.revision;
 if(value.comparison){renderComparison(value.comparison);renderRecordingStatus(current);return;}
 renderTranscript(value.turns||[]);
 if(library?.project_handoff_available && !companionRecording?.project && current.context_consent_active && (value.turns||[]).some(turn=>
   turn.speaker==='CHILD'&&['FINAL','CORRECTED'].includes(turn.transcript_status))){
   $('live-project').hidden=false;
 }
 if(value.paused&&typeof value.speaker_context_held==='boolean')current.speakerContextHeld=value.speaker_context_held;
 renderRecordingStatus(current);
 const stack=value.guidance_stack??value.presentation?.guidance_stack;
 const verified=card=>value.verified_display_id===card.display_id||value.verified_display_ids?.includes(card.display_id);
 const mayDisplay=card=>card.delivery_status!=='BUFFERED'&&!readerHasPrevious(card)&&(!needsPaintVerification(value,card)||
   (verified(card)&&!document.hidden));
 let visibleCards=stack?visibleStackItems(stack,mayDisplay):[viewCard(value)].filter(card=>card?.guidance&&mayDisplay(card));
 const routeView=plannedFrame(value)&&value.workspace_context.inquiry_routes;
 if(liveWorkspace&&current.liveRecording&&!current.workspaceStarted){
   $('conversation-transcript').open=!current.guidedLayout&&!Array.isArray(routeView);
   current.workspaceStarted=true;
 }
 if(Array.isArray(routeView)){
   visibleCards=inquiryCards(visibleCards,reading);
 }
 const opening=liveWorkspace?workspaceOpening(current,value.opening_guide,value,visibleCards):null;
 const firstWords=value.opening_guide?.opening.trim();
 const openerWasSaid=Array.isArray(routeView)&&firstWords&&(value.turns||[]).some(turn=>
   turn.speaker==='PARENT'&&['FINAL','CORRECTED'].includes(turn.transcript_status)&&turn.text.trim()===firstWords);
 const duplicateOpening=opening?.opening||(openerWasSaid?firstWords:'')||
   (value.live_card_first&&value.workspace_context?.session_plan?.has_child_turn
      ? value.workspace_context.session_plan.opening : '');
 const preparedInView=Array.isArray(routeView)&&routeView.some(item=>item.current&&!repeatsOpening(item.current,duplicateOpening));
 const hasSuggestions=visibleCards.length>0||preparedInView;
 const active=stack?visibleCards.find(card=>card.display_id===viewCard(value)?.display_id)||visibleCards.at(-1):viewCard(value);
 const pendingPaint=needsPaintVerification(value,active)&&
   (!verified(active)||document.hidden);
 const status=value.status||{};
 const reasons=status.reason_codes||[];
 let message=ui('Live coaching is on.');
 if(value.paused&&!current.recordingStopped)message='Paused';
 else if(current.recordingError)message=companionRecording?'':current.recordingError;
 else if(value.coach_mode!=='REAL_LLM')message=current.liveRecording?ui('Transcription only.'):ui('Coaching is unavailable.');
 else if(!status.pending&&status.error==='PROVIDER_CONNECTION_ERROR')message=ui('Coaching disconnected. Check your connection to OpenAI.');
 else if(!status.pending&&status.error==='HOSTED_DAILY_COST_LIMIT')message=ui('You’ve reached today’s coaching limit. Your saved plans are still available.');
 else if(!status.pending&&status.error==='CALL_BUDGET_EXHAUSTED')message=ui('Coaching limit reached. Save the conversation before restarting.');
 else if(!status.pending&&['LEARNING_STATE_CHANGED','SNAPSHOT_CHANGED_BEFORE_DISPATCH','CANDIDATE_EXPIRED'].includes(status.error))message=active?'':ui('No current suggestion.');
 else if(!status.pending&&status.error)message=ui('Coaching is unavailable. See Diagnostics for details.');
 else if(status.pending)message=active?'':ui('Preparing a suggestion…');
 else if(active)message='';
 else if(value.turns?.at(-1)?.transcript_status==='PARTIAL')message='Listening';
 else if(reasons.includes('UNCERTAIN_TRANSCRIPT_OR_SPEAKER'))message=status.transcription_evidence?.eligible&&status.role_pending?ui('Identifying speakers…'):current.stt_mode==='XAI_STT_LIVE_SERVICE'?'Coaching is waiting for verified transcription.':ui('Waiting for a clear transcript.');
 else if(current.recordingStopped&&status.decision!=='WAIT')message='Recording complete.';
 else if(reasons.includes('SEGMENT_NOT_FINAL'))message='Listening';
 else if(status.decision==='WAIT')message=ui('No current suggestion.');
 setText($('session-status'),ui(message));
 const interrupted=value.paused||paused||current.stopping||current.recordingStopped||current.recordingError;
 const normalCoaching=value.coach_mode==='REAL_LLM'&&!status.error&&!interrupted;
 $('session-status').hidden=!message||((current.guidedLayout||opening||preparedInView)&&normalCoaching);
 if(liveWorkspace){
   // The context rail sees only the same evidence admitted for presentation.
   const context=liveCoachContext(value,visibleCards);
   if(!plannedFrame(value))delete context.inquiryRoutes;
   const chat=value.parent_chat;
   liveWorkspace.update({...context,opening,guided:current.guidedLayout,sessionId:current.session_id,hasSuggestions,
     liveCardFirst:value.live_card_first===true,
     recordingClock:current.liveRecording?$('recording-clock').textContent:null,
     keepListening:!opening&&!hasSuggestions&&normalCoaching,
     chatEnabled:chat?.enabled===true,chatRevision:chat?.revision,chatPending:chat?.pending===true,
     messages:chat?.messages||[],chatHint:chat?.hint});
 }
 const health=value.coaching_health;
 $('coach-health').hidden=!health||value.coach_mode!=='REAL_LLM';
 if(health){
   setText($('coach-health-summary'),isKorean()
     ?`AI에 요청한 횟수 ${health.model_requests}회 · 화면에 표시한 제안 ${health.cards_displayed}개`
     :`${health.model_requests} model requests · ${health.cards_displayed} cards displayed`);
   const stage=({WORKING:'Working on guidance.',LISTENING:'Waiting for completed speech.',TRANSCRIPT_BLOCKED:'Speech has not passed the coaching confidence check.',ROLES_PENDING:'Still identifying who is guiding and who is exploring.',WAIT:'The coach chose not to intervene.',WITHHELD:'A decision was held before display.',ERROR:'Coaching encountered an error.',DISPLAYED:'Guidance reached the screen.',AWAITING_DISPLAY:'Guidance is ready; display confirmation is pending.'})[health.stage]||health.stage;
   const preparation=value.session_preparation;
   const last=health.last_error||health.last_reason_codes?.join(', ')||health.transcript_gate||ui('No decision yet');
   const prepared=preparation?(isKorean()
     ?` 추가 질문 준비 상태: ${preparation.status}${preparation.in_use?' · 코칭에 사용 가능':''}`
     :` Extra directions: ${preparation.status}${preparation.in_use?' · available to the coach':''}.`):'';
   setText($('coach-health-detail'),isKorean()
     ?`${ui(stage)} · 확정 발언 ${health.final_turns}개 중 ${health.eligible_turns}개 사용 가능 · 역할 확인 ${health.turns_with_roles}개 · 응답 ${health.model_responses}회 · 오류 ${health.model_errors}회 · 최근 결과: ${last}.${prepared}`
     :`${stage} Usable turns: ${health.eligible_turns}/${health.final_turns}. Turns with roles: ${health.turns_with_roles}. Responses: ${health.model_responses}. Errors: ${health.model_errors}. Last result: ${last}.${prepared}`);
 }
 // A late scope check can hold a replacement without disturbing the card
 // already on screen. A retirement arrives as an explicit null instead.
 if(!stack&&pendingPaint)return;
 const showSource=(ref,button)=>run(async()=>{
   const record=await api('/family/source',{record_id:ref.source_id,revision:ref.revision});
   if(session===current&&button.isConnected)button.replaceWith(el('p',record.text,'source-text'));
 });
 const evidence=value.guidance_evidence||value.turns||[];
 setText($('coach-heading'),liveWorkspace&&visibleCards.length>1?`${ui('Talking points')} (${visibleCards.length})`:ui('Talking points'));
 if(!Array.isArray(routeView)&&$('coaching').dataset.inquiryBoard){
   $('coaching').replaceChildren();
   delete $('coaching').dataset.inquiryBoard;
   lastGuidance=null;
 }
 if(Array.isArray(routeView)){
   renderInquiryTracks($('coaching'),routeView,visibleCards,evidence,showSource,value.guidance_glance,status.pending,duplicateOpening,
     {latest:value.live_card_first?active?.display_id:null, prioritize:value.live_card_first===true});
   lastGuidance=active?.display_id||null;
 }else if(stack){
   renderTalkingPointStack($('coaching'),visibleCards,evidence,showSource,value.guidance_glance,status.pending);
   lastGuidance=active?.display_id||null;
 }else if(active?.guidance&&active.display_id!==lastGuidance){
   lastGuidance=active.display_id;
   renderTalkingPoint($('coaching'),active,evidence,showSource,value.guidance_glance,status.pending);
 }
 if(!stack&&!Array.isArray(routeView)&&active?.guidance)updateTalkingPointContext($('coaching'),active,value.guidance_glance,status.pending);
 if(!stack&&!Array.isArray(routeView)&&lastGuidance&&value.presentation?.card===null){$('coaching').replaceChildren();lastGuidance=null;}
 // Restore the board only after reconciling the live slots, even for an empty
 // response. Persisted DOM may contain withdrawn or already-answered advice.
 $('live').removeAttribute('data-awaiting-foreground');
 const showTiming=!!active?.guidance&&payload.include_diagnostics!==false;
 $('card-timing').hidden=!showTiming;
 $('timing-explanation').hidden=!showTiming;
 if(showTiming)setText($('card-timing'),timingText(active,current.displayMeasurements[active.display_id]));
 const liveIds=new Set([...(stack||[]),...visibleCards].map(card=>card.display_id));
 const earlier=(value.delivered_cards||[]).filter(c=>c.guidance&&!c.invalidated&&!liveIds.has(c.display_id)).reverse();
 const previousId=!stack&&active&&value.guidance_glance?.display_id===active.display_id?value.guidance_glance.previous_display_id:null;
 setText($('coaching-history').querySelector('summary'),previousId?ui('What changed'):ui('Earlier points'));
 $('coaching-history').hidden=!(value.has_earlier_cards??earlier.length);
 const historyKey=payload.include_history===false?'':JSON.stringify([previousId,earlier]);
 if($('coaching-history-cards').dataset.version!==historyKey){
   $('coaching-history-cards').dataset.version=historyKey;
   $('coaching-history-cards').replaceChildren(...earlier.map(c=>{
     const item=el('article','','earlier-card');
     item.append(el('small',ui(c.display_id===previousId?'Previous wording':c.retirement_reason==='LIVE_CARD_AGED'?'From earlier in the conversation':'Earlier suggestion')),
       el('p',c.guidance.message));
     return item;
   }));
 }
 for(const card of visibleCards){
   if(card.delivery_status!=='ISSUED'||document.hidden||current.renderAckIds.has(card.display_id))continue;
   cardPaints.schedule(card.display_id,async()=>{
     let acknowledged=false;
     try{
       if(session!==current||number!==requestNumber||document.hidden||current.renderAckIds.has(card.display_id))return;
       const point=()=>[...$('coaching').querySelectorAll('.talking-point')].find(node=>node.dataset.displayId===card.display_id);
       const painted=point();
       if(!painted||!$('coaching').getClientRects().length)return;
       const leadVisibility=guidanceVisibility(painted.querySelector('.talking-point-lead'));
       if(card.buffered_while_hidden&&leadVisibility==='ABSENT')return;
       if(!current.paintedIds.has(card.display_id)){
         current.paintedIds.add(card.display_id);
         const now=performance.now();
         const measured=paintMeasurement(card,current.audioClocks,now,current.serverClock)||
           {display_id:card.display_id,painted_at:now,basis:'BROWSER_PAINT_WITHOUT_ALIGNED_SPEECH_CLOCK'};
         measured.lead_visibility_at_first_paint=leadVisibility;
         measured.lead_visible_at_first_paint=measured.lead_visibility_at_first_paint==='FULL';
         measured.glance_30s={status:'UNOBSERVED'};
         current.displayMeasurements[card.display_id]=measured;
         setTimeout(()=>{
           const after=Math.round(performance.now()-now);
           if(session!==current||document.hidden||after>32000)return;
           measured.glance_30s={status:guidanceVisibility(point()?.querySelector('.talking-point-lead')),
                                observed_after_ms:after};
         },30000);
       }
       current.renderAckIds.add(card.display_id);
       const sample=current.displayMeasurements[card.display_id];
       await api('/guidance/rendered',{session_id:current.session_id,display_id:card.display_id,client_kind:'BROWSER',
         ...(Number.isFinite(sample?.estimated_child_audio_end_to_paint_ms) && {browser_paint:{
           turn_id:sample.cited_child_turn_id,estimated_child_audio_end_to_paint_ms:sample.estimated_child_audio_end_to_paint_ms}})});
       acknowledged=true;
       if(current.recordingStopped&&session===current)await readView();
     }catch{
       // A stale or interrupted acknowledgement may be retried by the next live view.
     }finally{
       if(!acknowledged)current.renderAckIds.delete(card.display_id);
     }
   });
 }
}
for(const id of ['coach-diagnostics','coaching-history']){
 $(id).ontoggle=()=>{
   if(companionRecording&&session&&$(id).open)void readView().catch(()=>{});
 };
}

function renderComparison(value){
 comparisonResult=value;
 const problem=session?.recordingError||(value.errors||[]).map(e=>e.code).join(', ');
 $('comparison-error').textContent=problem?`Incomplete comparison: ${problem}`:'';
 $('comparison-error').hidden=!problem;
 for(const name of ['xai','moonshine']){
   const provider=value.providers[name];
   if(!provider){$(name+'-state').textContent='Ready to listen';continue;}
   const status=({LISTENING:'Listening',COMPLETE:'Finished',ERROR:'Transcription failed',CANCELLED:'Capture stopped early'})[provider.status]||provider.status;
   $(name+'-state').textContent=`${status} · ${provider.backlog_seconds.toFixed(1)}s queued`+(provider.final_delay_median_ms===null?'':` · median final delay ${(provider.final_delay_median_ms/1000).toFixed(1)}s`);
   const version=JSON.stringify(provider.turns);
   if(version===comparisonVersions[name])continue;
   comparisonVersions[name]=version;
   const panel=$(name+'-transcript');
   const scrollTop=panel.scrollTop;
   panel.replaceChildren(...[...provider.turns].reverse().map(turn=>{
     const row=el('div','',turn.final?'session-turn':'session-turn provisional');
     row.append(el('small',turn.final?'Final':'Transcribing'));
     const text=el('p');
     for(const part of transcriptParts(turn)){
       const visible=readableTranscript(part.text);
       if(!visible)continue;
       const span=el('span');
       if(part.speaker!==null)span.append(el('small',`Speaker ${part.speaker+1}: `));
       span.append(document.createTextNode(visible+' '));text.append(span);
     }
     row.append(text);
     return row;
   }).filter(row=>row.lastChild.textContent));
   panel.scrollTop=scrollTop;
 }
 const stopped=session?.recordingStopped&&!session?.finishingRecording;
 const complete=value.comparison_status==='COMPLETE';
 const status=complete?'Finished':stopped?'Incomplete — not a valid completed comparison':'In progress';
 $('comparison-metrics').textContent=`${status}\nAudio received: ${value.audio_seconds.toFixed(1)}s\nIdentical processed audio: ${value.identical_input?'confirmed by matching hashes':stopped?'not confirmed':'pending finalization'}\nAverage input: ${value.rms_dbfs??'—'} dBFS · loudest chunk: ${value.peak_chunk_rms_dbfs??'—'} dBFS · clipped samples: ${value.clipped_percent??0}%\nAudio arrival lag: ${((value.arrival_lag_ms||0)/1000).toFixed(1)}s · maximum ${((value.max_arrival_lag_ms||0)/1000).toFixed(1)}s\nBackend CPU: ${value.app_cpu_core_percent??0}% of one core`;
 $('comparison-export').hidden=!session?.recordingStopped||session?.finishingRecording===true;
}

$('comparison-export').onclick=()=>{
 if(!comparisonResult||!session?.recordingStopped||session?.finishingRecording)return;
 const blob=new Blob([JSON.stringify({schema_version:'transcription.comparison.v1.1',...comparisonResult,
   client_error:session.recordingError||null,capture_diagnostics:session.captureDiagnostics||[],human_review:'NOT_REVIEWED'},null,2)],{type:'application/json'});
 const url=URL.createObjectURL(blob),link=el('a');link.href=url;link.download='agora-transcription-comparison.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
};

function postTextTurn(current,role,text){
  const elapsed=Math.max(0,Math.floor(performance.now()-sessionEpoch)-20);
  return api('/events',{
    schema_version:'guided.turn.v1',session_id:current.session_id,event_id:crypto.randomUUID(),
    event_type:'TRANSCRIPT_FINAL',turn_id:crypto.randomUUID(),transcript_version:1,
    speaker:role,speaker_id:role.toLowerCase(),role_source:'MANUAL_INPUT',text,
    start_ms:elapsed,end_ms:elapsed,source:'PARENT_ENTERED_TEXT',
    input_kind:'SYNTHETIC_TEXT',timing_source:'SYNTHETIC',asr_confidence:1,
    speaker_confidence:null,overlap_ms:null,word_timings:[],
  });
}

function renderRecordingStatus(current){
  const recordingActive=current.liveRecording && current.recordingStartedAt!==null &&
    !current.recordingStopped && !current.stopping && !paused;
  $('live-tab-tip').hidden=!(recordingActive && current.coach_mode==='REAL_LLM');
  screenWakeLock.setActive(Boolean(recordingActive));
  if(!current.liveRecording)return;
  $('coaching').hidden=!!(current.connectionInterrupted&&paused);
  const active=current.recordingStartedAt!==null;
  const seconds=Math.floor((current.recordedMs+(active?performance.now()-current.recordingStartedAt:0))/1000);
  $('recording-indicator').dataset.active=String(active);
  setText($('recording-indicator'),active?ui('Recording'):current.finishingRecording?ui('Finishing…'):current.recordingStopped?ui('Stopped'):paused?ui('Paused'):ui('Opening microphone…'));
  setText($('recording-clock'),`${Math.floor(seconds/60)}:${String(seconds%60).padStart(2,'0')}`);
  const notice=current.recordingStopped&&current.reachedRecordingLimit&&!current.finishingRecording?
    ui('The 15-minute recording is complete. End the conversation when you’re ready.'):current.recordingStopped?'':paused&&current.speakerContextHeld
    ?ui('Microphone off. Speaker labels are kept for up to two minutes.'):current.speakerNotice||'';
  setText($('speaker-continuity'),notice);
  $('speaker-continuity').hidden=!notice;
  if(companionRecording){
    const error=current.recordingError||'';
    setText($('capture-error'),ui(error));
    $('capture-error').hidden=!error;
  }
}

async function startLiveMicrophone(){
  const current=session;
  const generation=current.micGeneration||0;
  const canStart=()=>session===current&&!current.stopping&&!document.hidden&&generation===(current.micGeneration||0);
  const audioClock={stream_id:null,audio_origin_ms:null,first_sample_at:null,frames:0,max_drift_ms:0};
  const active=new LiveAudioCapture(api,{sessionId:current.session_id,speaker:'AUTO',compactResponse:true,
    ...(current.stt_mode==='SONIOX_STT_LIVE_SERVICE'?{batchBytes:6400}:{}),onResult:result=>{
      if(Number.isFinite(result.stream?.audio_origin_ms))audioClock.audio_origin_ms=result.stream.audio_origin_ms;
      if(result.stream?.speaker_namespace&&!audioClock.speaker_namespace){
        audioClock.speaker_namespace=result.stream.speaker_namespace;
        if(current.speakerNamespace && current.speakerNamespace!==audioClock.speaker_namespace){
          current.speakerNotice=ui('Transcription reconnected. Identifying speakers again.');
        }else current.speakerNotice='';
        current.speakerNamespace=audioClock.speaker_namespace;
      }
      const revision=result.presentation_revision;
      if(session===current&&!document.hidden&&Number.isInteger(revision)&&
          revision>Math.max(current.announcedPresentationRevision||0,current.presentationRevision||0)){
        current.announcedPresentationRevision=revision;
        void pollSession(current);
      }
    },
    onError:error=>{
      if(session!==current)return;
      current.recordingError=error.message;
      if(capture===active)void run(()=>interruptRecording(current));
    },onLimit:()=>{
      if(session===current&&capture===active)void run(()=>stopAtRecordingLimit(current));
    }});
  const source=new BrowserMicrophone(buffer=>{
    if(active.state==='open'){
      const now=performance.now(),frames=buffer.data.byteLength/2;
      audioClock.first_sample_at??=now-frames/16;
      audioClock.frames+=frames;
      audioClock.max_drift_ms=Math.max(audioClock.max_drift_ms,Math.abs(now-audioClock.first_sample_at-audioClock.frames/16));
    }
    try{active.push(buffer,performance.now());}finally{new Uint8Array(buffer.data).fill(0);}
  },()=>{
    if(session!==current||mic!==source)return;
    current.recordingError=ui('Microphone disconnected.');
    void run(()=>interruptRecording(current));
  },{deviceId:$('recording-device').value,noiseSuppression:$('recording-noise').checked,onLevel:(db)=>{
    $('input-level').value=db;
    setText($('input-level-text'),db<-45?ui('Quiet input'):db>-3?ui('Loud input'):ui('Microphone active'));
  }});
  try{
    await source.start();
    current.captureDiagnostics??=[];
    current.captureDiagnostics.push(source.diagnostics);
    if(!canStart())throw Error('Recording was interrupted before the microphone was ready.');
    await active.start();
    audioClock.stream_id=active.id;current.audioClocks.push(audioClock);
    source.diagnostics.stream_start_frame=source.diagnostics.frames;
    if(!canStart())throw Error('Recording was interrupted before the microphone was ready.');
    capture=active;
    mic=source;
    current.recordingStartedAt=performance.now();
    if((companionRecording?.recording_library||library)?.family_voice){
      try{localStorage.setItem('agora.first-recording','started');}catch{}
    }
    renderRecordingStatus(current);
  }catch(error){
    await source.stop();
    if(active.state!=='new')await active.cancel().catch(()=>{});
    if(error.name==='NotAllowedError')throw Error('Allow microphone access in your browser, then select Resume.');
    if(error.name==='NotFoundError')throw Error('Connect a microphone and try again.');
    throw error;
  }
}

function finishLiveRecording(){
  const current=session;
  if(!current?.liveRecording||current.stopping)return;
  if(current.finishPromise)return current.finishPromise;
  if(current.recordingStopped)return;
  current.finishPromise=finishCapture(current);
  return current.finishPromise;
}
async function finishCapture(current){
  current.recordingStopped=true;
  current.finishingRecording=true;
  $('pause').hidden=true;
  $('end').disabled=true;
  try{
    await stopMicrophone();
    if(current.parkedStreamId){
      await api('/stream/cancel',{session_id:current.session_id,stream_id:current.parkedStreamId});
      current.parkedStreamId=null;
    }
  }catch(error){
    current.recordingError=error.message;
    throw error;
  }finally{
    // Always refresh after failure too; never export a stale LISTENING snapshot
    // as the result of a completed stop.
    await readView().catch(()=>{current.recordingError||='Could not retrieve the final capture state.';});
    current.finishingRecording=false;
    renderRecordingStatus(current);
    $('recording-export').hidden=!!comparisonResult;
    if(comparisonResult)renderComparison(comparisonResult);
    $('end').textContent=current.guidedLayout&&current.endWithRecording?ui('End conversation'):
      current.session_review_available?ui('End & review'):companionRecording?ui('Back to ideas'):'New conversation';
    $('end').disabled=false;
  }
}

// Interruption can pause capture and work, but only the parent's action can end
// the session. Send the keepalive before awaiting local audio teardown.
function interruptRecording(current){
 if(session!==current||current.stopping||current.recordingStopped)return;
 current.micGeneration=(current.micGeneration||0)+1;
 if(current.interruption)return current.interruption;
 paused=true;
 requestNumber++;
 $('pause').textContent=ui('Resume');$('pause').disabled=true;
 const local=stopMicrophone(true);
 current.needsPauseSync=true;
 const remote=api('/control',{session_id:current.session_id,action:'pause'},{},{keepalive:true})
   .then(()=>{current.needsPauseSync=false;});
 const held=current.parkedStreamId;
 const release=held&&api('/stream/cancel',{session_id:current.session_id,stream_id:held},{},{keepalive:true});
 current.parkedStreamId=null;
 current.interruption=Promise.allSettled([local,remote,release]).then(results=>{
   const failure=results.find(row=>row.status==='rejected');
   if(failure)throw failure.reason;
 }).finally(()=>{
   delete current.interruption;
   if(session===current&&!current.stopping){$('pause').disabled=false;renderRecordingStatus(current);}
 });
 return current.interruption;
}

function setTranscriptionOnlyOffer(offer){
 transcriptionOnlyOffered=offer;
 const config=companionRecording?.recording_library||library;
 const coach=config?.coach_available&&$('recording-coach').checked;
 const review=config?.session_review_available&&$('recording-review').checked;
 setText($('recording-start-mode'),offer?'':ui(coach?'Live coaching on':'Live coaching off')+' · '+ui(review?'Review on':'Review off'));
 if(!$('start-recording').disabled){
   setText($('recording-start-label'),ui(offer?'Start with transcription only':'Start recording'));
 }
}
async function stopAtRecordingLimit(current){
 if(current.recordingStopped||current.stopping)return;
 current.reachedRecordingLimit=true;
 current.interruption=finishLiveRecording().finally(async()=>{
   if(session===current&&!current.stopping){
     await api('/control',{session_id:current.session_id,action:'pause'});
     paused=true;
   }
 }).finally(()=>{delete current.interruption;});
 return current.interruption;
}

async function checkCoachingConnection(){
  $('check-coaching').disabled=true;
  $('coaching-connection-status').textContent=ui('Checking coaching connection…');
  try{
    const result=await api('/family/coaching-readiness');
    $('coaching-connection-status').textContent=ui(result.message);
    if(result.enabled)setTranscriptionOnlyOffer(false);
    return result;
  }catch(error){
    $('coaching-connection-status').textContent=ui('Could not check the coaching connection. Try again.');
    throw error;
  }finally{$('check-coaching').disabled=false;}
}
function recordingReadiness(preview,{forStart=false,checkCoach=true}={}){
 const cached=preview.readiness;
 if(cached&&(!checkCoach||cached.checkCoach)&&Date.now()-cached.at<15_000&&
     (!forStart||!cached.result||cached.result.audio.enabled&&(!checkCoach||cached.result.coaching?.enabled))){
   return cached.pending;
 }
 const probe={at:Date.now(),checkCoach,result:null};
 preview.readiness=probe;
 probe.pending=api('/family/recording-readiness',{coaching:checkCoach})
   .then(result=>{probe.result=result;return result;})
   .catch(error=>{if(preview.readiness===probe)preview.readiness=null;throw error;});
 return probe.pending;
}
$('check-coaching').onclick=()=>run(checkCoachingConnection);

$('recording-form').onsubmit=event=>{
  event.preventDefault();
  void run(async()=>{
    if(session||$('recording-form').inert||$('start-recording').disabled||!$('recording-form').reportValidity())return;
    requireMicrophoneOrigin();
    const recordingLibrary=companionRecording?.recording_library||library;
    if(recordingLibrary.uses_recording_preferences&&!recordingLibrary.recording_preferences)return;
    const inline=companionRecording&&$('recording-form').parentElement!==recordingFormHome;
    const starting=inline?companionRecording:null;
    if(starting)starting.starting=true;
    const enabledOptions=[...$('recording-form').querySelectorAll('input:not(:disabled), select:not(:disabled)')];
    for(const option of enabledOptions)option.disabled=true;
    $('start-recording').disabled=true;
    $('back-to-companion').disabled=true;
    $('pause').disabled=true;
    $('end').disabled=true;
    try{
      setText($('recording-start-label'),ui('Connecting…'));
      if(transcriptionOnlyOffered){
        $('recording-coach').checked=false;
        $('recording-knowledge').checked=false;
        $('recording-review').checked=false;
        $('recording-coach').onchange?.();
      }
      const needCoach=recordingLibrary.coach_available&&$('recording-coach').checked||
        recordingLibrary.session_review_available&&$('recording-review').checked;
      if(inline){
        const ready=await recordingReadiness(companionRecording,{forStart:true,checkCoach:Boolean(needCoach)});
        if(!ready.audio.enabled)throw Error(ready.audio.message);
        if(needCoach&&!ready.coaching?.enabled){
          setTranscriptionOnlyOffer(true);
          throw Error(ui('Coaching and review couldn’t connect. You can still transcribe this conversation.'));
        }
      }else if(needCoach){
        let coach;
        try{coach=await checkCoachingConnection();}catch(error){if(!recordingLibrary.family_voice)throw error;}
        if(!coach?.enabled){
          if(!recordingLibrary.family_voice)throw Error(coach.message);
          setTranscriptionOnlyOffer(true);
          throw Error(ui('Coaching and review couldn’t connect. You can still transcribe this conversation.'));
        }
      }
      if(!inline){
        const readiness=await api('/family/audio-readiness',{verify:true});
        if(!readiness.enabled)throw Error(readiness.message);
      }
      if(starting&&(companionRecording!==starting||$('recording-form').inert))return;
      await start(false,'ADULT_AUDIO');
      await startLiveMicrophone();
    }catch(error){
      if(session?.liveRecording){session.recordingError=error.message;await interruptRecording(session);}
      throw error;
    }finally{
      if(starting)starting.starting=false;
      for(const option of enabledOptions)option.disabled=false;
      if(!$('recording-coach').checked)$('recording-knowledge').disabled=true;
      $('start-recording').disabled=false;
      setTranscriptionOnlyOffer(transcriptionOnlyOffered);
      $('back-to-companion').disabled=false;
      $('pause').disabled=false;
      $('end').disabled=false;
    }
  });
};

async function saveRecording(){
  const recording=session||finishedReview?.session;
  if(!recording?.recordingStopped||recording.finishingRecording)return;
  const data=await api('/recording/export',{session_id:recording.session_id});
  data.capture_diagnostics=recording.captureDiagnostics||[];
  data.browser_display_measurements=Object.values(recording.displayMeasurements);
  data.browser_audio_clocks=recording.audioClocks;
  data.browser_transcription_measurements=transcriptionMeasurements(data.events,recording.audioClocks,recording.serverClock);
  data.client_error=recording.recordingError||null;
  if(data.client_error)data.status='INCOMPLETE';
  const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));
 const link=document.createElement('a');link.href=url;link.download=data.coaching?.mode==='REAL_LLM'?'agora-live-coaching-review.json':'agora-transcription-review.json';link.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}
$('recording-export').onclick=()=>run(saveRecording);
$('save-reviewed-recording').onclick=()=>run(saveRecording);

async function listMicrophones(){
 const select=$('recording-device'),selected=select.value;
 try{
   const devices=await navigator.mediaDevices.enumerateDevices();
   select.replaceChildren(new Option(ui('System default microphone'),''));
   devices.filter(d=>d.kind==='audioinput'&&d.deviceId&&d.deviceId!=='default').forEach((d,i)=>select.add(new Option(d.label||`${ui('Microphone')} ${i+1}`,d.deviceId)));
   if([...select.options].some(o=>o.value===selected))select.value=selected;
 }catch{/* Device labels may remain private until the user grants permission. */}
}
$('recording-settings').ontoggle=()=>{
 if($('recording-settings').open)void listMicrophones();
};
if(!companionEntry)void listMicrophones();

$('turn-form').onsubmit=e=>{e.preventDefault();void run(async()=>{
 await postTextTurn(session,$('turn-role').value,$('turn-text').value);
 $('turn-text').value='';await readView();
 });};
async function togglePause(discard=false){
 const current=session;
 if(!current||current.stopping||current.recordingStopped||$('pause').disabled)return;
 const resume=paused;
 if(resume&&navigator.onLine===false){
   current.recordingError=ui('Connection lost. Recording is paused.');
   renderRecordingStatus(current);
   return;
 }
 const generation=current.micGeneration||0;
 $('pause').disabled=true;
 $('end').disabled=true;
 try{
   const hold=!discard&&!resume&&current.stt_mode==='SONIOX_STT_LIVE_SERVICE'&&current.liveRecording;
   const streamToHold=hold?capture?.id:null;
   let pauseError;
   try{await stopMicrophone(discard,hold);}catch(error){pauseError=error;}
   if(streamToHold)current.parkedStreamId=streamToHold;
   if(document.hidden||generation!==(current.micGeneration||0)){await interruptRecording(current);return;}
   if(resume&&current.needsPauseSync){
     await api('/control',{session_id:current.session_id,action:'pause'});
     current.needsPauseSync=false;
   }
   const value=await api('/control',{session_id:current.session_id,action:resume?'resume':'pause'});
   if(document.hidden||generation!==(current.micGeneration||0)){await interruptRecording(current);return;}
   paused=value.paused;requestNumber++;$('pause').textContent=paused?ui('Resume'):ui('Pause');
   if(current.liveRecording&&!paused){
     try{await startLiveMicrophone();current.parkedStreamId=null;current.connectionInterrupted=false;current.recordingError='';}
     catch(error){
       paused=true;
       $('pause').textContent=ui('Resume');
       current.recordingError=error.message;
       renderRecordingStatus(current);
       current.needsPauseSync=true;
       await api('/control',{session_id:current.session_id,action:'pause'}).then(()=>{current.needsPauseSync=false;},()=>{});
       throw error;
     }
   }
   await readView();
   if(pauseError)throw pauseError;
 }catch(error){
   if(session===current&&current.liveRecording&&!mic){
     paused=true;
     $('pause').textContent=ui('Resume');
     current.recordingError||=error.message;
     renderRecordingStatus(current);
     current.needsPauseSync=true;
   }
   throw error;
 }finally{$('pause').disabled=false;$('end').disabled=false;}
}
$('pause').onclick=()=>run(togglePause);
function closeSessionReview(){
 familyMemory.close();
 finishedReview=null;
 $('session-review').hidden=true;
 $('session-review-content').replaceChildren();
 $('session-review-status').textContent='';
 $('request-session-review').disabled=false;
 $('request-session-review').hidden=false;
 $('conversation-setup').hidden=!!session;
}

function openSessionReview(current){
 finishedReview={session:current};
 familyMemory.review(current);
 $('conversation-setup').hidden=true;
 $('session-review').hidden=false;
 setText($('session-review-heading'),ui('After the conversation'));
 const title=current.session_brief?.title||current.topic;
 setText($('session-review-topic'),title||'');
 $('session-review-topic').hidden=!title;
 setText($('close-session-review'),ui(companionRecording?.project?'Back to project':companionRecording?'Back to questions':'Done'));
 $('save-reviewed-recording').hidden=!current.liveRecording;
 $('session-review-status').textContent=ui(current.recordingError||'');
 $('session-review-heading').focus();
 if(current.liveRecording&&current.context_consent_active)void run(requestSessionReview);
}

$('close-session-review').onclick=()=>run(async()=>{
 const review=finishedReview;
 if(!review||$('close-session-review').disabled)return;
 $('close-session-review').disabled=true;
 try{
   if(review.session.liveRecording){
     await api('/control',{session_id:review.session.session_id,action:'discard'});
     closeSessionReview();
     if(companionRecording)returnToCompanion();
   }else{
     closeSessionReview();await load();show('history');
   }
 }finally{$('close-session-review').disabled=false;}
});

async function planFromReview(review, button){
 if(finishedReview!==review||button.disabled)return;
 const status=$('session-review-status');
 button.disabled=true;
 status.textContent=ui('Opening the next plan…');
 try{
   const {choice}=await api('/session/review/plan',{session_id:review.session.session_id,section:'revisit'});
   if(finishedReview!==review)return;
   if(!companionApp){show('companion');await showCompanion();}
   if(!await companionApp?.review(choice))throw Error('This follow-up is no longer available.');
   if(finishedReview!==review)return;
   closeSessionReview();
   if(companionRecording)returnToCompanion({toProject:false});
   else show('companion');
   requestAnimationFrame(()=>$('companion-root').querySelector('.agora-plan-bar')?.focus({preventScroll:true}));
 }catch(error){
   if(finishedReview!==review)return;
   show('conversation');
   status.textContent=ui(error.message);
 }finally{
   button.disabled=false;
 }
}

async function requestSessionReview(){
 const review=finishedReview;
 if(!review||$('request-session-review').disabled)return;
 const button=$('request-session-review'), status=$('session-review-status');
 button.disabled=true;
 status.textContent=ui('Preparing your review…');
 try{
   while(finishedReview===review){
     let result;
     try{
       result=await api('/session/review',{session_id:review.session.session_id});
     }catch{
       if(finishedReview===review)status.textContent=ui('Couldn’t load the review. Check your connection and try again.');
       return;
     }
     if(finishedReview!==review)return;
     if(result.status==='PENDING'){await new Promise(resolve=>setTimeout(resolve,750));continue;}
     button.hidden=true;
     if(result.status!=='READY'){
       status.textContent=({
         INSUFFICIENT_EVIDENCE:ui('There isn’t enough clear speech for a review.'),
         FAILED:ui(library?.family_voice?'Couldn’t prepare a review. Your transcript is in Family history.':
           'Coaching could not be prepared for this conversation.'),
         UNAVAILABLE:ui('This conversation is no longer available for review.')
       })[result.status]||ui('Coaching is unavailable.');
       return;
     }
     const sections=[];
     const skills={CURIOSITY:'Curiosity',CREATIVITY:'Creativity',CRITICAL_THINKING:'Critical thinking',PERSISTENCE:'Persistence'};
     for(const [key,title] of [['child_moment','A moment from your child'],['keep_doing','What worked'],['try_next_time','Try next time'],['revisit','An idea to come back to']]){
       const point=result.sections[key];
       if(!point)continue;
       const section=el('section');
       section.append(el('h2',ui(title)),el('p',point.message));
       if(skills[point.skill])section.append(el('small',ui(skills[point.skill]),'muted'));
       const details=el('details');
       details.append(el('summary',ui('From your conversation')));
       for(const turn of point.evidence){
         const seconds=Math.floor(turn.start_ms/1000);
         const time=`${Math.floor(seconds/60)}:${String(seconds%60).padStart(2,'0')}`;
         const role=review.session.liveRecording&&key!=='child_moment'?'':
           ({PARENT:' · '+ui('Parent'), CHILD:' · '+ui('Child')})[turn.speaker]||'';
         const quote=el('blockquote',turn.text);
         quote.prepend(el('small',time+role));
         details.append(quote);
       }
       section.append(details);
       if(review.session.context_consent_active)familyMemory.addDecision(section,key,point,review);
       if(key==='revisit'&&companionEntry&&library?.companion_pilot&&result.can_plan_follow_up){
         const nextPlan=el('button',ui('Plan a follow-up'),'secondary');
         nextPlan.type='button';
         nextPlan.onclick=()=>void planFromReview(review,nextPlan);
         section.append(nextPlan);
       }
       sections.push(section);
     }
     $('session-review-content').replaceChildren(...sections);
     setText($('session-review-heading'),ui('See how it went'));
     $('session-review-heading').focus({preventScroll:true});
     status.textContent=result.incomplete_recording||result.usable_turns<result.completed_turns
       ?ui('This review uses the clear portions of the transcript. Some speech was unavailable.') : '';
     return;
   }
 }finally{
   if(finishedReview===review)button.disabled=false;
 }
}
$('request-session-review').onclick=()=>void run(requestSessionReview);

async function loadProjectIdeas(current){
 const status=$('live-project-status'), select=$('live-project-turn'), form=$('live-project-form');
 status.textContent=ui('Finding what your child said…');
 form.hidden=true;
 try{
   const result=await api('/family/project/conversation-ideas',{session_id:current.session_id});
   if(session!==current)return;
   current.projectSaved=!!result.project_id;
   current.projectIdeas=result.turns;
   select.replaceChildren(new Option(ui('Choose their words'),''),...result.turns.map(turn=>new Option(turn.text,turn.source_id)));
   $('live-project-quote').textContent='';
   $('live-project-quote').hidden=true;
   status.textContent=result.project_id?ui('Saved in Projects. You can keep talking.'):
     result.active_project_id?ui('Finish or pause this child’s current project first.'):
     result.turns.length?'':ui('No clear words from your child yet. Try again after they speak.');
   form.hidden=!!result.project_id||!result.turns.length;
 }catch(error){
   if(session===current)status.textContent=projectMessage(error.message);
 }
}

function projectMessage(code){
 if(code==='PROJECT_IDEA_CHANGED')return ui('Those words changed. Choose the idea again.');
 if(code==='PROJECT_ALREADY_STARTED')return ui('This conversation already has a project.');
 if(code==='PROJECT_ALREADY_ACTIVE')return ui('Finish or pause this child’s current project first.');
 return ui('Could not save this change. Try again.');
}

$('live-project').ontoggle=()=>{
 if(session&&$('live-project').open&&!session.projectSaving)void loadProjectIdeas(session);
};
$('live-project-turn').onchange=event=>{
 const text=session?.projectIdeas?.find(turn=>turn.source_id===event.target.value)?.text||'';
 $('live-project-quote').textContent=text;
 $('live-project-quote').hidden=!text;
};
$('live-project-form').onsubmit=async event=>{
 event.preventDefault();
 const current=session, form=$('live-project-form'), status=$('live-project-status');
 const turn=current?.projectIdeas?.find(idea=>idea.source_id===$('live-project-turn').value);
 if(!current||!turn||current.stopping||current.projectSaving||current.projectSaved)return;
 const button=form.querySelector('button');
 current.projectSaving=true;
 button.disabled=true;
 try{
   await api('/family/project/from-conversation',{session_id:current.session_id,
     source_id:turn.source_id,revision:turn.revision,goal:$('live-project-goal').value.trim(),
     finish_when:$('live-project-finish').value.trim()});
   if(session!==current)return;
   current.projectSaved=true;
   form.hidden=true;
   status.textContent=ui('Saved in Projects. You can keep talking.');
 }catch(error){
   if(session!==current)return;
   if(error.message==='PROJECT_IDEA_CHANGED'||error.message==='PROJECT_ALREADY_STARTED')await loadProjectIdeas(current);
   if(!current.projectSaved)status.textContent=projectMessage(error.message);
 }finally{
   button.disabled=false;
   current.projectSaving=false;
 }
};

async function endSession(showReview=false){
 const current=session;
 if(!current||current.stopping)return;
 current.stopping=true;
 let ended;
 try{
   await current.interruption?.catch(()=>{});
   await stopMicrophone(current.liveRecording);
   ended=await api('/control',{session_id:current.session_id,action:'end'});
 }catch(error){current.stopping=false;throw error;}
 session=null;requestNumber++;clearTimeout(poll);
 forgetLeftRecording(current.session_id);
 closeLiveWorkspace();
 comparisonResult=null;
 $('xai-transcript').replaceChildren();$('moonshine-transcript').replaceChildren();
 $('comparison-export').hidden=true;
 $('live').hidden=true;$('conversation-setup').hidden=false;
 $('coaching').replaceChildren();
 $('turns').replaceChildren();transcriptRows.clear();
 $('coaching-history-cards').replaceChildren();
 delete $('start-form').dataset.source;
 if(current.liveRecording){
   $('recording-form').reset();
   if(experience){conundrums.clear();conundrums.open();}
 }
 const reviewing=showReview&&ended.session_review_available;
 if(reviewing)openSessionReview(current);
 if(companionRecording?.recording_library.family_voice)await load();
 if(reviewing)return;
 if(companionRecording)returnToCompanion();
 else if(!current.liveRecording){await load();show(companionEntry&&library.companion_pilot?'companion':'history');}
 if(current.endingCaptureIncomplete){
   $('error').textContent=current.recordingError;
   $('error').hidden=false;
 }
}
$('end').onclick=()=>run(async()=>{
 const current=session;
 if(!current||current.stopping||current.parentEnding)return;
 current.parentEnding=true;
 try{
  const stoppingCapture=current.liveRecording&&!current.recordingStopped;
  if(current.liveRecording){
   await current.interruption?.catch(()=>{});
   if(stoppingCapture){
     try{await finishLiveRecording();}catch(error){
       if(!current.endWithRecording)throw error;
       current.endingCaptureIncomplete=true;
       current.recordingError=ui('Couldn’t finish transcribing the last words. The saved conversation is still available.');
     }
     if(!current.endWithRecording){
       await api('/control',{session_id:current.session_id,action:'pause'});
       paused=true;
       return;
     }
   }
  }
  if(session===current)await endSession(current.session_review_available||!current.liveRecording);
 }finally{
   current.parentEnding=false;
 }
});
$('export').onclick=()=>run(async()=>{const result=await api('/family/export');const raw=Uint8Array.from(atob(result.zip_base64),v=>v.charCodeAt(0)),url=URL.createObjectURL(new Blob([raw],{type:'application/zip'})),a=el('a');a.href=url;a.download=result.filename;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);});
$('revoke').onclick=()=>run(async()=>{if(!confirm(ui('Delete all saved transcripts and related records? New conversations will no longer be saved.')))return;await stopMicrophone();await api('/family/setup',{context_consent_active:false});closeSessionReview();closeLiveWorkspace();session=null;requestNumber++;clearTimeout(poll);selected=null;await load();});
async function stopMicrophone(discard=false,pause=false){
 const source=mic;
 const active=capture;
 mic=null;
 capture=null;
 if(session?.liveRecording&&session.recordingStartedAt!==null){
   session.recordedMs+=performance.now()-session.recordingStartedAt;
   session.recordingStartedAt=null;
   renderRecordingStatus(session);
 }
 if(discard){
   // Do not flush more microphone audio after a lost device, hidden page or navigation.
   source?.media?.getTracks().forEach(track=>track.stop());
   const cleanup=await Promise.allSettled([source?.stop(),active?.cancel()]);
   const failure=cleanup.find(row=>row.status==='rejected');
   if(failure)throw failure.reason;
 }else{
   try{await source?.stop();}finally{await active?.finish({pause});}
 }
 for(const chunk of noteChunks)new Uint8Array(chunk).fill(0);
 noteChunks=[];noteFrames=0;clearTimeout(noteTimer);
 $('voice-note').textContent=ui('Record a voice note');$('listen').textContent=ui('Start live listening');
}
$('listen').onclick=()=>run(async()=>{
 if(mic){await stopMicrophone();return;}
 if(paused)throw Error('Resume the conversation first.');
 if(session.input_kind!=='ADULT_AUDIO')throw Error('Live audio remains paused for readiness verification. This conversation accepts text.');
 requireMicrophoneOrigin();
 capture=new LiveAudioCapture(api,{sessionId:session.session_id,speaker:'AUTO',compactResponse:true,onResult:()=>void readView(),onError:()=>void stopMicrophone(),onLimit:()=>void stopMicrophone()});await capture.start();mic=new BrowserMicrophone(buffer=>capture?.push(buffer,performance.now()));await mic.start();$('listen').textContent='Stop listening';
});
$('voice-note').onclick=()=>run(async()=>{
  if(mic && noteTimer){await mic.stop();mic=null;clearTimeout(noteTimer);noteTimer=null;const wav=voiceWav(noteChunks,noteFrames);noteChunks=[];noteFrames=0;await api('/family/voice-note',wav,{'X-Agora-Subject':$('note-person').value,'X-Agora-Note-Kind':$('note-kind').value});$('note-status').textContent=ui('Voice note saved.');$('voice-note').textContent=ui('Record a voice note');await load();return;}
 if(session)throw Error('Pause and finish the conversation before recording a separate parent note.');
  requireMicrophoneOrigin();
 const readiness=await api('/family/audio-readiness');if(!readiness.enabled)throw Error(readiness.message);
 noteChunks=[];noteFrames=0;mic=new BrowserMicrophone(buffer=>{noteChunks.push(buffer.data);noteFrames+=buffer.data.byteLength/2;});await mic.start();$('voice-note').textContent=ui('Finish voice note');noteTimer=setTimeout(()=>$('voice-note').click(),60000);
});
document.addEventListener('visibilitychange',()=>{
 const current=session;
 if(current&&!current.stopping){
   current.visibilityTime=Math.max(Date.now(),current.visibilityTime+1);
   if(document.hidden){
     ++viewRequest;
     clearTimeout(poll);
     current.pollingView?.abort();
     current.pollingView=null;
     cardPaints.clear();
     $('live').setAttribute('data-awaiting-foreground','');
     // Audio and the existing server worker keep running. A keepalive does
     // not depend on background timers. The return view fetches current text.
     void api('/session/view',{session_id:current.session_id,browser_hidden:true,
       visibility_time_ms:current.visibilityTime,include_turns:false,include_history:false,
       include_diagnostics:false},{},{keepalive:true}).catch(()=>{});
   }else if(current.recordingStopped){
     // The recording limit can be reached while away. No polling loop remains
     // in that case, but the final board still needs a fresh foreground view.
     void run(readView);
   }else void pollSession(current);
 }else if(document.hidden&&!current&&mic)void run(()=>stopMicrophone(true));
 if(!document.hidden&&!$('conversation').hidden&&!$('conversation-setup').hidden)refreshStartingPoints();
});
window.addEventListener('pagehide',()=>{
 if(session?.liveRecording&&!session.stopping){
   rememberLeftRecording(session);
   if(session.recordingStopped){
     void api('/control',{session_id:session.session_id,action:'pause'},{},{keepalive:true}).catch(()=>{});
   }else void interruptRecording(session)?.catch(()=>{});
 }
});
window.addEventListener('pageshow',event=>{
 if(event.persisted&&session?.liveRecording)forgetLeftRecording(session.session_id);
});
window.addEventListener('offline',()=>{
 const current=session;
 if(!current?.liveRecording||current.stopping||current.recordingStopped)return;
 current.connectionInterrupted=true;
 current.recordingError=ui('Connection lost. Recording is paused.');
 void interruptRecording(current)?.catch(()=>{});
 renderRecordingStatus(current);
});
window.addEventListener('online',()=>{
 const current=session;
 if(!current?.connectionInterrupted||!paused||current.stopping||current.recordingStopped)return;
 current.recordingError=ui('Select Resume to reconnect. The microphone is off.');
 renderRecordingStatus(current);
 void pollSession(current);
});

const loopback=location.hostname==='127.0.0.1';
const localKey=loopback&&location.hash.match(/^#local-key=([a-f0-9]{32})$/)?.[1];
if(localKey)history.replaceState(companionEntry?{agoraKey:localKey}:null,'',location.pathname+location.search);
const companionReloadKey=loopback&&companionEntry&&history.state?.agoraKey;
if(publicBeta){
 const panel=$('connect'), status=panel.querySelector('p');
 const lang=navigator.language.toLowerCase().startsWith('ko')?'ko':'en';
 status.setAttribute('role','status');
 setText(panel.querySelector('h1'),ui('Open Agora',lang));
 setText(status,ui('Opening your family space…',lang));
 void (async()=>{
   if(location.protocol==='http:'&&!window.isSecureContext){
     const secure=new URL(location.href);
     secure.protocol='https:';
     setText(status,ui('Use the secure link so your browser can open the microphone.',lang));
     const link=el('a',ui('Open the HTTPS link',lang));
     link.href=secure.href;
     panel.append(link);
     return;
   }
   try{
     // Serialize first visits from two tabs so they share the cookie set by the first response.
     const join=()=>api('/beta/join');
     const access=navigator.locks?await navigator.locks.request('agora-beta-join',join):await join();
     if(access.account_mode){
       accountDevice=await import('/account-device.mjs');
       accountDevice.watchAccountChanges();
       document.body.classList.add('account-signed-in');
       $('parent-account').hidden=false;
       $('beta-browser-support').hidden=true;
       const manifest=document.createElement('link');
       manifest.rel='manifest';manifest.href='/agora.webmanifest';document.head.append(manifest);
     }
     await load();
   }catch(error){
     setText(status,ui(error.status===403?'Allow cookies for this site and try again.':
       'Couldn’t open your family space. Check your connection and try again.',lang));
     const retry=el('button',ui('Try again',lang));
     retry.onclick=()=>location.reload();
     panel.append(retry);
   }
 })();
}else if(friendPilot){
 const form=$('connection'), field=$('key'), button=form.querySelector('button');
 const panel=$('connect'), status=panel.querySelector('p');
 const lang=navigator.language.toLowerCase().startsWith('ko')?'ko':'en';
 const message=copy=>setText(status,ui(copy,lang));
 const enterCode='Paste the access code you received.';
 const offline='Couldn’t open the invitation. Check your connection and reload this page.';
 form.hidden=true;
 status.setAttribute('role','status');
 setText(panel.querySelector('h1'),ui('Open Agora',lang));
 form.querySelector('label').firstChild.textContent=ui('Access code',lang);
 setText(button,ui('Open family space',lang));
 field.maxLength=128;
 message('Opening your family space…');
 form.onsubmit=async event=>{
   event.preventDefault();
   if(button.disabled)return;
   const code=field.value.trim();
   if(!/^[A-Za-z0-9_-]{43}$/.test(code)){
     message('Check that you pasted the full access code.');
     return;
   }
   button.disabled=true;
   message('Opening your family space…');
   try{
     await api('/pilot/accept',{invite:code});
     field.value='';
     await load();
   }catch(error){
     message(error.status===403?'Check the code, or reopen Agora in the browser you used to join.':offline);
   }finally{button.disabled=false;}
 };
 const invite=location.hash.match(/^#invite=([A-Za-z0-9_-]{43})$/)?.[1];
 void (async()=>{
   try{
     if(invite){
       try{await api('/pilot/accept',{invite});}
       catch(error){if(error.status!==403)throw error;}
       history.replaceState(null,'',location.pathname+location.search);
     }
     await load();
   }catch(error){
     message(error.status===403?enterCode:offline);
     form.hidden=false;
   }
 })();
}else if(localKey||companionReloadKey){
 key=localKey||companionReloadKey;
 $('connect').hidden=true;
 void run(async()=>{
   try{await load();}
   catch(error){
     $('connect').hidden=!!library;
     if(!library){
       $('connection').hidden=false;
       setText($('connect').querySelector('p'),ui('Enter the connection key from the Windows launcher.'));
     }
     throw error;
   }
 });
}else{
 setText($('connect').querySelector('p'),ui('Enter the connection key from the Windows launcher.'));
 $('connection').hidden=false;
}
