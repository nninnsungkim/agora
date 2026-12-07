import React, {useRef, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {Button, FileInput, Heading, Stack, Text, TextArea, TextInput, Theme} from './sds/primitives.jsx';
import {ui, isKorean} from '../../web/pilot-text.mjs';

const stepNames = {ATTEMPT:'An attempt', REVISION:'A changed approach', RESULT:'A finished result'};
const maxArtifactBytes = 768 * 1024;
const focusQuestions = {
    CURIOSITY: ['Follow a question', 'What do you still want to find out? What could we look at first?'],
    CREATIVITY: ['Try a different way', 'What do you want to keep? Which part could you try a different way?'],
    CRITICAL_THINKING: ['Check an idea', 'What could we look for to tell which idea fits better?'],
    PERSISTENCE: ['Get past a snag', 'Which part is giving you trouble? Want to try one small bit, get a hand, or come back to it?'],
};

function dateLabel(value) {
    const dateOnly = /^\d{4}-\d{2}-\d{2}$/.test(value);
    return new Intl.DateTimeFormat(isKorean() ? 'ko' : 'en', {
        month:'short', day:'numeric', ...(dateOnly && {timeZone:'UTC'}),
    }).format(new Date(value));
}

function readArtifact(file) {
    return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve({filename:file.name, base64:reader.result.split(',')[1]});
        reader.onerror = () => reject(reader.error);
        reader.readAsDataURL(file);
    });
}

function CreateProject({child, suggestion, busy, submit}) {
    const [goal, setGoal] = useState('');
    const [finish, setFinish] = useState('');
    const [candidate, setCandidate] = useState(null);
    return <details className="agora-project-section">
        <summary>{ui('New project')}</summary>
        <form onSubmit={event => {
            event.preventDefault();
            void submit('/family/project/start', {child_id:child, candidate_id:candidate,
                goal:goal.trim(), finish_when:finish.trim()}).then(saved => {
                if (saved) { setGoal(''); setFinish(''); setCandidate(null); }
            });
        }}>
            {suggestion && <Button type="button" variant="ghost" label={ui('Use your last idea')}
                onClick={() => { setGoal(suggestion.prompt); setCandidate(suggestion.id); }}/>}
            <TextInput label={ui('What do you want to make or find out?')} value={goal} onChange={setGoal} maxLength={500}/>
            <TextArea label={ui('How will you know it is finished?')} value={finish} onChange={setFinish} htmlMaxLength={500}/>
            <Button type="submit" label={ui('Start this project')} isDisabled={busy || !goal.trim() || !finish.trim()}/>
        </form>
    </details>;
}

function Milestones({project, busy, submit}) {
    const [text, setText] = useState('');
    const [due, setDue] = useState('');
    const [focus, setFocus] = useState('');
    return <Stack as="section" className="agora-project-section" gap={2}>
        <Heading level={3}>{ui('Milestones')}</Heading>
        {project.milestones.length > 0 && <ul className="agora-project-list">
            {project.milestones.map(item => <li key={item.id}>
                <Text weight="semibold">{item.text}</Text>
                <Text as="p" display="block" color="secondary">{ui(item.met ? 'Reached' : 'Still ahead')}
                    {item.due_date && ' · ' + ui('Aim for') + ' ' + dateLabel(item.due_date)}</Text>
                {!item.met && item.focus && <Text as="p" display="block">{ui(focusQuestions[item.focus][1])}</Text>}
            </li>)}
        </ul>}
        {project.status === 'ACTIVE' && <details><summary>{ui('Add a milestone')}</summary>
            <form onSubmit={event => {
                event.preventDefault();
                void submit('/family/project/note', {project_id:project.id, kind:'MILESTONE', text:text.trim(),
                    due_date:due || null, focus:focus || null}).then(saved => {
                    if (saved) { setText(''); setDue(''); setFocus(''); }
                });
            }}>
                <TextInput label={ui('What are you working toward next?')} value={text} onChange={setText} maxLength={2000}/>
                <label>{ui('Target date (optional)')}<input type="date" value={due} onChange={e => setDue(e.target.value)}/></label>
                <label>{ui('Something to practice (optional)')}<select aria-label={ui('Something to practice (optional)')} value={focus} onChange={e => setFocus(e.target.value)}>
                    <option value="">{ui('Choose later')}</option>
                    {Object.entries(focusQuestions).map(([id, [name]]) => <option key={id} value={id}>{ui(name)}</option>)}
                </select></label>
                <Button type="submit" label={ui('Save milestone')} isDisabled={busy || !text.trim()}/>
            </form>
        </details>}
    </Stack>;
}

