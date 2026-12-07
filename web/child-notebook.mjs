// Keep this read outside the live polling path. Never render family text as markup.
export function setupNotebook({api,ui,run,openRecord}){
  const panel=document.getElementById('child-notebook');
  const picker=document.getElementById('notebook-child');
  const pages=document.getElementById('notebook-pages');
  const status=document.getElementById('notebook-status');
  let generation=0, identity='', documents=[];
  function element(tag,text){
    const e=document.createElement(tag);
    if(text)e.textContent=text;
    return e;
  }
  function button(label,action){
    const b=element('button',ui(label));
    b.type='button';b.className='secondary';
    b.onclick=()=>run(action);
    return b;
  }
  async function read(){
    const token=++generation;
    const child=picker.value;
    if(!child||!panel.open)return;
    const result=await api('/family/memory',{child_id:child});
    if(token!==generation||child!==picker.value||!panel.open)return;
    documents=result.files;
    render();
  }
  async function save(request){
    const payload={...request,child_id:picker.value,event_id:crypto.randomUUID()};
    try{await api('/family/memory/save',payload);}
    catch(e){await read();throw e;}
    status.textContent=ui('Notebook updated.');
    await read();
  }
  function editor(host,request,value,onCancel){
    const input=element('textarea');input.value=value;input.maxLength=500;input.rows=2;
    input.setAttribute('aria-label',ui('Note text'));
    host.replaceChildren(input,button('Save changes',()=>save({...request,text:input.value})),
      button('Cancel',onCancel));
    input.focus();
  }
  function render(){
    const open=new Set([...pages.querySelectorAll('details[open]')].map(d=>d.dataset.section));
    pages.replaceChildren();
    const week=element('details');
    week.dataset.section='week';week.open=open.has('week');
    week.append(element('summary',ui('Observations from this week')));
    const since=Date.now()-7*24*60*60*1000;
    for(const file of documents){
      const section=element('details');
      section.dataset.section=file.section;section.open=open.has(file.section);
      section.append(element('summary',file.frontmatter.name+(file.section.startsWith('sessions/')?' · '+file.frontmatter.updated:'')));
      function entryCard(entry,row){
        const host=element('article');
        const who={CHILD:row.verbatim?'Child’s words':'From the child’s account',PARENT:'Parent note',
          AI:'Agora observation',RECORD:'Session record'}[row.attribution];
        host.append(element('small',ui(who)+' · '+row.occurred_at.slice(0,10)),element('p',row.text));
        if(row.previous){
          const history=element('details');
          history.append(element('summary',ui('Earlier note')),element('p',row.previous.text));
          host.append(history);
        }
        const evidence=element('details');
        evidence.append(element('summary',ui('See the source')));
        evidence.ontoggle=()=>run(async()=>{
          if(!evidence.open||evidence.children.length>1)return;
          const rows=await Promise.all(row.source_refs.map(ref=>api('/family/source',{record_id:ref.source_id,revision:ref.revision})));
          if(evidence.isConnected)for(const src of rows){
            evidence.append(element('blockquote',src.text),button('Open original record',()=>openRecord(src.id)));
          }
          if(evidence.isConnected)evidence.append(element('small',ui('Hiding a note keeps its source. Open the original record to manage it.')));
        });
        host.append(evidence);
        const target={entry,section:file.section,version:file.version};
        if(!file.section.startsWith('sessions/')){
          host.append(button('Edit note',()=>editor(host,{...target,mode:'edit'},row.text,render)),
            button('Hide from notebook',()=>save({...target,mode:'dismiss'})));
          if(row.attribution==='AI')host.append(button('That matches what I saw',()=>save({...target,mode:'confirm'})));
        }
        return host;
      }
      for(const [entry,row] of file.entries.entries()){
        section.append(entryCard(entry,row));
        if(!file.section.startsWith('sessions/')&&row.attribution==='AI'&&Date.parse(row.occurred_at)>=since){
          week.append(entryCard(entry,row));
        }
      }
      const defaultKind={profile:'INTEREST_TOPIC',ideas:'CHILD_IDEA',growth:'GROWTH_OBSERVATION',questions:'OPEN_QUESTION'}[file.section];
      if(defaultKind){
        const host=element('div');
        host.append(button('Add a line',()=>editor(host,{mode:'add',kind:defaultKind},'',render)));
        if(file.section==='profile'){
          const settings=element('select');
          settings.setAttribute('aria-label',ui('About this child'));
          settings.append(new Option(ui('About this child'),''),...[
            ['GRADE','School grade'],['VOCABULARY','Words to explain'],['SUPPORT_PREFERENCE','What helps'],
            ['DO_NOT_RAISE','Set a topic to avoid']].map(([kind,label])=>new Option(ui(label),kind)));
          settings.onchange=()=>{if(settings.value)editor(host,{mode:'add',kind:settings.value},'',render);};
          host.append(settings);
        }
        section.append(host);
      }
      pages.append(section);
    }
    if(week.children.length>1)pages.prepend(week);
  }
  panel.ontoggle=()=>{if(panel.open)void run(read);else generation++;};
  picker.onchange=()=>{pages.replaceChildren();status.textContent='';void run(read);};
  return data=>{
    const children=(data.people||[]).filter(person=>person.kind==='CHILD');
    const key=JSON.stringify([data.consent,data.version,data.language,children]);
    panel.hidden=!data.consent||!children.length;
    if(key===identity)return;
    generation++;identity=key;documents=[];pages.replaceChildren();status.textContent='';
    const previous=picker.value;
    picker.replaceChildren(...children.map(c=>new Option(c.name,c.id)));
    if([...picker.options].some(o=>o.value===previous))picker.value=previous;
    if(!panel.hidden&&panel.open)void run(read);
  };
}
