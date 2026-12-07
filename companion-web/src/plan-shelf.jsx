import {ui, isKorean, durationLabel} from '../../web/pilot-text.mjs';
import React, {useEffect, useLayoutEffect, useRef, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {Button, Heading, Stack, Text, TextInput, Theme} from './sds/primitives.jsx';
import {recheckPlanOnReturn} from '../../web/conundrums.js';
import {difficultyLabels, numberSetting, planningPayload, PlanningOptions} from './home-composer.jsx';
import {CoachingFocus, focusSummary, validFocus} from './coaching-focus.jsx';

const fullOpening = brief => brief.opening || [brief.situation, brief.first_move || brief.question].filter(Boolean).join(' ');
const opening = brief => brief.kid_opening || fullOpening(brief) || brief.parent_request || brief.title;
const visibleBrief = plan => ({...plan.brief, opening:plan.brief.kid_opening ? fullOpening(plan.brief) :
    plan.opening || opening(plan.brief)});
const minutes = guide => guide?.minutes ? durationLabel(guide.minutes) : '';
const direction = row => row.move || row.compare;
const comparable = value => value?.trim().replace(/\s+/g, ' ');
function modifiedDate(value) {
    const date = value && new Date(value);
    if (!date || !Number.isFinite(date.getTime())) return '';
    const formatted = date.toLocaleDateString(isKorean() ? 'ko-KR' : 'en-US',
        {year:'numeric', month:'short', day:'numeric'});
    return isKorean() ? formatted + ' 수정' : 'Updated ' + formatted;
}
const publicHref = value => {
    try {
        const url = new URL(value);
        return url.protocol === 'https:' && !url.username && !url.password ? url.href : null;
    } catch { return null; }
};
const fields = brief => ({
    'Title': brief.title,
    'Opening': opening(brief),
    'Time': minutes(brief.session_guide || brief.plan_preferences),
    'Difficulty': difficultyLabels[brief.plan_preferences?.difficulty] && ui(difficultyLabels[brief.plan_preferences.difficulty]),
    'Materials': brief.session_guide?.materials?.join(', '),
    'Activity': brief.session_guide?.explore,
    'Ending': brief.session_guide?.wrap_up,
    'Something to try': brief.educational_opportunity,
    'Possible directions': brief.prepared_investigations?.map(direction).filter(Boolean).join(' '),
    'Choices to read together': brief.parent_briefing?.choices?.join('\n'),
    'Where the conversation might go': brief.parent_briefing?.responses?.map(row => row.said + ' ' + row.reply).join('\n'),
    'Parent background': brief.background_facts?.map(row => [row.title, row.text, row.url].filter(Boolean).join(' ')).join('\n'),
    'Coaching focus': focusSummary(brief.plan_preferences?.coaching_weights),
});

function BackgroundFacts({facts}) {
    return facts.map(fact => <section key={fact.id}><Heading level={3}>{fact.title}</Heading>
        <Text>{fact.text}</Text> {publicHref(fact.url) && <a href={fact.url} target="_blank"
            rel="noopener noreferrer">{fact.publisher}</a>}
    </section>);
}

function ParentBriefing({brief, guide}) {
    const briefing = brief.parent_briefing;
    const clue = brief.inquiry_routes?.find(route => route.kind === 'QUESTION')?.next;
    return <details className="agora-parent-briefing">
        <summary>{ui('1-minute parent briefing')}</summary>
        <Stack gap={3}>
            {briefing?.choices?.length > 0 && <section>
                <Heading level={3} accessibilityLevel={2}>{ui('Choices to read together')}</Heading>
                <ol>{briefing.choices.map(choice => <li key={choice}>{choice}</li>)}</ol>
            </section>}
            {briefing?.responses?.length > 0 ? <section>
                <Heading level={3} accessibilityLevel={2}>{ui('If your child says…')}</Heading>
                <dl>{briefing.responses.map(({said, reply}) => <React.Fragment key={said}>
                    <dt>{said}</dt><dd>{reply}</dd>
                </React.Fragment>)}</dl>
            </section> : clue && <section>
                <Heading level={3} accessibilityLevel={2}>{ui('Next clue')}</Heading><Text>{clue}</Text>
            </section>}
            {guide?.explore && <section><Heading level={3} accessibilityLevel={2}>{ui('Activity')}</Heading><Text>{guide.explore}</Text></section>}
        </Stack>
    </details>;
}

function OnePageConversation({brief, activity}) {
    const guide = brief.session_guide;
    const branches = brief.parent_briefing?.responses || [];
    const choices = brief.parent_briefing?.choices || [];
    const facts = (brief.background_facts || []).filter(fact => publicHref(fact.url));
    const routes = (brief.inquiry_routes || []).filter(route => route.next && route.when &&
        !branches.some(row => comparable(row.reply) === comparable(route.next)));
    return <Stack as="section" gap={3} className="agora-one-page">
        {brief.reading_point && <section><Heading level={3}>{ui('Where you stopped')}</Heading>
            <Text as="p">{brief.book} · {brief.reading_point}</Text></section>}
        {brief.event_date && <Text as="p" type="label">{(isKorean() ? '이 대화의 기준 날짜 · ' : 'Discussing events as of · ') + brief.event_date}</Text>}
        {!brief.reading_point && brief.origin === 'HOME_BOOK' && brief.parent_request && <section>
            <Heading level={3}>{ui('Where you stopped')}</Heading><Text as="p">{brief.parent_request}</Text>
        </section>}
        {brief.educational_opportunity && <section><Heading level={3}>{ui('What you’ll explore')}</Heading>
            <Text as="p">{brief.educational_opportunity}</Text></section>}
        {!!guide?.materials?.length && <section><Heading level={3}>{ui('Materials')}</Heading>
            <Text as="p">{guide.materials.join(', ')}</Text></section>}
        <section className="agora-plan-opening"><Heading level={3}>{ui('Start here')}</Heading>
            <Text as="p" display="block" id="plan-opening">{opening(brief)}</Text>
        </section>
        {activity && <section className="agora-plan-activity"><Heading level={3}>
            {isKorean() ? '함께 해볼 일' : 'What to do together'}</Heading>
            <Text as="p" display="block">{activity}</Text></section>}
        {brief.kid_opening && fullOpening(brief) && comparable(fullOpening(brief)) !== comparable(opening(brief)) &&
            <details><summary>{ui('Read the full setup')}</summary><Text as="p">{fullOpening(brief)}</Text></details>}
        {!!choices.length && <section><Heading level={3}>{ui('Choices to read together')}</Heading>
            <ol>{choices.map(choice => <li key={choice}>{choice}</li>)}</ol></section>}
        {(branches.length > 0 || routes.length > 0) && <section><Heading level={3}>{ui('Where the conversation might go')}</Heading>
            <dl>{branches.map(({said, reply}) => <React.Fragment key={said}><dt>{said}</dt><dd>{reply}</dd></React.Fragment>)}
            {!branches.length && routes.map(route => <React.Fragment key={route.id}><dt>{route.when}</dt><dd>{route.next}</dd></React.Fragment>)}</dl>
        </section>}
        {guide?.wrap_up && <section><Heading level={3}>{ui('To finish')}</Heading><Text as="p">{guide.wrap_up}</Text></section>}
        {!!facts.length && <details><summary>{ui('Parent background')}</summary>
            <BackgroundFacts facts={facts}/>
        </details>}
    </Stack>;
}

function WorkbenchEvidence({reference, load}) {
    const [record, setRecord] = useState(null);
    const [failed, setFailed] = useState(false);
    const [playing, setPlaying] = useState(false);
    const ko = isKorean();
    async function open() {
        try {
            setRecord(await load(reference));
            setFailed(false);
        } catch { setFailed(true); }
    }
    return <Stack as="section" gap={2} aria-label={ko ? '작품 기록' : 'Project evidence'}>
        {!record && <Button label={ko ? '아이가 작업실에 쓴 말' : 'What your child wrote'}
            variant="ghost" clickAction={open}/>}
        {failed && <Text role="status">{ko ? '이 기록은 더 이상 볼 수 없어요.' : 'This record is no longer available.'}</Text>}
        {record && <>
            <blockquote className="agora-workbench-quote">{record.text}</blockquote>
            <Button label={playing ? (ko ? '미리보기 닫기' : 'Close preview')
                : (ko ? '당시 작품 열기' : 'Try that version')} variant="ghost"
                onClick={() => setPlaying(open => !open)}/>
            {playing && <iframe className="agora-workbench-version" src={record.url} title={record.title}
                sandbox="allow-scripts" referrerPolicy="no-referrer"/>}
        </>}
    </Stack>;
}

function PlanContent({brief, previous, preparation, recording, actions, loadWorkEvidence}) {
    const guide = brief.session_guide;
    const current = fields(brief);
    const activity = comparable(guide?.explore) !== comparable(current.Opening) ? guide?.explore : null;
    const routes = brief.inquiry_routes || [];
    const shown = new Set([current.Opening, activity, ...routes.flatMap(route => [route.opening, route.next])]
        .map(comparable));
    const extraDirections = (brief.prepared_investigations || [])
        .filter(item => direction(item) && !shown.has(comparable(direction(item))));
    const old = previous && fields(previous);
    const changed = old && Object.keys(current).filter(name => (current[name] || '') !== (old[name] || ''));
    const reference = brief.source;
    const citation = publicHref(reference?.url);
    const rights = publicHref(reference?.rights_url);
    const fact = citation && brief.origin === 'TIMELY_PUBLIC_TOPIC' && brief.source_fact;
    const showBriefing = brief.parent_briefing || (reference && brief.origin === 'AUTHORED_STARTER');
    const original = brief.kid_opening && fullOpening(brief);
    const onePage = brief.parent_briefing?.format === 'one_page';
    return <>
        {current.Time && <Text type="label" color="secondary">{current.Time}</Text>}
        <Heading level={2} accessibilityLevel={1} id="plan-title">{brief.title}</Heading>
        {!recording ? <OnePageConversation brief={brief} activity={activity}/> : <>
        <section className="agora-plan-opening"><Heading level={3} accessibilityLevel={2}>{ui('Say this first')}</Heading>
            <Text as="p" id="plan-opening">{current.Opening}</Text></section>
        {original && original !== current.Opening && <details><summary>{ui('Read the full setup')}</summary>
            <Text as="p">{original}</Text>
        </details>}
        {!!brief.background_facts?.length && <Stack as="section" gap={1} className="agora-parent-background">
            <Heading level={3} accessibilityLevel={2}>{ui('Before you talk')}</Heading>
            <BackgroundFacts facts={brief.background_facts.slice(0, 3)}/>
        </Stack>}
        {!!guide?.materials?.length && <Text type="label" color="secondary">{ui('You’ll need:')} {guide.materials.join(', ')}</Text>}
        {showBriefing && <ParentBriefing brief={brief} guide={guide}/>}
        </>}
        {actions}
        {!recording && <>
        {!!brief.possible_perspectives?.length && <details><summary>{ui('Parent reference')}</summary>
            <ul>{brief.possible_perspectives.map(text => <li key={text}>{text}</li>)}</ul>
        </details>}
        {!onePage && (routes.length > 0 || extraDirections.length > 0) &&
            <details><summary>{ui('Ideas for the conversation')}</summary>
            {!!routes.length &&
            <section className="agora-route-preview">
            {routes.map(route => <section key={route.id} data-route-kind={route.kind}>
                <Heading level={3} accessibilityLevel={2}>{ui(route.kind === 'QUESTION' ? 'Follow a question' : 'Try it together')}</Heading>
                {route.kind === 'ACTION' || route.opening !== current.Opening ? <Text>{route.opening}</Text> : null}
                {route.when && route.next && <section className="agora-route-then">
                    <Text as="p" type="label" color="secondary">{route.when}</Text><Text as="p">{route.next}</Text></section>}
            </section>)}
            </section>}
            {!!extraDirections.length && <ul>{extraDirections.map(item => <li key={item.id || direction(item)}>
                {item.title && <strong>{item.title}</strong>}
                <p>{direction(item)}</p>
                {item.when_to_use && <p><strong>{ui('When to try it')}</strong> · {item.when_to_use}</p>}
                {item.small_hint && <p><strong>{ui('A small hint')}</strong> · {item.small_hint}</p>}
                {item.extension && <p><strong>{ui('Go further')}</strong> · {item.extension}</p>}
                {item.skip_when && <p><strong>{ui('When to skip it')}</strong> · {item.skip_when}</p>}
            </li>)}</ul>}
        </details>}
        {brief.origin === 'FAMILY_CONTINUATION' && brief.parent_brief && <details>
            <summary>{ui('From your family history')}</summary>
            <blockquote>{brief.parent_brief}</blockquote>
        </details>}
        {brief.workbench_ref && <WorkbenchEvidence key={brief.workbench_ref.source_id + ':' + brief.workbench_ref.revision}
            reference={brief.workbench_ref} load={loadWorkEvidence}/>}
        {citation && (rights || !brief.background_facts?.some(f => f.url === citation)) && <details>
            <summary>{ui(fact ? 'Background from the source' : 'Reference')}</summary>
            {fact && <p>{fact}</p>}
            <a className="agora-text-action" href={citation} target="_blank" rel="noopener noreferrer">
                {reference.title || reference.publisher || ui('Open source')}
            </a>
            {reference.publisher && reference.rights_label && <Text as="p" display="block" type="supporting" color="secondary">
                {reference.publisher} · {rights ? <a href={rights} target="_blank" rel="noopener noreferrer">{ui(reference.rights_label)}</a>
                    : ui(reference.rights_label)}
            </Text>}
            {reference.adaptation && <Text as="p" display="block" type="supporting">{reference.adaptation}</Text>}
        </details>}
        {['QUEUED', 'PREPARING', 'PREPARING_RELEVANCE'].includes(preparation) &&
            <Text as="p" type="label" color="secondary" role="status">{ui('Preparing extra questions. You can save or start now.')}</Text>}
        {changed?.length > 0 && <Text as="p" className="agora-change-summary">{(isKorean() ? '바뀐 부분 · ' : 'Updated · ') + changed.map(name => ui(name)).join(', ')}</Text>}
        {changed && <details><summary>{ui("What changed")}</summary>
            {changed.length ? <dl>{changed.map(name => <React.Fragment key={name}>
                <dt>{ui(name)}</dt><dd><del>{old[name] || ui('None')}</del><br/>{current[name] || ui('None')}</dd>
            </React.Fragment>)}</dl> : <p>{ui("No changes to the plan.")}</p>}
        </details>}
        </>}
    </>;
}

function RecordingSetup({setup}) {
    const slot = useRef(null);
    useLayoutEffect(() => setup.mount(slot.current), [setup]);
    return <section ref={slot} className="agora-recording-dock"/>;
}

function Editor({plan, previous, saved, preparation, recording, busy, notice, error,
                onRevise, onUndo, onSave, onStart, onClose, onCancelRecording, onAlternate, onCustomize, loadWorkEvidence}) {
    const [change, setChange] = useState('');
    const [newOpening, setNewOpening] = useState(null);
    const [settings, setSettings] = useState({minutes:'', difficulty:null});
    const title = useRef(null);
    useEffect(() => { title.current?.focus({preventScroll:true}); }, []);
    const dirty = !saved || saved.id !== plan.id;
    const savedWeights = plan.brief.plan_preferences?.coaching_weights;
    const focusChanged = settings.coaching_weights && focusSummary(settings.coaching_weights) !== focusSummary(savedWeights);
    const currentOpening = opening(visibleBrief(plan));
    const editingOpening = newOpening !== null && newOpening.trim() !== currentOpening;
    const otherChanges = !!(change.trim() || settings.minutes || settings.difficulty || focusChanged);
    const changed = editingOpening || otherChanges;
    const invalid = (settings.minutes && !numberSetting(settings.minutes, 1, 120)) || !validFocus(settings.coaching_weights);
    const readyRoutes = preparation?.route_version && preparation.inquiry_routes?.length === 2 ? preparation : null;
    const actions = !recording && <section className="agora-plan-actions" aria-label={ui("Use this plan")}>
        <Button variant="primary" label={ui('Start together')} isDisabled={busy || changed || invalid}
            onClick={() => onStart(readyRoutes?.route_version)}/>
        <Button data-action="reopen-planning" variant="secondary" label={isKorean() ? '다시 이야기하기' : 'Talk it through'}
            isDisabled={busy || changed || invalid} onClick={onCustomize}/>
        {dirty && <Button variant="ghost" label={saved ? ui('Save changes') : ui('Save for later')}
            isDisabled={busy || changed || invalid} onClick={() => onSave(readyRoutes?.route_version)}/>}
    </section>;
    return <Stack as="section" gap={3} className="agora-plan-detail" aria-label={ui("Plan review")}>
        <header className="agora-plan-bar" ref={title} tabIndex={-1}>
            <Button label={ui(recording ? 'Back to the plan' : 'Back to ideas')} variant="ghost" size="sm"
                isDisabled={busy} onClick={recording ? onCancelRecording : onClose}/>
        </header>
        {!recording && plan.brief.alternate_intent && (plan.id.startsWith('AG') ||
            (plan.id.startsWith('SI_') && plan.brief.alternate_intent.id?.startsWith('SI_'))) &&
            <Button size="sm" variant="ghost" isDisabled={busy || changed}
                label={(isKorean() ? '다른 방향 · ' : 'Another direction · ') + plan.brief.alternate_intent.title}
                onClick={() => onAlternate(plan.brief.alternate_intent.id)}/>}
        <PlanContent brief={{...visibleBrief(plan),
            inquiry_routes:readyRoutes?.inquiry_routes || plan.brief.inquiry_routes,
            prepared_investigations:preparation?.directions || plan.brief.prepared_investigations}}
            previous={previous && visibleBrief(previous)} preparation={preparation?.status} recording={recording}
            actions={actions} loadWorkEvidence={loadWorkEvidence}/>
        {recording ? <RecordingSetup setup={recording}/> : <>
        {saved && <Text type="label" color="secondary">{dirty ? (isKorean() ? '수정 중인 버전 ' : 'Editing version ') : (isKorean() ? '저장한 버전 ' : 'Saved version ')}{saved.version}</Text>}
        {previous && <Button label={ui('Undo last change')} variant="ghost" size="sm" isDisabled={busy} onClick={onUndo}/>}
        <details className="agora-plan-editor" open={changed || undefined}>
        <summary>{ui('Adjust this plan')}</summary>
        <details className="agora-plan-edit-settings">
            <summary>{isKorean() ? '첫 질문 직접 쓰기' : 'Edit the opening line'}</summary>
            <form className="agora-plan-edit" onSubmit={async event => {
                event.preventDefault();
                if (!editingOpening || !newOpening.trim() || otherChanges || busy) return;
                if (await onRevise('', {}, readyRoutes?.route_version, newOpening.trim())) setNewOpening(null);
            }}>
                <TextInput label={isKorean() ? '내가 하고 싶은 첫마디' : 'Your opening line'}
                    value={newOpening ?? currentOpening} onChange={setNewOpening} maxLength={600}
                    controlClassName="agora-planning-input" isReadOnly={busy || otherChanges}/>
                <Button type="submit" variant="secondary" label={isKorean() ? '이 문장 쓰기' : 'Use this wording'}
                    isDisabled={busy || otherChanges || !editingOpening || !newOpening.trim()}/>
            </form>
        </details>
        <CoachingFocus value={settings.coaching_weights || savedWeights} disabled={busy || editingOpening}
            onChange={coaching_weights => setSettings({...settings, coaching_weights})}
            changed={Boolean(focusChanged) || !!invalid && !!settings.coaching_weights}
            onApply={async () => {
                if (await onRevise('', planningPayload({coaching_weights:settings.coaching_weights}), readyRoutes?.route_version))
                    setSettings(old => ({...old, coaching_weights:undefined}));
            }}/>
        <form className="agora-plan-edit" onSubmit={event => {
            event.preventDefault();
            if (otherChanges && !editingOpening && !invalid && !busy) void onRevise(change.trim() || (settings.difficulty ? ui('Use my time and difficulty.') : ''),
                planningPayload(settings), readyRoutes?.route_version).then(ok => {
                    if (ok) { setChange(''); setSettings({minutes:'', difficulty:null}); }
                });
        }}>
            <TextInput label={ui("Change this plan")} value={change} onChange={setChange} maxLength={160}
                controlClassName="agora-planning-input"
                placeholder={ui("We have five minutes and no glue")} isReadOnly={busy || editingOpening}/>
            <Button type="submit" label={ui("Update plan")} variant="secondary" isDisabled={!otherChanges || editingOpening || !!invalid || busy}/>
            <details className="agora-plan-edit-settings">
                <summary>{ui('Time and difficulty')}</summary>
                <PlanningOptions settings={settings} onChange={setSettings} disabled={busy || editingOpening}/>
            </details>
        </form>
        </details>
        </>}
        <p className="agora-plan-status" role="status">{notice}</p>
        {error && <p role="alert">{error}</p>}
    </Stack>;
}

export function createPlanShelf(host, {api, getChild, childName, onStart, onReviewChange, onOutdated, onResume, onCustomize}) {
    const root = createRoot(host);
    const doc = host.ownerDocument;
    const checking = doc.createElement('p');
    checking.className = 'agora-plan-shelf';
    checking.setAttribute('role','status');
    checking.textContent = ui('Checking your plans…'); checking.hidden = true;
    host.before(checking);
    let savedPlans = [], planningDrafts = [], listError = '', error = '', notice = '', child = getChild();
    let current = null, saved = null, before = [], draft = null, busy = false, disposed = false;
    let epoch = 0, listRequest = 0, loading = false, planningOwned = false, previousPlanId = null;
    let preparation = null, preparationTimer, preparationRequest = 0;
    let recording = null;

    function trackPreparation({warmIfMissing = false} = {}) {
        clearTimeout(preparationTimer);
        const ticket = ++preparationRequest;
        const scope = getChild();
        const id = current?.id;
        preparation = null;
        if (!id || current.brief.prepared_investigations?.length) return;
        const selection = {child_id:scope, starter:{id}};
        const relevant = () => !disposed && ticket === preparationRequest && current?.id === id && scope === getChild();
        async function poll() {
            try {
                let result = await api('/family/plans/preparation', selection);
                if (!relevant()) return;
                if (warmIfMissing && result.status === 'NOT_REQUESTED' && !busy) {
                    warmIfMissing = false;
                    await api('/session-ideas/prepare', {child_id:scope, id});
                    if (!relevant()) return;
                    result = await api('/family/plans/preparation', selection);
                }
                if (!relevant()) return;
                if (preparation?.status !== result.status || preparation?.route_version !== result.route_version) {
                    preparation = result; render();
                }
                if (['QUEUED', 'PREPARING'].includes(result.status)) {
                    warmIfMissing = false;
                    preparationTimer = setTimeout(poll, 600);
                }
            } catch {
                // Preparation is optional. Saving and opening are independently
                // source-checked by their existing routes.
                if (relevant()) { preparation = null; render(); }
            }
        }
        void poll();
    }

    function render() {
        if (disposed) return;
        root.render(<Theme>
            {loading && <Stack as="section" gap={3} className="agora-plan-detail" aria-label={ui('Plan review')}>
                <header className="agora-plan-bar">
                    <Button label={ui('Back to ideas')} variant="ghost" size="sm" onClick={() => close()}/>
                </header>
                <Text as="p" role="status">{ui('Opening plan…')}</Text>
            </Stack>}
            {current && <Editor plan={current} saved={saved} previous={before.at(-1)}
                loadWorkEvidence={reference => api('/workbench/evidence/open', {child_id:getChild(),
                    record_id:reference.source_id, revision:reference.revision})}
                preparation={preparation} recording={recording} notice={notice} busy={busy} error={error} key={epoch}
                onCancelRecording={() => {
                    if (!recording?.canCancel()) return;
                    recording = null; notice = ''; render();
                }}
                onClose={close} onUndo={undo} onAlternate={id => open({id})}
                onCustomize={() => onCustomize(current, saved)}
                onRevise={revise} onSave={version => commit(false,version)} onStart={version => commit(true,version)}/>}
            {!current && !loading && <>
                {error && <p role="alert">{error}</p>}
                {previousPlanId && savedPlans.some(row => row.plan_id === previousPlanId) &&
                    <Button variant="secondary" label={isKorean() ? '최신 계획 열기' : 'Open the latest plan'}
                        onClick={() => open(savedPlans.find(row => row.plan_id === previousPlanId))}/>}
                {listError && <p role="alert">{listError} <Button label={ui("Reload saved plans")} size="sm" onClick={loadList}/></p>}
                {!!savedPlans.length && <section className="agora-saved-plans" aria-labelledby="agora-saved-title">
                    <Heading level={2} id="agora-saved-title">{ui('My plans')}</Heading>
                    <ul>{savedPlans.map(row => <li key={row.plan_id}><Button variant="ghost" label={row.title}
                        onClick={() => open(row)}/><small>{[childName(), modifiedDate(row.updated_at),
                            row.brief?.plan_preferences?.minutes && durationLabel(row.brief.plan_preferences.minutes),
                            (isKorean() ? '버전 ' : 'Version ') + row.version].filter(Boolean).join(' · ')}</small></li>)}</ul>
                </section>}
                {!!planningDrafts.length && <section className="agora-saved-plans" aria-label={isKorean() ? '기획 중인 대화' : 'Planning conversations'}>
                    <Heading level={2}>{isKorean() ? '계속 이야기하기' : 'Continue planning'}</Heading>
                    <ul>{planningDrafts.map(row => <li key={row.id}><Button variant="ghost"
                        data-draft-id={row.id} label={row.title || (isKorean() ? '새 계획' : 'New plan')}
                        onClick={() => onResume(row.id)}/><small>{modifiedDate(row.updated_at)}</small></li>)}</ul>
                </section>}
                {draft && <section className="agora-saved-plans" aria-labelledby="agora-draft-title">
                    <Heading level={2} id="agora-draft-title">{ui('In progress')}</Heading>
                    <Button variant="ghost" label={draft.current.brief.title} onClick={resumeDraft}/>
                </section>}
            </>}
        </Theme>);
    }

    async function loadList() {
        const ticket = ++listRequest;
        const scope = getChild();
        if (!scope) { savedPlans = []; planningDrafts = []; render(); return; }
        const drafts = api('/family/planning/status', {child_id:scope}).then(result => {
            if (disposed || ticket !== listRequest || scope !== getChild()) return;
            planningDrafts = result.drafts || [];
            render();
        }).catch(() => {
            if (!disposed && ticket === listRequest && scope === getChild()) { planningDrafts = []; render(); }
        });
        try {
            const result = await api('/family/plans/list', {child_id:scope});
            if (disposed || ticket !== listRequest || scope !== getChild()) return;
            savedPlans = result.plans; listError = '';
            if (saved && !busy && !savedPlans.some(row => row.id === saved.id)) {
                unavailable(ui('That saved version is no longer current. Open a current plan to continue.'));
            }
        } catch (failure) {
            if (disposed || ticket !== listRequest || scope !== getChild()) return;
            savedPlans = []; listError = failure.message || ui('Couldn’t open saved plans.');
        }
        render();
        await drafts;
    }

    function close({keepDraft = true} = {}) {
        ++epoch;
        clearTimeout(preparationTimer);
        ++preparationRequest;
        preparation = null;
        recording = null;
        if (keepDraft && current && current.id !== saved?.id && !planningOwned) draft = {current, saved, before};
        planningOwned = false; previousPlanId = null;
        loading = false; busy = false; current = null; saved = null; before = []; error = ''; notice = '';
        onReviewChange(false); render();
    }

    function invalidate() {
        ++listRequest; savedPlans = []; planningDrafts = []; draft = null;
        close({keepDraft: false});
    }

    function unavailable(message) {
        const oldPlan = saved?.plan_id;
        invalidate();
        previousPlanId = oldPlan;
        error = message || ui('This plan is no longer current. Open an available plan to continue.');
        onOutdated();
        render();
    }

    async function verifyThese(plans) {
        const child_id = getChild();
        const ids = new Set(plans.filter(Boolean).map(plan => plan.id));
        await Promise.all([...ids].map(id => api('/family/plans/preview', {child_id, starter:{id}})));
    }

    const foreground = recheckPlanOnReturn(doc, {
        active:() => host.getClientRects().length && (current || draft || savedPlans.length || planningDrafts.length || loading),
        cover(concealed) { host.hidden = concealed; checking.hidden = !concealed; },
        async verify() {
            await verifyThese([saved, current, before.at(-1), draft?.current, draft?.saved]);
            await loadList();
        },
        async unavailable(failure) { unavailable(failure.message); await loadList(); },
    });

    async function undo() {
        if (!current || busy || !before.length) return;
        const ticket = epoch;
        busy = true; error = '';
        try {
            await verifyThese([saved, before.at(-1)]);
            if (disposed || ticket !== epoch) return;
            if (planningOwned) {
                await api('/family/planning/open', {child_id:getChild(), starter:{id:before.at(-1).id},
                    reviewed:true, ...(saved && {plan_id:saved.plan_id, plan_version:saved.version})});
                if (disposed || ticket !== epoch) return;
            }
            current = before.pop(); notice = ui('Previous wording restored.');
            trackPreparation();
        } catch (failure) {
            if (!disposed && ticket === epoch) { unavailable(failure.message); void loadList(); }
        } finally {
            if (!disposed && ticket === epoch) { busy = false; render(); }
        }
    }

    async function explainFailure(ticket, failure) {
        if (disposed || ticket !== epoch) return;
        try { await verifyThese([current, saved]); }
        catch (invalid) {
            if (!disposed && ticket === epoch) { unavailable(invalid.message); void loadList(); }
            return;
        }
        if (!disposed && ticket === epoch) { error = failure.message; notice = ''; }
    }

    async function open(choice, edit = '', coachingWeights, asIs = false) {
        const ticket = ++epoch, stamp = foreground.sequence, scope = getChild();
        planningOwned = false; previousPlanId = null;
        current = null; saved = null; before = []; error = ''; notice = ''; busy = false; recording = null;
        loading = true; onReviewChange(true); render();
        try {
            const record = choice.plan_id ?
                (await api('/family/plans/open', {child_id:scope, plan_id:choice.plan_id, version:choice.version})).plan :
                {id:choice.id, opening:choice.opening, brief:asIs
                    ? (await api('/family/plans/preview', {child_id:scope, starter:{id:choice.id},
                        ...(choice.catalog_revision && {catalog_revision:choice.catalog_revision})})).brief
                    : await api('/session-ideas/prepare', {child_id:scope, id:choice.id})};
            if (!choice.plan_id && asIs && record.brief.starter_id) record.id = record.brief.starter_id;
            if (stamp !== foreground.sequence && ticket === epoch) await verifyThese([record]);
            if (disposed || ticket !== epoch || scope !== getChild()) return false;
            current = record; saved = choice.plan_id ? record : null; loading = false;
            if (saved && !savedPlans.some(row => row.plan_id === saved.plan_id)) savedPlans = [saved, ...savedPlans];
            trackPreparation({warmIfMissing:!!choice.plan_id && !edit && !asIs}); render();
            if (coachingWeights && !saved && focusSummary(coachingWeights) !== focusSummary(record.brief.plan_preferences?.coaching_weights))
                return revise(edit, {coaching_weights:coachingWeights});
            if (edit) return revise(edit);
            return true;
        } catch (failure) {
            if (disposed || ticket !== epoch) return false;
            unavailable(failure.message);
            void loadList();
            return false;
        }
    }

    async function resumeDraft() {
        if (!draft || loading || busy) return;
        const ticket = ++epoch, pending = draft;
        loading = true; onReviewChange(true); render();
        try {
            await verifyThese([pending.current, pending.saved, ...pending.before]);
            if (disposed || ticket !== epoch) return;
            ({current, saved, before} = pending);
            draft = null; loading = false;
            trackPreparation({warmIfMissing:true}); render();
        } catch (failure) {
            if (!disposed && ticket === epoch) unavailable(failure.message);
        }
    }

    async function revise(words, planning = {}, routeVersion, exactOpening) {
        if (!current || busy) return false;
        const ticket = epoch;
        busy = true; error = ''; notice = ui('Updating this plan…'); render();
        try {
            const result = await api('/family/plans/revise', {child_id:getChild(), starter:{id:current.id},
                text:words, planning, ...(exactOpening && {opening:exactOpening}),
                ...(routeVersion && {route_version:routeVersion}), request_id:crypto.randomUUID()});
            if (disposed || ticket !== epoch) return false;
            const next = result.choices[0];
            if (!next?.brief) throw Error(ui('Couldn’t revise this plan.'));
            if (next.id !== current.id) before.push(current);
            current = next; notice = ui('Review your changes.');
            trackPreparation({warmIfMissing:true});
            return true;
        } catch (failure) {
            await explainFailure(ticket, failure);
            return false;
        } finally {
            if (!disposed && ticket === epoch) { busy = false; render(); }
        }
    }

    async function commit(start, routeVersion) {
        if (!current || busy) return;
        const ticket = epoch, scope = getChild();
        busy = true; error = ''; notice = start ? ui('Opening…') : ui('Saving…'); render();
        try {
            if (!saved || current.id !== saved.id) {
                const data = await api('/family/plans/save', {child_id:scope, starter:{id:current.id},
                    ...(routeVersion && {route_version:routeVersion}),
                    ...(saved && {plan_id:saved.plan_id, expected_version:saved.version})});
                if (disposed || ticket !== epoch) return;
                current = saved = data.plan; before = []; notice = ui('Saved for later.');
                trackPreparation(); void loadList();
            }
            if (start) {
                const setup = await onStart(saved, scope);
                if (disposed || ticket !== epoch) return;
                if (!setup) close();
                else { recording = setup; notice = ''; }
            }
        } catch (failure) {
            await explainFailure(ticket, failure);
        } finally {
            if (!disposed && ticket === epoch) { busy = false; render(); }
        }
    }

    return {
        open,
        async accept(result, previous) {
            const next = result.choice;
            if (!next?.id || !next.brief || (result.saved?.child_id && result.saved.child_id !== getChild())) return false;
            const prior = current || (previous?.brief ? previous : null);
            if (prior && prior.id !== next.id) before.push(prior);
            else if (!prior) before = [];
            ++epoch; current = next; saved = result.saved || null; recording = null; planningOwned = true;
            if (saved?.id === next.id) before = [];
            draft = null; busy = false; loading = false; error = ''; notice = '';
            onReviewChange(true); trackPreparation(); render(); void loadList();
            return true;
        },
        async refresh() {
            if (child !== getChild()) { child = getChild(); invalidate(); }
            await loadList();
        },
        close,
        invalidate,
        dispose() {
            disposed = true; ++epoch; ++listRequest; foreground.dispose();
            clearTimeout(preparationTimer);
            checking.remove(); root.unmount();
        },
    };
}