function RecordVersion({project, busy, submit}) {
    const [kind, setKind] = useState('ATTEMPT');
    const [text, setText] = useState('');
    const [next, setNext] = useState('');
    const [milestone, setMilestone] = useState('');
    const [met, setMet] = useState(false);
    const [finished, setFinished] = useState(false);
    const [file, setFile] = useState(null);
    const [reading, setReading] = useState(false);
    const [fileProblem, setFileProblem] = useState('');

    async function record(event) {
        event.preventDefault();
        if (busy || reading) return;
        setReading(true);
        setFileProblem('');
        try {
            const artifact = file ? await readArtifact(file) : undefined;
            const saved = await submit('/family/project/note', {project_id:project.id, kind, text:text.trim(),
                next_step:next.trim(), milestone_id:milestone || null, milestone_met:met, confirmed:finished, artifact});
            if (saved) { setText(''); setNext(''); setMilestone(''); setMet(false); setFinished(false); setFile(null); }
        } catch {
            setFileProblem(ui('Could not read that file. Choose it again.'));
        } finally {
            setReading(false);
        }
    }
    return <details className="agora-project-section">
        <summary>{ui('Record a version')}</summary>
        <form onSubmit={record}>
            <TextInput label={ui('What did your child try or make?')} value={text} onChange={setText} maxLength={2000}/>
            {kind !== 'RESULT' && <TextInput label={ui('What does your child want to try next?')}
                value={next} onChange={setNext} maxLength={500}/>}
            <details>
                <summary>{ui('Options for this try')}</summary>
                <label>{ui('What happened?')}<select aria-label={ui('What happened?')} value={kind} onChange={e => setKind(e.target.value)}>
                    {Object.entries(stepNames).map(([id, label]) => <option key={id} value={id}
                        disabled={id === 'RESULT' && !project.steps.length}>{ui(label)}</option>)}
                </select></label>
                <FileInput label={ui('Attach this version')} placeholder={ui('Choose a file')} value={file}
                    onChange={setFile} maxSize={maxArtifactBytes} accept=".txt,.md,.csv,.png,.jpg,.jpeg,.webp"
                    description={ui('One photo or text file, up to 768 KB.')} isDisabled={busy || reading}/>
                {!!project.milestones.length && <>
                    <label>{ui('Related milestone')}<select aria-label={ui('Related milestone')} value={milestone}
                        onChange={e => { setMilestone(e.target.value); setMet(false); }}>
                        <option value="">{ui('None')}</option>
                        {project.milestones.map(note => <option key={note.id} value={note.id}>{note.text}</option>)}
                    </select></label>
                    {milestone && <label className="consent"><input type="checkbox" checked={met}
                        onChange={e => setMet(e.target.checked)}/>{ui('We reached this milestone')}</label>}
                </>}
                {kind === 'RESULT' && <label className="consent"><input type="checkbox" checked={finished}
                    onChange={e => setFinished(e.target.checked)}/>{ui('We checked the result against our goal')}</label>}
            </details>
            {fileProblem && <Text as="p" display="block" role="alert">{fileProblem}</Text>}
            <Button type="submit" label={ui('Save version')} isDisabled={busy || reading || !text.trim() || (kind === 'RESULT' && !finished)}/>
        </form>
    </details>;
}

