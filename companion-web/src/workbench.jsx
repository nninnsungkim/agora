import React, {useEffect, useLayoutEffect, useRef, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {Button, HStack, Heading, Text, TextArea, TextInput, Theme, VStack} from './sds/primitives.jsx';
import {WorkbenchReminders, reminderDraft} from './workbench-reminders.jsx';
import {asksForReminder} from './reminder-time.mjs';
import {watchAccountChanges} from '../../web/account-device.mjs';
import './sds/sds.css';
import './workbench.css';

const galleryOnly = location.pathname === '/workbench-gallery';
const grantKey = galleryOnly ? 'agora.local.gallery' : 'agora.local.workbench';
const fragment = location.hash.slice(1);
if (/^[A-Za-z0-9_-]{43}$/.test(fragment)) {
    sessionStorage.setItem(grantKey, fragment);
    history.replaceState(null, '', location.pathname);
}
const grant = sessionStorage.getItem(grantKey);
let accountWorkbench = sessionStorage.getItem('agora.account.workbench') === '1';
let stopAccountWatch = accountWorkbench ? watchAccountChanges() : null;
const activeStates = new Set(['QUEUED', 'RUNNING', 'STOPPING']);
const statusCopy = {
    QUEUED: ['Waiting to start…', '시작을 기다리는 중…'],
    RUNNING: ['Codex is replying…', 'Codex가 답하는 중…'],
    STOPPING: ['Stopping…', '멈추는 중…'],
    STOPPED: ['Stopped', '멈췄어요'],
    FAILED: ['Codex couldn’t reply.', 'Codex 답변을 받지 못했어요.'],
    PREVIEW_FAILED: ['Couldn’t prepare this version. Ask Codex to try again.', '이 버전을 준비하지 못했어요. 다시 만들어 달라고 해 보세요.'],
    UNAVAILABLE: ['Couldn’t connect to Codex.', 'Codex에 연결하지 못했어요.'],
    UNKNOWN: ['The connection ended before Codex confirmed the result.', '연결이 끊겨서 답변을 확인하지 못했어요.'],
};

async function request(action, body = {}) {
    const reply = await fetch('/workbench/' + action, {
        method: 'POST',
        headers: {'Content-Type': 'application/json', 'X-Agora-Workbench': grant || ''},
        body: JSON.stringify(body),
    });
    const result = await reply.json();
    if (result.account_mode && !stopAccountWatch) {
        accountWorkbench = true;
        stopAccountWatch = watchAccountChanges();
    }
    if (!reply.ok && ['ACCOUNT_REQUIRED', 'WORKBENCH_ACCESS_REQUIRED'].includes(result.code || result.error) && accountWorkbench) {
        sessionStorage.removeItem(grantKey);
        location.replace('/account' + (document.documentElement.lang === 'ko' ? '#ko' : ''));
    }
    if (!reply.ok) throw new Error(result.error);
    return result;
}

function PreviewPane({preview, copy, onRefresh, historyProject}) {
    const frame = useRef(null);
    const lastRefresh = useRef(onRefresh);
    lastRefresh.current = onRefresh;
    const [opened, setOpened] = useState(null);
    const [failed, setFailed] = useState(false);
    useEffect(() => {
        let closed = false;
        request(historyProject ? 'history/preview' : 'preview/open',
            {preview_id: preview.id, project_id: historyProject}).then(result => {
            if (!closed) setOpened(result);
        }).catch(() => { if (!closed) setFailed(true); });
        return () => { closed = true; };
    }, [preview.id, historyProject]);
    useLayoutEffect(() => {
        if (!opened) return;
        function onMessage(event) {
            if (event.source !== frame.current?.contentWindow || event.origin !== 'null'
                    || event.data?.ticket !== opened.ticket) return;
            if (event.data.event === 'failed') setFailed(true);
            if (lastRefresh.current) {
                request('preview/event', {ticket: opened.ticket, event: event.data.event})
                    .then(() => lastRefresh.current()).catch(() => {});
            }
        }
        window.addEventListener('message', onMessage);
        return () => window.removeEventListener('message', onMessage);
    }, [opened]);
    return <VStack as="section" className="workbench-preview-pane" gap={3}
        aria-label={copy('Project preview', '작품 미리보기')}>
        <Heading level={2}>{preview.title}</Heading>
        {failed ? <Text role="status">{onRefresh ? copy('This version couldn’t run. You can ask Codex to fix it.',
            '이 버전은 실행되지 않았어요. Codex에게 고쳐 달라고 할 수 있어요.')
            : copy('This version couldn’t open.', '이 판을 열지 못했어요.')}</Text>
            : opened && <iframe ref={frame} className="workbench-preview-frame" src={opened.url} title={preview.title}
                sandbox="allow-scripts" referrerPolicy="no-referrer"/>}
    </VStack>;
}

function Gallery({entries, copy, remove}) {
    const [selected, setSelected] = useState(null);
    const edition = entries.find(item => item.project_id === selected);
    return <VStack gap={4} as="section" aria-label={copy('Family gallery', '가족 작품집')}>
        {!entries.length && <Text>{copy('Works your child chooses to show will appear here.',
            '아이가 보여주기로 한 작품이 여기에 모여요.')}</Text>}
        <VStack gap={3} className="gallery-editions">
            {entries.map(item => <VStack as="article" key={item.project_id} className="gallery-edition" gap={2}>
                <Heading level={2}>{item.title}</Heading>
                {item.note && <Text className="workbench-message">{item.note}</Text>}
                <Button label={copy('Open ' + item.title, item.title + ' 열기')} onClick={() => setSelected(item.project_id)}/>
                {remove && <Button label={copy('Remove from gallery', '작품집에서 내리기')} variant="ghost"
                    clickAction={() => remove(item)}/>}
            </VStack>)}
        </VStack>
        {edition && <PreviewPane key={edition.preview_id} preview={{id: edition.preview_id, title: edition.title}}
            copy={copy}/>}
    </VStack>;
}

function Conversation({turns, copy, openPreview, childName}) {
    return <VStack as="section" aria-label={copy('Conversation', '대화')} gap={4}>
        {turns.map(turn => <VStack as="article" gap={3} key={turn.id}>
            {turn.inputs.map(message => <VStack key={message.id} gap={1}>
                <Text weight="semibold">{childName || copy('You', '나')}</Text>
                <Text className="workbench-message">{message.text}</Text>
            </VStack>)}
            {turn.answers.map((answer, index) => <VStack key={index} gap={1}>
                <Text weight="semibold">Codex</Text>
                <Text className="workbench-message">{answer}</Text>
            </VStack>)}
            {childName && statusCopy[turn.status] && <Text>{copy(...statusCopy[turn.status])}</Text>}
            {turn.preview && <Button label={copy('Try it', '실행해 보기')} variant="secondary"
                onClick={() => openPreview(turn.preview)}/>}
        </VStack>)}
    </VStack>;
}

function FamilyHistory({projects, copy, refresh}) {
    const [selected, setSelected] = useState(null);
    const [preview, setPreview] = useState(null);
    const [failed, setFailed] = useState(false);
    async function open(project) {
        setFailed(false);
        setPreview(null);
        try { setSelected(await request('history/view', {project_id: project.id})); }
        catch { setSelected(null); setFailed(true); }
    }
    async function remove() {
        const confirmed = window.confirm(copy('Delete this project, its conversations and every saved version?',
            '이 작품과 대화, 저장한 모든 버전을 삭제할까요?'));
        if (!confirmed) return;
        try {
            await request('history/delete', {project_id: selected.project.id});
            setPreview(null);
            setSelected(null);
            await refresh();
        } catch { setFailed(true); }
    }
    return <VStack gap={4}>
        {!projects.length && <Text>{copy('No projects yet.', '아직 만든 작품이 없어요.')}</Text>}
        <HStack gap={2} className="workbench-history-tabs">
            {projects.map(project => <Button key={project.id} label={project.title + ' · ' + project.name}
                variant={selected?.project.id === project.id ? 'secondary' : 'ghost'}
                clickAction={() => open(project)}/>)}
        </HStack>
        {failed && <Text role="status">{copy('Couldn’t open this project.', '이 작품의 기록을 열지 못했어요.')}</Text>}
        {selected && projects.some(project => project.id === selected.project.id) && <VStack className={preview ? 'workbench-split' : undefined}
            data-tab={preview ? 'preview' : 'chat'} gap={5}>
            <VStack className="workbench-chat" gap={4}>
                <Button label={copy('Delete project', '작품 삭제')} variant="destructive" size="sm" clickAction={remove}/>
                {selected.chats.map(chat => <VStack key={chat.id} gap={3}>
                    <Heading level={2}>{chat.title || copy('New conversation', '새 대화')}</Heading>
                    <Conversation turns={selected.turns.filter(turn => turn.chat_id === chat.id)}
                        copy={copy} childName={selected.project.name} openPreview={setPreview}/>
                </VStack>)}
            </VStack>
            {preview && <VStack className="workbench-preview-column" gap={3}>
                <Button label={copy('Back to conversation', '대화로 돌아가기')} variant="ghost" onClick={() => setPreview(null)}/>
                <PreviewPane key={preview.id} preview={preview} copy={copy} historyProject={selected.project.id}/>
            </VStack>}
        </VStack>}
    </VStack>;
}

function FamilyGallery() {
    const [view, setView] = useState(null);
    const [failed, setFailed] = useState(false);
    const [historyOpen, setHistoryOpen] = useState(false);
    const ko = (view?.language || navigator.language).startsWith('ko');
    const copy = (en, korean) => ko ? korean : en;
    useEffect(() => {
        if (!grant) { setFailed(true); return; }
        let active = true;
        async function refresh() {
            try {
                const result = await request('gallery/view');
                if (active) {
                    document.documentElement.lang = result.language;
                    setView(result);
                    setFailed(false);
                }
            } catch {
                if (active) { setView(null); setFailed(true); }
            }
        }
        void refresh();
        window.addEventListener('focus', refresh);
        const timer = setInterval(() => { if (!document.hidden) void refresh(); }, 4000);
        return () => { active = false; clearInterval(timer); window.removeEventListener('focus', refresh); };
    }, []);
    return <Theme><VStack className="workbench-frame workbench-frame-wide" gap={5}>
        <Heading level={1}>{copy('Family gallery', '가족 작품집')}</Heading>
        {failed ? <Text>{copy('Open the gallery again from your family screen.', '가족 화면에서 작품집을 다시 열어 주세요.')}</Text>
            : view ? <VStack gap={4}>
                <HStack gap={2}>
                    <Button label={copy('Gallery', '전시 작품')} variant={historyOpen ? 'ghost' : 'secondary'}
                        onClick={() => setHistoryOpen(false)}/>
                    <Button label={copy('Project history', '작품 기록')} variant={historyOpen ? 'secondary' : 'ghost'}
                        onClick={() => setHistoryOpen(true)}/>
                </HStack>
                {historyOpen ? <FamilyHistory projects={view.projects} copy={copy}
                    refresh={async () => setView(await request('gallery/view'))}/>
                    : <Gallery entries={view.gallery} copy={copy}/>}
            </VStack>
            : <Text role="status">{copy('Opening…', '여는 중…')}</Text>}
    </VStack></Theme>;
}

function ProjectList({view, copy, select, create, galleryOpen, toggleGallery}) {
    const label = chat => chat.title || copy('Untitled conversation', '새 대화');
    const conversation = chat => <Button key={chat.id}
        label={label(chat)+(chat.busy ? copy(' · Working', ' · 작업 중') : '')}
        variant={view.chat_id === chat.id && !galleryOpen ? 'secondary' : 'ghost'}
        clickAction={() => select(chat.id)}/>;
    return <VStack as="nav" className="workbench-project-list" aria-label={copy('Projects', '프로젝트')} gap={3}>
        <Button label={copy('New project', '새 프로젝트')} variant="primary" clickAction={() => create(null)}/>
        {view.projects.map(project => <VStack as="section" gap={1} key={project.id}>
            <Heading level={3}>{project.title}</Heading>
            {view.chats.filter(chat => chat.project_id === project.id).map(conversation)}
            {view.project_id === project.id && <Button label={copy('New conversation in this project', '이 프로젝트에서 새 대화')}
                variant="ghost" clickAction={() => create(project.id)}/>}
        </VStack>)}
        {view.chats.filter(chat => !chat.project_id).map(conversation)}
        <Button label={copy('My gallery', '내 작품집')} variant={galleryOpen ? 'secondary' : 'ghost'} onClick={toggleGallery}/>
    </VStack>;
}

function Workbench() {
    const [view, setView] = useState(null);
    const [problem, setProblem] = useState('');
    const [draft, setDraft] = useState('');
    const [ideaSource, setIdeaSource] = useState(null);
    const [wantsPrompt, setWantsPrompt] = useState(false);
    const composer = useRef(null);
    const [sending, setSending] = useState(false);
    const [language, setLanguage] = useState(document.documentElement.lang);
    const [selectedPreview, setSelectedPreview] = useState(null);
    const [tab, setTab] = useState('chat');
    const [galleryOpen, setGalleryOpen] = useState(false);
    const [editionText, setEditionText] = useState(null);
    const [changing, setChanging] = useState(false);
    const [narrow, setNarrow] = useState(() => matchMedia('(max-width: 65rem)').matches);
    const [loadedPreview, setLoadedPreview] = useState(null);
    const [reminderEditor, setReminderEditor] = useState(null);
    const [reminderLinks, setReminderLinks] = useState([]);
    const switching = useRef(false);
    const currentChat = useRef(null);
    const pending = useRef(new Map());
    const drafts = useRef(new Map());
    const reminderPreview = useRef(null);
    const active = view?.turns.findLast(turn => activeStates.has(turn.status));
    const copy = (en, ko) => language === 'ko' ? ko : en;
    const canSend = view?.ready && !changing && (active?.status === 'RUNNING'
        || (!active && !view.project_busy && view.remaining > 0));
    const versions = view?.versions || [];
    const lastWorking = view?.working;
    const visiblePreview = versions.find(preview => preview.id === selectedPreview);
    const defaultPreviewId = view?.turns.findLast(turn => turn.preview)?.preview.id
        || lastWorking?.id || versions.at(-1)?.id;
    const pinned = view?.gallery.find(item => item.project_id === view.project_id);
    const willRemind = asksForReminder(draft);
    const ideaHere = ideaSource && ideaSource.chat === view?.chat_id ? ideaSource : null;
    const ideaChanged = !!ideaHere && ideaHere.version !== view.starting_idea_version;

    function useStartingIdea() {
        if (draft.trim() || !view.starting_idea) return;
        setDraft(view.starting_idea);
        setIdeaSource({chat: view.chat_id, version: view.starting_idea_version, text: view.starting_idea});
        setWantsPrompt(false);
        composer.current?.focus();
    }

    useEffect(() => {
        if (ideaChanged && draft === ideaHere.text) {
            setDraft('');
            setIdeaSource(null);
        }
    }, [ideaChanged, ideaHere, draft]);

    useEffect(() => {
        const layout = matchMedia('(max-width: 65rem)');
        const update = () => setNarrow(layout.matches);
        layout.addEventListener('change',update);
        return () => layout.removeEventListener('change',update);
    }, []);

    useEffect(() => {
        if (visiblePreview && (!narrow || tab === 'preview')) setLoadedPreview(visiblePreview.id);
    }, [visiblePreview?.id,narrow,tab]);

    useEffect(() => {
        setSelectedPreview(reminderPreview.current || defaultPreviewId || null);
        setEditionText(null);
    }, [view?.chat_id, defaultPreviewId]);

    function show(result, switched = false) {
        if (!switched && currentChat.current && result.chat_id !== currentChat.current) return;
        currentChat.current = result.chat_id;
        document.documentElement.lang = result.language;
        setLanguage(result.language);
        setView(result);
        setProblem('');
    }

    async function changeChat(chatId, newProject, reminder = null) {
        if (switching.current) {
            if (reminder) throw new Error('WORKBENCH_CHAT_CHANGING');
            return;
        }
        switching.current = true;
        setChanging(true);
        drafts.current.set(view.chat_id, draft);
        try {
            const response = await (reminder ? request('reminders/open',{id:reminder.id,revision:reminder.revision})
                : chatId ? request('view', {chat_id: chatId}) : request('chat/new', {project_id: newProject}));
            const result = reminder ? response.view : response;
            const linked = response.preview_ids || [];
            reminderPreview.current = linked[0] || null;
            setReminderLinks(linked);
            show(result, true);
            if (linked.length || view.chat_id === result.chat_id) setSelectedPreview(linked[0] || defaultPreviewId || null);
            setDraft(drafts.current.get(result.chat_id) || '');
            setWantsPrompt(false);
            setGalleryOpen(false);
            setTab(linked.length ? 'preview' : 'chat');
        } catch (error) {
            if (reminder) throw error;
            setProblem(error.message);
        }
        finally { switching.current = false; setChanging(false); }
    }

    useEffect(() => {
        if (!grant) {
            setProblem('WORKBENCH_ACCESS_REQUIRED');
            return;
        }
        let closed = false;
        let timer;
        let refreshing = false;
        async function refresh() {
            if (closed || refreshing) return;
            refreshing = true;
            clearTimeout(timer);
            try {
                const result = await request('view', {chat_id: currentChat.current});
                if (closed) return;
                show(result);
                if (!document.hidden) timer = setTimeout(refresh, result.chats.some(chat => chat.busy) ? 500 : 4000);
            } catch (error) {
                if (closed) return;
                if (error.message === 'WORKBENCH_CHAT_NOT_FOUND') {
                    currentChat.current = null;
                    reminderPreview.current = null;
                    setReminderLinks([]);
                    setReminderEditor(null);
                    setView(null);
                    setDraft('');
                    setSelectedPreview(null);
                    timer = setTimeout(refresh, 0);
                } else {
                    setProblem(error.message);
                    if (['WORKBENCH_ACCESS_REQUIRED', 'CONTEXT_CONSENT_REQUIRED'].includes(error.message)) {
                        setView(null);
                        setDraft('');
                    }
                }
            } finally { refreshing = false; }
        }
        void refresh();
        document.addEventListener('visibilitychange', refresh);
        window.addEventListener('focus', refresh);
        return () => {
            closed = true;
            clearTimeout(timer);
            document.removeEventListener('visibilitychange', refresh);
            window.removeEventListener('focus', refresh);
        };
    }, [view?.chat_id, active?.id, sending]);

    async function send(event) {
        event.preventDefault();
        if (willRemind && view?.project_id && !changing && !sending) {
            if (!reminderEditor) setReminderEditor({...reminderDraft(view,visiblePreview,draft),composerText:draft});
            return;
        }
        if (willRemind) return;
        if (!canSend || sending || !draft.trim() || ideaChanged) return;
        const owner = view.chat_id;
        const base = !active && visiblePreview?.ready_at && !visiblePreview.failed_at ? visiblePreview.id : undefined;
        const last = pending.current.get(owner)?.body;
        if (last?.text !== draft || last?.base_preview_id !== base || last?.turn_id !== active?.id
                || last?.starting_idea_version !== ideaHere?.version) {
            pending.current.set(owner, {
                action: active ? 'steer' : 'send',
                body: {chat_id: owner, text: draft, request_id: crypto.randomUUID(),
                    turn_id: active?.id, base_preview_id: base, starting_idea_version: ideaHere?.version},
            });
        }
        const {action, body} = pending.current.get(owner);
        reminderPreview.current = null;
        setReminderLinks([]);
        setSending(true);
        try {
            show(await request(action, body));
            if (currentChat.current === owner) setDraft('');
            setIdeaSource(source => source?.chat === owner ? null : source);
            setWantsPrompt(false);
            drafts.current.delete(owner);
            pending.current.delete(owner);
        } catch (error) {
            if (error.message === 'WORKBENCH_STARTING_IDEA_CHANGED' && currentChat.current === owner) {
                try { show(await request('view', {chat_id:owner})); }
                catch (refreshError) { setProblem(refreshError.message); }
            } else if (['WORKBENCH_DAILY_LIMIT','HOSTED_DAILY_COST_LIMIT'].includes(error.message) && currentChat.current === owner) {
                setProblem('');
                setView(current => current?.chat_id === owner ? {...current, remaining:0} : current);
            } else if (currentChat.current === owner) setProblem(error.message);
        } finally {
            setSending(false);
        }
    }

    async function pin(edited = {}) {
        try {
            show(await request('gallery/pin', {chat_id: view.chat_id, preview_id: visiblePreview.id,
                expected_preview_id: pinned?.preview_id, ...edited}));
            setEditionText(null);
        } catch (error) { setProblem(error.message); }
    }

    async function remove(item) {
        const chat = view.chats.find(row => row.project_id === item.project_id);
        try {
            const updated = await request('gallery/remove', {chat_id: chat.id, expected_preview_id: item.preview_id});
            if (currentChat.current === updated.chat_id) show(updated);
            else show(await request('view', {chat_id: currentChat.current}));
        } catch (error) { setProblem(error.message); }
    }

    async function leave() {
        try { await request('leave'); } catch { /* The tab can also close while offline. */ }
        sessionStorage.removeItem(grantKey);
        setView(null);
        setProblem('WORKBENCH_ACCESS_REQUIRED');
        if (accountWorkbench) {
            location.replace('/account' + (language === 'ko' ? '#ko' : ''));
            return;
        }
        window.close();
    }

    const inaccessible = problem === 'WORKBENCH_ACCESS_REQUIRED' || problem === 'CONTEXT_CONSENT_REQUIRED';
    return <Theme>
        <VStack as="section" className="workbench-frame workbench-frame-wide" gap={5}>
            <HStack as="header" justify="between" align="center" gap={3}>
                <Heading level={1}>{view && !inaccessible
                    ? copy(view.name + '’s workbench', view.name + '의 작업실') : copy('Workbench', '작업실')}</Heading>
                {view && !inaccessible && <Button variant="ghost" label={copy('Close workbench', '작업실 닫기')} onClick={leave}/>}
            </HStack>
            {view && !inaccessible && <WorkbenchReminders key={view.reminder_scope} request={request} copy={copy} language={language}
                view={view} checkIn={!active && !sending && !changing && !galleryOpen && !draft.trim() ? view.check_in : null}
                editor={reminderEditor} setEditor={setReminderEditor}
                onOpen={item => changeChat(null,null,item)} onSaved={item => {
                    if (item.composerText && drafts.current.get(item.chatId) === item.composerText) drafts.current.delete(item.chatId);
                    if (item.composerText && currentChat.current === item.chatId) setDraft(value => value === item.composerText ? '' : value);
                }}/>}
            {inaccessible ? <Text>{copy('Open the workbench from your family screen.', '가족 화면에서 작업실을 열어 주세요.')}</Text>
                : !view ? <Text role="status">{problem ? copy('Couldn’t open the workbench.', '작업실을 열지 못했어요.')
                    : copy('Opening…', '여는 중…')}</Text>
                : <VStack className="workbench-body" gap={5}>
                    <ProjectList view={view} copy={copy} select={changeChat}
                        create={id => changeChat(null, id)} galleryOpen={galleryOpen}
                        toggleGallery={() => setGalleryOpen(open => !open)}/>
                    {galleryOpen ? <Gallery entries={view.gallery} copy={copy} remove={remove}/> : <VStack gap={4}>
                    {visiblePreview && <HStack className="workbench-tabs" gap={2}>
                        <Button label={copy('Conversation', '대화')} variant={tab === 'chat' ? 'primary' : 'ghost'}
                            onClick={() => setTab('chat')}/>
                        <Button label={copy('Project', '작품')} variant={tab === 'preview' ? 'primary' : 'ghost'}
                            onClick={() => setTab('preview')}/>
                    </HStack>}
                    <VStack className={visiblePreview ? 'workbench-split' : undefined} data-tab={tab} gap={5}>
                    <VStack gap={5} className="workbench-chat">
                    <Conversation turns={view.turns} copy={copy} openPreview={item => {
                        setSelectedPreview(item.id);
                        setTab('preview');
                    }}/>
                    <VStack as="form" onSubmit={send} gap={3}>
                        {view.starting_idea && <VStack as="section" gap={2} data-starting-idea>
                            <Text weight="semibold">{copy('An idea from home', '가족이 건넨 아이디어')}</Text>
                            <Text className="workbench-message">{view.starting_idea}</Text>
                            {!draft.trim() && <HStack><Button type="button" variant="secondary" size="sm"
                                label={copy('Use this idea', '이 아이디어로 써 보기')} onClick={useStartingIdea}/></HStack>}
                        </VStack>}
                        {ideaChanged && draft && draft !== ideaHere.text && <VStack gap={1}>
                            <Text role="status">{copy('The suggestion from home changed. Want to keep the words you wrote?',
                                '가족이 건넨 아이디어가 바뀌었어. 네가 고친 말로 계속할까?')}</Text>
                            <HStack><Button type="button" variant="secondary" size="sm"
                                label={copy('Keep my words', '내 말로 계속할래')} onClick={() => setIdeaSource(null)}/></HStack>
                        </VStack>}
                        {!active && visiblePreview?.ready_at && !visiblePreview.failed_at
                            && lastWorking?.id !== visiblePreview.id && <Text>
                            {copy('Changes will start from the version you’re viewing.', '지금 보고 있는 판에서 이어서 고쳐요.')}
                        </Text>}
                        <TextArea label={active?.status === 'RUNNING' ? copy('Add a direction', '더 말하고 싶은 것')
                            : copy('What would you like to make?', '뭘 만들고 싶어?')} rows={4} value={draft}
                            ref={composer} isDisabled={changing || sending} onChange={text => {
                                setDraft(text);
                                if (!text && ideaHere) setIdeaSource(null);
                            }}/>
                        <HStack align="center" gap={3} wrap="wrap">
                            <Button variant="primary" type="submit" label={willRemind ? copy('Set a reminder','알림 예약') : copy('Send','보내기')}
                                isDisabled={willRemind ? !view.project_id || changing || sending || !!reminderEditor
                                    : !canSend || sending || ideaChanged || !draft.trim() || draft.length > 12000}/>
                            {!view.project_id && !view.turns.length && !draft.trim() && !wantsPrompt &&
                                <Button type="button" size="sm" variant="ghost" label={copy('I’m not sure yet', '아직 모르겠어')}
                                    onClick={() => {setWantsPrompt(true); composer.current?.focus();}}/>}
                            {view.project_id && !willRemind && <Button size="sm" variant="ghost" label={copy('Remind me','나중에 알려줘')}
                                isDisabled={!!reminderEditor} onClick={() => setReminderEditor(reminderDraft(view,visiblePreview))}/>}
                            {active && <Button label={copy('Stop', '멈추기')} isDisabled={active.status === 'STOPPING'}
                                clickAction={async () => {
                                    try { show(await request('stop', {chat_id: view.chat_id, turn_id: active.id})); }
                                    catch (error) { setProblem(error.message); }
                                }}/>}
                        </HStack>
                        {wantsPrompt && !view.turns.length && <Text color="secondary" role="status">
                            {copy('Imagine putting one button on this screen. What would you want it to do?',
                                '여기에 버튼 하나를 만든다면, 눌렀을 때 무슨 일이 생기면 좋겠어?')}
                        </Text>}
                        {willRemind && !view.project_id && <Text>{copy('Open a project to set a reminder.', '알림을 남길 작품을 먼저 열어요.')}</Text>}
                        <Text role="status">{problem ? copy('Couldn’t finish. You can try again.', '완료하지 못했어요. 다시 시도해 보세요.')
                            : !view.ready ? (view.turn_limit_period === 'day'
                                ? copy('Codex is unavailable. Try again later.', '지금은 Codex에 연결할 수 없어요. 잠시 뒤 다시 시도해 주세요.')
                                : copy('Codex isn’t connected.', 'Codex에 연결되어 있지 않아요.'))
                            : view.project_busy ? copy('Codex is working in another conversation for this project.',
                                '이 프로젝트의 다른 대화에서 작업 중이에요.')
                            : !active && !view.remaining && view.turn_limit_period === 'day'
                                ? copy('You can make more changes tomorrow.', '내일 다시 이어서 만들 수 있어요.')
                            : statusCopy[(active || view.turns.at(-1))?.status]?.[language === 'ko' ? 1 : 0]
                            || (!view.remaining ? copy('All rehearsal turns used.', '연습 횟수를 모두 사용했어요.') : '')}</Text>
                    </VStack>
                    </VStack>
                    {visiblePreview && <VStack className="workbench-preview-column" gap={3}>
                        {reminderLinks.length > 1 && <HStack gap={2} wrap="wrap" aria-label={copy('Versions in your reminder','알림에 담은 판')}>
                            {reminderLinks.map((id,index) => <Button key={id} size="sm" variant={visiblePreview.id === id ? 'secondary' : 'ghost'}
                                label={copy(`Open linked version ${index+1}`, `알림에 담은 ${index+1}번째 판`)} onClick={() => {
                                    reminderPreview.current = id;
                                    setSelectedPreview(id);
                                }}/>)}</HStack>}
                        {versions.length > 1 && <label className="workbench-version">
                            {copy('Version', '작품 버전')}
                            <select value={selectedPreview} onChange={event => {
                                setSelectedPreview(event.target.value);
                                setEditionText(null);
                            }}>
                                {versions.map((version, index) => <option key={version.id} value={version.id}>
                                    {copy('Version ' + (index + 1), (index + 1) + '번째 판')}
                                    {pinned?.preview_id === version.id ? copy(' · In gallery', ' · 전시 중') : ''}
                                    {version.failed_at ? copy(' · Couldn’t run', ' · 실행 실패') : ''}
                                </option>)}
                            </select>
                        </label>}
                        <HStack className="workbench-edition-actions" gap={2}>
                        {visiblePreview.ready_at && !visiblePreview.failed_at && view.project_id &&
                            (pinned?.preview_id === visiblePreview.id
                                ? <Button label={copy('Edit gallery details', '작품집 정보 수정')} variant="ghost"
                                    onClick={() => setEditionText({title: pinned.title, note: pinned.note})}/>
                                : <Button label={pinned ? copy('Show this version in gallery', '이 판으로 바꾸기')
                                    : copy('Add to gallery', '작품집에 담기')} clickAction={() => pin()}/>)}
                        {visiblePreview.failed_at && lastWorking && lastWorking.id !== visiblePreview.id &&
                            <Button label={copy('Open the last working version', '직전 작동본 열기')}
                                onClick={() => setSelectedPreview(lastWorking.id)}/>}
                        </HStack>
                        {editionText && <VStack as="form" gap={3} onSubmit={event => {
                            event.preventDefault(); void pin(editionText);
                        }}>
                            <TextInput label={copy('Title', '제목')} value={editionText.title}
                                onChange={title => setEditionText(value => ({...value, title}))}/>
                            <TextArea label={copy('A note about this version', '이 작품에 덧붙일 말')} rows={2}
                                value={editionText.note} onChange={note => setEditionText(value => ({...value, note}))}/>
                            <HStack gap={2}>
                                <Button type="submit" label={copy('Save gallery details', '작품집 정보 저장')}
                                    isDisabled={editionText.title.length > 120 || editionText.note.length > 500}/>
                                <Button label={copy('Cancel', '취소')} variant="ghost" onClick={() => setEditionText(null)}/>
                            </HStack>
                        </VStack>}
                        {problem && <Text role="status">{copy('Couldn’t save that change.', '변경 사항을 저장하지 못했어요.')}</Text>}
                        {(!narrow || tab === 'preview' || loadedPreview === visiblePreview.id) &&
                            <PreviewPane key={visiblePreview.id} preview={visiblePreview} copy={copy}
                                onRefresh={async () => show(await request('view', {chat_id: view.chat_id}))}/>}
                    </VStack>}
                </VStack>
                </VStack>}
                </VStack>}
        </VStack>
    </Theme>;
}

createRoot(document.getElementById('workbench')).render(galleryOnly ? <FamilyGallery/> : <Workbench/>);
