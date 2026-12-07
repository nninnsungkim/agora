import {ui, isKorean} from './pilot-text.mjs';
// Starting material stays separate from actual speech. Generation is explicit and previewed.
// A cached plan may lose its supporting evidence in another window while this one is away.
export function recheckPlanOnReturn(doc, {active, cover, verify, unavailable}) {
  const tab = doc.defaultView;
  let sequence = 0, covered = false, verifying = false, blurTimer;
  function conceal() {
    if (!covered && !active()) return;
    ++sequence; covered = true; verifying = false; cover(true);
  }
  async function reveal() {
    if (!covered || verifying || doc.hidden) return;
    const stamp = sequence;
    verifying = true;
    try { await verify(); }
    catch (error) { if (stamp === sequence) await unavailable(error); }
    finally {
      if (stamp === sequence) { covered = false; verifying = false; cover(false); }
    }
  }
  const visibility = () => { if (doc.hidden) conceal(); else void reveal(); };
  function blur() {
    tab.clearTimeout(blurTimer);
    // A preview iframe takes focus inside this document. Wait for focus to settle.
    blurTimer = tab.setTimeout(() => {
      if (doc.hidden || !doc.hasFocus()) conceal();
    }, 0);
  }
  doc.addEventListener('visibilitychange',visibility);
  tab.addEventListener('blur',blur); tab.addEventListener('focus',reveal);
  tab.addEventListener('pagehide',conceal); tab.addEventListener('pageshow',reveal);
  return {
    get sequence() { return sequence; },
    checkNow() { conceal(); return reveal(); },
    reset() { ++sequence; verifying = false; covered = false; cover(false); },
    dispose() {
      ++sequence;
      tab.clearTimeout(blurTimer);
      doc.removeEventListener('visibilitychange',visibility);
      tab.removeEventListener('blur',blur); tab.removeEventListener('focus',reveal);
      tab.removeEventListener('pagehide',conceal); tab.removeEventListener('pageshow',reveal);
    },
  };
}