function Version({project, step, busy, submit, api}) {
    const [advice, setAdvice] = useState('');
    const [downloadProblem, setDownloadProblem] = useState('');
    const milestone = project.milestones.find(item => item.id === step.milestone_id);

    async function download() {
        setDownloadProblem('');
        try {
            const file = await api('/family/project/artifact', {project_id:project.id, step_id:step.id});
            const bytes = Uint8Array.from(atob(file.base64), character => character.charCodeAt(0));
            const url = URL.createObjectURL(new Blob([bytes], {type:file.media_type}));
            const link = document.createElement('a');
            link.href = url;
            link.download = file.filename;
            link.click();
            setTimeout(() => URL.revokeObjectURL(url), 1000);
        } catch {
            setDownloadProblem(ui('Could not open that version’s file.'));
        }
    }
    return <li>
        <Heading level={4}>{ui('Version')} {step.ordinal} · {ui(stepNames[step.kind])}</Heading>
        <Text as="p" display="block" color="secondary">{dateLabel(step.evidence.occurred_at)} · {ui(step.evidence.basis === 'TRANSCRIPT' ? 'From your conversation' : 'Recorded by a parent')}</Text>
        {milestone && <Text as="p" display="block" color="secondary">{ui('Related milestone')} · {milestone.text}</Text>}
        <Text as="p" display="block" className="agora-project-record">{step.evidence.text}</Text>
        {step.artifact && <Button type="button" variant="ghost" label={`${ui('Download')} · ${step.artifact.filename}`}
            onClick={() => void download()}/>}
        {downloadProblem && <Text as="p" display="block" role="alert">{downloadProblem}</Text>}
        {(step.chosen_direction || step.next_step) && <Text as="p" display="block">
            <strong>{ui(step.chosen_direction ? 'Your child chose' : 'Next step')}</strong> · {step.chosen_direction || step.next_step}
        </Text>}
        {step.observations?.map(note => <blockquote className="agora-project-feedback" key={note.id}>
            <Text weight="semibold">{ui('Recorded by a parent')} · {dateLabel(note.recorded_at)}</Text>
            <Text as="p" display="block" className="agora-project-record">{note.text}</Text>
        </blockquote>)}
        {step.feedback.map(note => <blockquote className="agora-project-feedback" key={note.id}>
            <Text weight="semibold">{ui(note.kind === 'BLOCKER' ? 'What got in the way' : 'Parent feedback')} · {dateLabel(note.recorded_at)}</Text>
            <Text as="p" display="block" className="agora-project-record">{note.text}</Text>
        </blockquote>)}
        <details><summary>{ui('Add feedback to this version')}</summary>
            <form onSubmit={event => {
                event.preventDefault();
                void submit('/family/project/note', {project_id:project.id, kind:'FEEDBACK',
                    reviewed_step_id:step.id, text:advice.trim()}).then(saved => { if (saved) setAdvice(''); });
            }}>
                <TextArea label={ui('What did you notice? What might help next?')} value={advice}
                    onChange={setAdvice} htmlMaxLength={2000}/>
                <Button type="submit" label={ui('Save feedback')} isDisabled={busy || !advice.trim()}/>
            </form>
        </details>
    </li>;
}

function NextDirections({project, api, submit, busy, canSuggest}) {
    const [options, setOptions] = useState([]);
    const [waiting, setWaiting] = useState(false);
    const [problem, setProblem] = useState('');
    const [own, setOwn] = useState('');

    async function getOptions() {
        setWaiting(true);
        setProblem('');
        try {
            const result = await api('/family/project/directions', {project_id:project.id});
            setOptions(result.options);
        } catch (error) {
            setProblem(projectError(error.message, 'Could not suggest a next step. Try again.'));
        } finally {
            setWaiting(false);
        }
    }

    return <Stack as="section" gap={2} className="agora-project-section" aria-label={ui('Choose the next try')}>
        <Heading level={3}>{ui('Choose the next try')}</Heading>
        {options.length ? <>
            <Text as="p" display="block" color="secondary">{ui('Talk through the choices. Your child can pick one or come up with their own.')}</Text>
            <Stack gap={2}>
                {options.map(option => <Stack as="article" gap={2} className="agora-project-option" key={option.id}>
                    <Heading level={4}>{option.title}</Heading>
                    <Text as="p" display="block">{option.action}</Text>
                    <Text as="p" display="block" color="secondary">{option.question}</Text>
                    <Button label={ui('My child picked this')} isDisabled={busy}
                        onClick={() => void submit('/family/project/choose-direction', {project_id:project.id, option_id:option.id})}/>
                </Stack>)}
            </Stack>
        </> : canSuggest && <Button label={ui(waiting ? 'Looking back at your project…' :
            project.blocker ? 'Find a way forward' : 'Get help if you’re stuck')}
            isDisabled={waiting || busy} onClick={() => void getOptions()}/>}
        <details>
            <summary>{ui('Write down your child’s idea')}</summary>
            <form onSubmit={event => {
                event.preventDefault();
                void submit('/family/project/choose-direction', {project_id:project.id,
                    step_id:project.steps.at(-1).id, own_action:own.trim()});
            }}>
                <TextInput label={ui('What do they want to try?')} value={own} onChange={setOwn} maxLength={500}/>
                <Button type="submit" label={ui('Save their choice')} isDisabled={busy || !own.trim()}/>
            </form>
        </details>
        {problem && <Text as="p" display="block" role="alert">{problem}</Text>}
    </Stack>;
}

function ProjectRecovery({project, step, submit, busy}) {
    const [blocker, setBlocker] = useState('');
    const [finish, setFinish] = useState(project.finish_when);
    return <Stack as="section" className="agora-project-section" gap={2}>
        {project.blocker && <Text as="p" display="block"><strong>{ui('What got in the way')}</strong> · {project.blocker.text}</Text>}
        {step && <details>
            <summary>{ui(project.blocker ? 'Update what’s blocking you' : 'Write down what got in the way')}</summary>
            <form onSubmit={event => {
                event.preventDefault();
                void submit('/family/project/note', {project_id:project.id, kind:'BLOCKER',
                    reviewed_step_id:step.id, text:blocker.trim()}).then(saved => { if (saved) setBlocker(''); });
            }}>
                <TextArea label={ui('What’s keeping you from the next try?')} value={blocker}
                    onChange={setBlocker} htmlMaxLength={2000}/>
                <Button type="submit" label={ui('Save what’s blocking you')} isDisabled={busy || !blocker.trim()}/>
            </form>
        </details>}
        <details>
            <summary>{ui('Adjust what counts as finished')}</summary>
            <form onSubmit={event => {
                event.preventDefault();
                void submit('/family/project/note', {project_id:project.id, kind:'FINISH_SCOPE', text:finish.trim()});
            }}>
                <TextArea label={ui('What would a smaller finished version look like?')} value={finish}
                    onChange={setFinish} htmlMaxLength={500}/>
                <Button type="submit" label={ui('Save the new finish line')}
                    isDisabled={busy || !finish.trim() || finish.trim() === project.finish_when}/>
            </form>
        </details>
        <Button type="button" variant="ghost" label={ui('Pause this project')} isDisabled={busy}
            onClick={() => void submit('/family/project/note', {project_id:project.id, kind:'PAUSE'})}/>
    </Stack>;
}

function projectError(code, fallback) {
    if (code === 'PROJECT_DIRECTION_CHANGED') return ui('The project changed. Reopen it for new ideas.');
    if (code === 'PROJECT_ALREADY_ACTIVE') return ui('Finish or pause this child’s current project first.');
    if (code === 'PROJECT_OFFER_EXPIRED') return ui('This project invitation is no longer open.');
    if (code === 'INVALID_PROJECT_ARTIFACT') return ui('Choose one supported photo or text file up to 768 KB.');
    if (/^[A-Z_]+$/.test(code)) return ui(fallback);
    return ui(code);
}