function node(tag,text='',className=''){
  const value=document.createElement(tag);value.textContent=text;value.className=className;return value;
}
export function sourceUrl(href){
  if(typeof href!=='string'||!href)return null;
  let url;
  try{url=new URL(href);}catch{return null;}
  return url.protocol==='https:'&&!url.username&&!url.password ? url.href : null;
}
export function sourceLink(label,href){
  const url=sourceUrl(href);
  if(!url)return node('span',label);
  const link=node('a',label);
  link.href=url;link.target='_blank';link.rel='noopener noreferrer';
  return link;
}
const sourceDateFormat=new Intl.DateTimeFormat('en-US',{month:'short',day:'numeric',year:'numeric',timeZone:'UTC'});
export function appendSourceDate(container,publishedOn){
  if(typeof publishedOn!=='string'||!/^\d{4}-\d{2}-\d{2}$/.test(publishedOn))return;
  const date=new Date(publishedOn+'T00:00:00Z');
  if(!Number.isFinite(date.valueOf())||date.toISOString().slice(0,10)!==publishedOn)return;
  const time=node('time',sourceDateFormat.format(date));
  time.dateTime=publishedOn;
  container.append(' · ',time);
}
export function renderSessionGuide(container,value,expanded=false){
  const plan=value.session_guide;
  const guide=node('details','','parent-guide');
  guide.open=expanded;
  const duration=Number.isInteger(plan.minutes)&&plan.minutes>0?(isKorean()?` · 약 ${plan.minutes}분`:` · about ${plan.minutes} min`):'';
  guide.append(node('summary',ui('Session guide')+duration));
  if(plan.materials?.length){
    guide.append(node('p',ui('You’ll need:')+' '+plan.materials.join(', '),'muted'));
  }
  guide.append(node('h4',ui('Explore')),node('p',plan.explore,'parent-brief'),
    node('h4',ui('Wrap up')),node('p',plan.wrap_up,'parent-brief'));
  const source=value.source;
  if(source){
    const credit=node('p','','muted'),details=node('small');
    if(source.kind==='PRODUCT_REFERENCE'||source.kind==='BOOK_REFERENCE'){
      const label=source.kind==='BOOK_REFERENCE'?'Book reference ':'Product reference ';
      details.append(label,sourceLink(source.title,source.url));
    }else if(source.published_on){
      details.append(sourceLink(source.title,source.url),` · ${source.publisher}`);
      appendSourceDate(details,source.published_on);
    }else{
      const referenceOnly=source.rights_label==='Reference only';
      details.append(referenceOnly?'Inspired by ':'Adapted from ',sourceLink(source.title,source.url),` · ${source.publisher} · `,
        sourceLink(source.rights_label,source.rights_url));
    }
    if(source.adaptation)details.append(document.createElement('br'),source.adaptation);
    credit.append(details);
    guide.append(credit);
  }
  container.append(guide);
}
const RECOMMENDATION_CACHE_MS=10*60*1000;
const NEWS_RETRY_DELAYS=[1500,3500,7000];
export function mountConundrums(root,{api,onSelect,onBusy=()=>{},getChildId=()=>null,visibleCount=6}){
  let loaded=false,items=[],selected=null,brief=null,request=0,searchRequest=0,all=false;
  let recommendationKey=null,recommendationRequest=0,recommendationFreshUntil=0;
  let newsKey='',newsPoll=null;
  const recommendations=node('section');
  const readyHeading=node('h2','Ready to explore');readyHeading.tabIndex=-1;
  recommendations.append(readyHeading);
  const recommendationList=node('div','','conundrum-grid');
  const recommendationStatus=node('p','','muted');
  recommendationStatus.setAttribute('role','status');
  const news=node('div','','timely-recommendations');
  const newsList=node('div','','conundrum-grid');
  news.hidden=true;
  news.append(node('h3','From the news'),newsList);
  recommendations.append(recommendationList,news,recommendationStatus);
  const extra=node('details','','conundrum-picker');
  extra.hidden=true;
  const extraList=node('div','','conundrum-grid');
  extra.append(node('summary','Browse more starting points'),extraList);
  const guided=node('details','','conundrum-picker');
  guided.hidden=true;
  const guidedList=node('div','','conundrum-grid');
  guided.append(node('summary','Browse guided sessions'),guidedList);
  const panel=node('details','','conundrum-picker');
  panel.append(node('summary','Browse conundrums'));
  panel.append(node('p','A small decision with more than one way forward. Pick something your child wants to explore.','muted'));
  const form=node('form'),interestLabel=node('label','What are they into today?'),interest=node('input');
  interest.placeholder='Dinosaurs, Minecraft, drawing, space…';interest.maxLength=100;
  interestLabel.append(interest);
  const approachLabel=node('label','How would they like to begin?'),approach=node('select');
  for(const [value,label] of [['talk','Talk it through'],['draw','Sketch possibilities'],['try','Try a small test']])approach.add(new Option(label,value));
  approachLabel.append(approach);
  const find=node('button','Find challenges');form.append(interestLabel,approachLabel,find);panel.append(form);
  const status=node('p','','muted');status.setAttribute('role','status');
  const list=node('div','','conundrum-grid'),more=node('button','Browse all 100','secondary');more.type='button';
  const chosen=node('section','','conundrum-chosen');chosen.hidden=true;chosen.setAttribute('aria-live','polite');
  const creator=node('details','','conundrum-create');creator.open=true;
  creator.append(node('summary','Have something in mind?'));
  const createForm=node('form'),promptLabel=node('label'),promptCaption=node('span'),prompt=node('textarea');
  prompt.rows=2;prompt.maxLength=1200;prompt.minLength=1;prompt.required=true;
  promptLabel.append(promptCaption,prompt);
  const direct=node('button','Use my topic','secondary');direct.type='button';
  const generate=node('button','Create a session');generate.type='button';generate.disabled=true;
  const generationStatus=node('p','','muted');generationStatus.setAttribute('role','status');
  const preview=node('section','','conundrum-preview');preview.hidden=true;
  const actions=node('div','','actions');actions.append(generate,direct);createForm.append(promptLabel,actions);
  const editor=node('div');
  editor.append(createForm,node('small','Creating or revising a session uses your OpenAI credits.'),generationStatus,preview);
  creator.append(editor);
  function editorMode(revising){
    promptCaption.textContent=revising?'What would you like to change?':'What would you like to talk about?';
    prompt.placeholder=revising?'Make it shorter, add a game, use only things we already have…':
      'Rainy soccer, dinosaur tracks, a broken promise…';
    generate.textContent=revising?'Revise session':'Create a session';
    direct.hidden=revising;
  }
  editorMode(false);
  panel.append(status,list,more);root.append(chosen,recommendations,guided,creator,extra,panel);
  let generating=false,generationAvailable=false,catalogLoad=null;
  let initialDraft=null;
  function childScope(){
    const childId=getChildId();
    return childId?{child_id:childId}:{};
  }
  direct.onclick=async e=>{
    e.preventDefault();if(generating||!createForm.reportValidity())return;
    const ticket=++request;
    onBusy(true);direct.disabled=true;
    try{
      const result=await api('/session-ideas/topic',{prompt:prompt.value});
      if(ticket!==request)return;
      await chooseItem(result.item,generationStatus);
    }catch(e){if(ticket===request)generationStatus.textContent=e.message;}
    finally{if(ticket===request)onBusy(false);direct.disabled=false;}
  };
  prompt.oninput=()=>{
    clearPreview();
    if(brief?.origin==='AI_CREATED_SESSION'){request++;onBusy(false);}
    else clear();
  };
  generate.onclick=async()=>{
    if(generating||!createForm.reportValidity())return;
    const ticket=++request;
    const previous=brief?.origin==='AI_CREATED_SESSION'?brief.starter_id:null;
    generating=true;generate.disabled=true;direct.disabled=true;onBusy(true);
    generationStatus.textContent=previous?'Revising the session…':'Finding ways into your topic…';
    try{
      const result=await api('/session-ideas/generate',{prompt:prompt.value,request_id:crypto.randomUUID(),
        ...childScope(),...(previous?{previous_starter_id:previous}:{})});
      if(ticket!==request)return;
      preview.replaceChildren();preview.hidden=false;
      preview.append(node('p','PICK AN IDEA','eyebrow'));
      for(const candidate of result.candidates){
        const card=node('article','','session-candidate');
        card.append(node('h3',candidate.brief.title),node('p',candidate.brief.opening,'first-move'));
        parentGuide(card,candidate.brief);
        const use=node('button','Use this idea','secondary');use.type='button';
        use.onclick=()=>void chooseItem(candidate.item,generationStatus);card.append(use);preview.append(card);
      }
      generationStatus.textContent='Pick the one you both want to explore.';
    }catch(e){if(ticket===request)generationStatus.textContent=e.message;}
    finally{generating=false;generate.disabled=!generationAvailable;direct.disabled=false;if(ticket===request)onBusy(false);}
  };
  createForm.onsubmit=e=>{e.preventDefault();if(!generate.disabled)void generate.onclick();};
  function parentGuide(container,value,expanded=false){
    if(value.session_guide){
      renderSessionGuide(container,value,expanded);
      return;
    }
    const investigation=value.investigation||value.parent_brief;
    if(!investigation)return;
    const guide=node('details','','parent-guide');
    guide.append(node('summary','Where this could lead'),node('p',investigation,'parent-brief'));
    container.append(guide);
  }
  function error(e){status.textContent=e.message;panel.open=true;}
  function showChoices(){
    recommendations.hidden=false;
    creator.hidden=false;
    panel.hidden=false;
    extra.hidden=!extraList.childElementCount;
    guided.hidden=!guidedList.childElementCount;
  }
  function clear(){
    if(editor.parentElement!==creator){
      creator.append(editor);editorMode(false);
      prompt.value=initialDraft?.prompt||'';
      preview.replaceChildren(...(initialDraft?.choices||[]));
      preview.hidden=!preview.childElementCount;
      generationStatus.textContent=initialDraft?.status||'';
      initialDraft=null;
    }
    selected=null;brief=null;request++;onBusy(false);chosen.hidden=true;chosen.replaceChildren();
    showChoices();onSelect(null);
  }
  function clearPreview(){
    preview.hidden=true;preview.replaceChildren();generationStatus.textContent='';
  }
  function clearRecommendations(){
    recommendationRequest++;recommendationKey=null;
    clearTimeout(newsPoll);
    newsKey='';newsList.replaceChildren();news.hidden=true;
    recommendationList.replaceChildren();extraList.replaceChildren();guidedList.replaceChildren();
    recommendationStatus.textContent='';extra.hidden=true;extra.open=false;
    guided.hidden=true;guided.open=false;
  }
  function resetContext(){
    clearRecommendations();clear();clearPreview();prompt.value='';creator.open=true;
  }
  const labels={conundrum:'Conundrum',continuation:'From an earlier conversation',mystery:'Mystery',
    perspective:'Different perspectives',building:'Make something',experiment:'Try an experiment',story:'Story',
    discussion:'Discussion',math:'Math'};
  function renderRecommendations(list,items,fromNews=false){
    list.replaceChildren();
    for(const item of items){
      const card=node('article','','conundrum-card '+(fromNews?'news-recommendation':'session-recommendation'));
      if(labels[item.kind]){
        const duration=Number.isInteger(item.minutes)?` · about ${item.minutes} min`:'';
        card.append(node('small',labels[item.kind]+duration));
      }
      card.append(node('h3',item.title));
      if(fromNews&&item.source_fact)card.append(node('p',item.source_fact,'muted'));
      card.append(node('p',item.opening));
      if(fromNews&&item.source){
        const credit=node('small');
        credit.append(sourceLink(item.source.publisher,item.source.url));
        appendSourceDate(credit,item.source.published_on);
        card.append(credit);
      }
      const use=node('button','Start with this','secondary');use.type='button';
      use.setAttribute('aria-label',`Start with ${item.title}`);
      use.dataset.starterId=item.id;
      use.onclick=()=>void chooseItem(item,recommendationStatus);
      card.append(use);list.append(card);
    }
  }
  function updateNews(data,scope,ticket,attempt=0){
    const candidates=(data.timely||[]).slice(0,2);
    const key=JSON.stringify(candidates);
    if(newsKey!==key){
      newsKey=key;
      renderRecommendations(newsList,candidates,true);
      news.hidden=!candidates.length;
    }
    if(data.timely_status!=='REFRESHING')return;
    if(attempt>=NEWS_RETRY_DELAYS.length){
      recommendationFreshUntil=Date.now()+60000;
      return;
    }
    newsPoll=setTimeout(async()=>{
      if(ticket!==recommendationRequest)return;
      if(document.hidden||root.getClientRects().length===0||brief){
        recommendationFreshUntil=0;
        return;
      }
      try{
        const data=await api('/session-ideas/recommend',scope);
        if(ticket===recommendationRequest)updateNews(data,scope,ticket,attempt+1);
      }catch{
        if(ticket===recommendationRequest)recommendationFreshUntil=Date.now()+60000;
      }
    },NEWS_RETRY_DELAYS[attempt]);
  }
  async function refresh(version){
    const scope=childScope(),now=new Date();
    const key=JSON.stringify([scope.child_id??null,version,now.getFullYear(),now.getMonth(),now.getDate()]);
    if(recommendationKey===key&&now.getTime()<recommendationFreshUntil)return;
    if(recommendationKey!==key){
      recommendationList.replaceChildren();extraList.replaceChildren();guidedList.replaceChildren();
      newsKey='';newsList.replaceChildren();news.hidden=true;
      extra.hidden=true;guided.hidden=true;
      recommendationStatus.textContent='Finding starting points…';
    }
    clearTimeout(newsPoll);
    const ticket=++recommendationRequest;
    recommendationKey=key;
    recommendationFreshUntil=now.getTime()+RECOMMENDATION_CACHE_MS;
    try{
      const data=await api('/session-ideas/recommend',scope);
      if(ticket!==recommendationRequest)return;
      renderRecommendations(recommendationList,data.items);
      renderRecommendations(extraList,data.everyday||[]);
      renderRecommendations(guidedList,data.guides||[]);
      extra.hidden=!!brief||!extraList.childElementCount;
      guided.hidden=!!brief||!guidedList.childElementCount;
      recommendationStatus.textContent='';
      updateNews(data,scope,ticket);
    }catch{
      if(ticket!==recommendationRequest)return;
      recommendationFreshUntil=Date.now()+60000;
      if(!recommendationList.childElementCount)recommendationStatus.textContent='Ideas are unavailable right now. You can use your own topic or browse the conundrums.';
    }
  }
  function render(){
    list.replaceChildren();
    for(const item of (all?items:items.slice(0,visibleCount))){
      const card=node('article','','conundrum-card');
      card.append(node('small',item.interest),node('h3',item.title),node('p',item.question));
      const choose=node('button','Choose this challenge','secondary');choose.type='button';
      choose.dataset.conundrumId=item.id;choose.onclick=()=>void chooseItem(item,status);card.append(choose);list.append(card);
    }
    more.textContent=all?'Show fewer':'Browse all 100';
  }
  async function chooseItem(item,notice,setting='original'){
    const ticket=++request,mode=approach.value;
    notice.textContent='';
    onBusy(true);
    let prepared;
    try{
      prepared=await api('/session-ideas/prepare',item.id.startsWith('LA')
        ?{id:item.id,approach:mode,setting}:{id:item.id,...childScope()});
    }catch(e){
      if(ticket===request)notice.textContent=e.message;
      return;
    }
    finally{if(ticket===request)onBusy(false);}
    if(ticket!==request)return;
    selected=items.find(entry=>entry.id===item.id)||item;
    brief=prepared;chosen.replaceChildren();chosen.hidden=false;
    const heading=node('h2',brief.title);heading.tabIndex=-1;
    chosen.append(node('p',brief.starter_id?'YOUR CONVERSATION':'YOUR CHOSEN CONUNDRUM','eyebrow'),heading);
    if(brief.starter_id){
      if(brief.parent_request)chosen.append(node('p',brief.parent_request));
      if(brief.source_fact)chosen.append(node('p',brief.source_fact,'muted'));
      if(brief.opening)chosen.append(node('p','Start here','eyebrow'),node('p',brief.opening,'first-move'));
      parentGuide(chosen,brief,brief.starter_id.startsWith('NT_')||brief.origin==='AI_CREATED_SESSION');
    }else chosen.append(node('p',brief.situation),node('p',brief.first_move,'first-move'));
    const settings=Object.keys(selected.settings||{});
    if(settings.length){
      const label=node('label','Make it about'),world=node('select');
      const settingStatus=node('p','','muted');settingStatus.setAttribute('role','status');
      world.setAttribute('aria-label','Make it about');
      world.add(new Option('Original setting','original'));
      for(const name of settings)world.add(new Option(name[0].toUpperCase()+name.slice(1),name));
      world.value=brief.setting;world.onchange=()=>void chooseItem(item,settingStatus,world.value);
      label.append(world);chosen.append(label,settingStatus);
    }
    chosen.append(node('p','Follow what interests you. You can change direction together.','muted'));
    if(brief.origin==='AI_CREATED_SESSION'){
      if(editor.parentElement===creator){
        initialDraft={prompt:prompt.value,choices:[...preview.childNodes],status:generationStatus.textContent};
      }
      prompt.value='';clearPreview();editorMode(true);
      const revise=node('details','','conundrum-create');
      revise.append(node('summary','Adjust this session'),editor);
      chosen.append(revise);
    }
    const remove=node('button','Change starting point','secondary');remove.type='button';
    remove.onclick=()=>{clear();creator.open=true;readyHeading.focus();};chosen.append(remove);
    recommendations.hidden=true;creator.hidden=true;extra.hidden=true;guided.hidden=true;
    panel.hidden=!!brief.starter_id;panel.open=false;
    onSelect(brief);heading.focus();
  }
  async function search(){
    const ticket=++searchRequest;
    status.textContent='Finding starting points…';
    const data=await api('/conundrums/select',{interest:interest.value});
    if(ticket!==searchRequest)return;
    items=data.items;all=false;loaded=true;
    generationAvailable=!!data.generation?.available;generate.disabled=!generationAvailable||generating;
    status.textContent=interest.value.trim()?(data.matched?'Closest matches first. Your child can choose something else.':'No close match yet. Browse the collection or use your own topic.'):
      '100 original challenges · designed for ages 7–11 · allow about 5–15 minutes, or just a first try.';
    render();
  }
  form.onsubmit=e=>{e.preventDefault();void search().catch(error);};
  approach.onchange=()=>{if(brief?.conundrum_id)void chooseItem(selected,status,brief.setting);};
  more.onclick=()=>{all=!all;render();};
  return {
    load:async()=>{
      if(loaded)return;
      catalogLoad??=search().catch(error).finally(()=>{catalogLoad=null;});
      await catalogLoad;
    }, clear, resetContext, refresh,
    open:()=>{creator.open=true;},
    selection:()=>brief?(brief.starter_id?{id:brief.starter_id}:{id:brief.conundrum_id,approach:brief.approach,setting:brief.setting}):null,
    present:(sessionBrief,container,content)=>{
      container.hidden=!sessionBrief;container.open=false;content.replaceChildren();
      if(!sessionBrief)return;
      content.append(node('h3',sessionBrief.title));
      if(sessionBrief.starter_id){
        if(sessionBrief.parent_request)content.append(node('p',sessionBrief.parent_request));
        if(sessionBrief.source_fact)content.append(node('p',sessionBrief.source_fact,'muted'));
        if(sessionBrief.opening)content.append(node('p','Start here','eyebrow'),node('p',sessionBrief.opening,'first-move'));
        parentGuide(content,sessionBrief);
      }else content.append(node('p',sessionBrief.situation),node('p',sessionBrief.first_move,'first-move'));
      const conundrum=items.find(item=>item.id===sessionBrief.conundrum_id)||(selected?.id===sessionBrief.conundrum_id?selected:null);
      const twist=conundrum?.settings?.[sessionBrief.setting]?.twist||conundrum?.twist;
      if(twist){
        const extra=node('details');extra.append(node('summary','An optional complication'),node('p',twist),
          node('p','Share this aloud only if it opens something worth exploring. It is not part of the conversation until you introduce it.','muted'));
        content.append(extra);
      }
    }
  };
}