function Workspace({children, selection, setSelection, data, api, onSaved, canSuggest, onTalk}) {
    const [problem, setProblem] = useState('');
    const [busy, setBusy] = useState(false);
    const pending = useRef(null);
    const receipt = useRef(null);
    const [opened, setOpened] = useState(null);

    async function talk(project) {
        if (pending.current) return;
        pending.current = true;
        setBusy(true);
        setProblem('');
        try {
            await onTalk(project);
        } catch (error) {
            setProblem(projectError(error.message, 'Could not open live coaching. Try again.'));
        } finally {
            pending.current = null;
            setBusy(false);
        }
    }

    async function selectChild(child) {
        setOpened(null);
        setProblem('');
        try {
            await setSelection(child);
        } catch {
            setProblem(ui('Could not load these projects. Try again.'));
        }
    }

    async function submit(path, values) {
        if (pending.current) return false;
        const signature = JSON.stringify([path, values]);
        if (receipt.current?.signature !== signature) receipt.current = {signature, id:crypto.randomUUID()};
        pending.current = receipt.current.id;
        setBusy(true);
        setProblem('');
        try {
            const project = await api(path, {...values, request_id:pending.current});
            setOpened(project.id);
            onSaved(project);
            receipt.current = null;
            return true;
        } catch (error) {
            setProblem(projectError(error.message, 'Could not save this change. Try again.'));
            return false;
        } finally {
            pending.current = null;
            setBusy(false);
        }
    }

    const current = data?.projects.find(p => p.status === 'ACTIVE');
    const project = data?.projects.find(p => p.id === (opened || data.projectId)) || current || data?.projects[0];
    const lastStep = project?.steps.at(-1);
    const directionVersion = [project?.finish_when, project?.steps.slice(-3).map(step => [step.id, step.chosen_direction,
        ...step.feedback.map(note => note.id)])];
    return <Stack as="section" className="agora-project-workspace" gap={3}>
        <Heading level={1}>{ui('Projects')}</Heading>
        {children.length > 1 && <label>{ui('Child')}<select aria-label={ui('Child')} value={selection} disabled={busy}
            onChange={event => void selectChild(event.target.value)}>
            {children.map(child => <option key={child.id} value={child.id}>{child.name}</option>)}
        </select></label>}
        {selection && data && !current && <CreateProject key={selection} child={selection} suggestion={data.suggestion} busy={busy} submit={submit}/>}
        {problem && <Text as="p" role="alert">{problem}</Text>}
        {data?.projects.length > 1 && <label>{ui('Open project')}<select aria-label={ui('Open project')} value={project.id}
            onChange={event => setOpened(event.target.value)} disabled={busy}>
            {data.projects.map(entry => <option key={entry.id} value={entry.id}>{entry.goal} · {ui(
                {ACTIVE:'In progress', PAUSED:'Paused project', COMPLETED:'Completed'}[entry.status])}</option>)}
        </select></label>}
        {project && <Stack key={project.id} as="article" className="agora-project-sheet" gap={3}>
            <Heading level={2}>{project.goal}</Heading>
            <Text as="p"><strong>{ui('Done when')}</strong> · {project.finish_when}</Text>
            {(lastStep || project.next_step) && <Stack as="section" aria-label={ui('Pick up where you left off')}
                className="agora-project-resume" gap={1}>
                {lastStep && <><Heading level={3}>{ui('What we learned last time')}</Heading>
                    <Text as="p" display="block">{lastStep.evidence.text}</Text></>}
                {project.next_step && <><Heading level={3}>{ui('Next try your child picked')}</Heading>
                    <Text as="p" display="block">{project.next_step}</Text></>}
            </Stack>}
            {project.status === 'ACTIVE' && onTalk && <Button label={ui('Talk with live coaching')}
                className="agora-project-talk" isDisabled={busy} onClick={() => void talk(project)}/>}
            {project.status === 'ACTIVE' && <RecordVersion project={project} busy={busy} submit={submit}/>}
            {project.finish_changes && <details>
                <summary>{ui('Earlier finish criteria')}</summary>
                <Text as="p" display="block">{project.original_finish_when}</Text>
                {project.finish_changes.slice(0,-1).map(item => <Text as="p" display="block" key={item.id}>{item.text}</Text>)}
            </details>}
            {project.challenge_brief && !lastStep && project.status === 'ACTIVE' && <>
                <Text as="p" display="block"><strong>{ui('First try')}</strong> · {project.challenge_brief.first_try}</Text>
                <Text as="p" display="block"><strong>{ui('The challenge')}</strong> · {project.challenge_brief.stretch}</Text>
            </>}
            {project.origin_evidence?.length > 0 && <details>
                <summary>{ui('Where the idea started')}</summary>
                {project.origin_evidence.map(turn => <blockquote key={turn.source_id}>{turn.text}</blockquote>)}
            </details>}
            {project.status === 'COMPLETED' && <Text as="p" weight="semibold">{ui('Completed')}</Text>}
            {project.status === 'PAUSED' && <Stack gap={2}>
                <Text as="p" display="block">{ui('Paused project')}</Text>
                <Button label={ui('Resume this project')} isDisabled={busy || !!current}
                    onClick={() => void submit('/family/project/note', {project_id:project.id, kind:'RESUME'})}/>
            </Stack>}
            {project.status === 'ACTIVE' && lastStep && <NextDirections canSuggest={canSuggest}
                key={JSON.stringify(directionVersion)} project={project} api={api} submit={submit} busy={busy}/>}
            {project.status === 'ACTIVE' && <ProjectRecovery key={project.finish_when} project={project}
                step={lastStep} submit={submit} busy={busy}/>}
            <Milestones project={project} busy={busy} submit={submit}/>
            <Heading level={3}>{ui('Version history')}</Heading>
            {project.steps.length ? <ol className="agora-project-list">
                {[...project.steps].reverse().map(step => <Version key={step.id} project={project} step={step} busy={busy} submit={submit} api={api}/>)}
            </ol> : <Text as="p" color="secondary">{ui('Add a version after your first try.')}</Text>}
        </Stack>}
    </Stack>;
}

function Invitation({child, api, onOpen}) {
    const [data, setData] = useState(child);
    const [busy, setBusy] = useState(false);
    const [problem, setProblem] = useState('');
    const pending = useRef(false);

    async function respond(start) {
        if (pending.current) return;
        pending.current = true;
        setBusy(true);
        setProblem('');
        try {
            if (start) {
                const saved = await api('/family/project/start', {child_id:data.offer.child_id, offer_id:data.offer.id});
                onOpen(saved.child_id, saved.id);
            } else {
                await api('/family/project/dismiss-offer', {offer_id:data.offer.id});
            }
            setData(null);
        } catch (error) {
            setProblem(projectError(error.message, 'Could not save this change. Try again.'));
        } finally {
            pending.current = false;
            setBusy(false);
        }
    }

    if (!data?.offer && !data?.active) return null;
    const offer = data.offer;
    return <Stack as="section" gap={2} className="agora-project-invitation" aria-label={ui('Project invitation')}>
        <Heading level={2}>{ui(offer ? 'A project to try' : 'Your project')}</Heading>
        <Text as="p" display="block" weight="semibold">{offer?.title || data.active.goal}</Text>
        {offer ? <>
            <Text as="p" display="block">{offer.first_try}</Text>
            <details>
                <summary>{ui('What makes it a challenge?')}</summary>
                <Text as="p" display="block">{offer.stretch}</Text>
                <Text as="p" display="block"><strong>{ui('Done when')}</strong> · {offer.finish_when}</Text>
            </details>
            <Stack direction="horizontal" gap={2} wrap="wrap">
                <Button label={ui('Take on this project')} isDisabled={busy} onClick={() => void respond(true)}/>
                <Button label={ui('Maybe another time')} variant="ghost" isDisabled={busy} onClick={() => void respond(false)}/>
            </Stack>
        </> : <Button label={ui(data.active.blocked ? 'Pick up where you got stuck' : 'Open your project')} variant="ghost"
            onClick={() => onOpen(data.childId, data.active.id)}/>}
        {problem && <Text as="p" role="alert" display="block">{problem}</Text>}
    </Stack>;
}

export function mountProjectInvitation(host, api, onOpen) {
    const root = createRoot(host);
    let epoch = 0;
    return {
        async show(childId) {
            const current = ++epoch;
            const data = await api('/family/project/invitation', {child_id:childId});
            if (current !== epoch) return;
            const key = data.offer?.id || JSON.stringify(data.active);
            root.render(<Theme><Invitation key={key}
                child={{...data, childId}} api={api} onOpen={onOpen}/></Theme>);
        },
        dispose() { epoch++; root.unmount(); },
    };
}

export function mountProjects(host, api, talk) {
    const root = createRoot(host);
    let children = [], selection, results, request = 0, canSuggest = false, canTalk = false, entryRevision = 0;
    const sync = () => root.render(<Theme>
        <Workspace key={entryRevision} children={children} selection={selection} setSelection={load} data={results}
            api={api} canSuggest={canSuggest} onTalk={canTalk ? talk : null} onSaved={project => {
                if (project.child_id !== selection) return;
                const rows = results?.projects || [];
                results = {suggestion: results?.suggestion?.id === project.candidate_id ? null : results?.suggestion,
                    projects: [project, ...rows.filter(row => row.id !== project.id)]};
                sync();
            }}/>
    </Theme>);
    async function load(child, projectId) {
        const current = ++request;
        if (child !== selection) results = null;
        selection = child;
        sync();
        try {
            const next = await api('/family/inquiry', {child_id:child});
            if (current === request) { results = {...next, projectId}; sync(); }
        } catch (error) {
            if (current === request) throw error;
        }
    }
    return {
        show(people, directionsAvailable, preferred, talkAvailable) {
            children = people.filter(person => person.kind === 'CHILD');
            canSuggest = directionsAvailable;
            canTalk = talkAvailable;
            if (preferred) entryRevision++;
            const child = children.find(person => person.id === (preferred?.childId || selection)) || children[0];
            return child ? load(child.id, preferred?.projectId) : undefined;
        },
        dispose() { request++; root.unmount(); },
    };
}
