import {ui, isKorean} from '../../web/pilot-text.mjs';
import React, {useEffect, useState} from 'react';
import {createPortal} from 'react-dom';
import {createRoot} from 'react-dom/client';
import {Button, Heading, Selector, Stack, Text, TextInput, Theme} from './sds/primitives.jsx';
import {CoachingFocus, validFocus} from './coaching-focus.jsx';
import {FeedShelves, TopicShelves} from './feed-shelves.jsx';
import {sourceUrl} from '../../web/conundrums.js';

function allowReturnFocus(heading) {
    if (heading) heading.tabIndex = -1;
}

export const difficultyLabels = {GENTLE: 'Simple', BALANCED: 'Balanced', CHALLENGING: 'More challenging'};

export function numberSetting(value, min, max) {
    return /^\d+$/.test(value) && Number(value) >= min && Number(value) <= max;
}

export function planningPayload({minutes, difficulty, coaching_weights}) {
    return {...(minutes && {minutes: Number(minutes)}), ...(difficulty && {difficulty}),
        ...(coaching_weights && validFocus(coaching_weights) && {coaching_weights:
            Object.fromEntries(Object.entries(coaching_weights).map(([key,value]) => [key,Number(value)]))})};
}

export function PlanningOptions({settings, onChange, disabled}) {
    const badTime = settings.minutes && !numberSetting(settings.minutes, 1, 120);
    return <Stack gap={2} className="agora-planning-fields">
        <TextInput label={ui('Time in minutes')} value={settings.minutes} inputMode="numeric" size="sm"
            onChange={minutes => onChange({...settings, minutes})} isDisabled={disabled}
            placeholder={ui('Let the plan suggest a time')} controlClassName="agora-planning-input"
            status={badTime ? {type: 'error', message: ui('Enter 1 to 120 minutes.')} : undefined}/>
        <Selector label={ui('Difficulty')} value={settings.difficulty || 'ANY'} size="sm" isDisabled={disabled}
            controlClassName="agora-planning-choice"
            options={Object.entries({ANY: 'Any difficulty', ...difficultyLabels})
                .map(([value, label]) => ({value, label: ui(label)}))}
            onChange={choice => onChange({...settings, difficulty: choice === 'ANY' ? null : choice})}/>
    </Stack>;
}

function ChildAge({age, disabled, onSave}) {
    const [value, setValue] = useState('');
    useEffect(() => setValue(age == null ? '' : String(age)), [age]);
    const badAge = value && !numberSetting(value, 3, 18);
    const changed = value !== (age == null ? '' : String(age));
    return <form className="agora-plan-edit" onSubmit={event => {
        event.preventDefault();
        if (!disabled && changed && !badAge) onSave(value ? Number(value) : null);
    }}>
        <TextInput label={ui('Child’s age')} value={value} inputMode="numeric" size="sm" onChange={next => setValue(next)}
            controlClassName="agora-planning-input"
            placeholder={ui('Optional')} isDisabled={disabled}
            status={badAge ? {type:'error', message:ui('Enter an age from 3 to 18, or leave it blank.')} : undefined}/>
        <Button label={ui('Save age')} type="submit" size="sm" isDisabled={disabled || !changed || !!badAge}/>
    </form>;
}

function FeaturedSessions({disabled, onMoon, onBook}) {
    const [open, setOpen] = useState(false);
    const [line, setLine] = useState('');
    const input = React.useRef(null);
    useEffect(() => { if (open) input.current?.focus(); }, [open]);
    return <Stack gap={2} className="agora-featured-sessions">
        <Stack direction="horizontal" wrap="wrap" gap={2}>
            <Button label={ui("What's behind my thumb?")} variant="secondary" size="sm"
                isDisabled={disabled} onClick={onMoon}/>
            <Button label={ui('Talk about our book')} variant="secondary" size="sm"
                aria-expanded={open} aria-controls="agora-book-form" isDisabled={disabled}
                onClick={() => setOpen(!open)}/>
        </Stack>
        {open && <form id="agora-book-form" className="agora-plan-edit" onSubmit={event => {
            event.preventDefault();
            if (!disabled && line.trim()) onBook(line.trim());
        }}>
            <TextInput ref={input} label={ui('What are you reading, and where did you stop?')}
                value={line} onChange={setLine} maxLength={160} isReadOnly={disabled}
                placeholder={ui('Charlotte’s Web — the first words in the web')}
                controlClassName="agora-planning-input"/>
            <Button type="submit" label={ui('Open the plan')} isDisabled={disabled || !line.trim()}/>
        </form>}
    </Stack>;
}

function SessionLibrary({sections, catalog = [], external = [], disabled, onChoose}) {
    const [axis, setAxis] = useState('genre');
    const [selection, setSelection] = useState({});
    const groupsByAxis = React.useMemo(() => {
        if (axis === 'genre') return sections;
        const all = new Map();
        for (const work of catalog) {
            const tags = work[axis + '_tags'] || [];
            tags.forEach((id,index) => {
                if (!all.has(id)) all.set(id, {genre:id, title:work[axis + '_labels']?.[index] || id, items:[]});
                all.get(id).items.push(work);
            });
        }
        return [...all.values()].sort((a,b) => a.title.localeCompare(b.title, isKorean() ? 'ko' : 'en'));
    }, [axis, sections, catalog]);
    const selected = groupsByAxis.find(section => section.genre === selection[axis]) || groupsByAxis[0];
    if (!selected) return null;
    const groups = axis === 'genre' && selected.genre === 'news' ? [
        [isKorean() ? '최근 일주일' : 'From the past week', selected.items.filter(item => item.recent)],
        [isKorean() ? '지난 이슈' : 'From the archive', selected.items.filter(item => !item.recent)],
    ] : [['', selected.items]];
    return <details className="agora-planning-settings agora-session-library">
        <summary>{isKorean() ? '전체 수업 둘러보기' : 'Browse all sessions'}</summary>
        <Stack gap={2}>
            {catalog.length > 0 && <Stack direction="horizontal" wrap="wrap" gap={2}>
                {[['genre','Genre','장르'],['topic','Topic','소재'],['activity','Activity','해보는 방식']].filter(([key]) =>
                    key === 'genre' || catalog.some(work => work[key + '_tags']?.length)).map(([key,en,ko]) =>
                    <Button key={key} size="sm" variant={axis === key ? 'secondary' : 'ghost'} data-axis={key}
                        aria-pressed={axis === key} label={isKorean() ? ko : en} isDisabled={disabled} onClick={() => setAxis(key)}/>)}
            </Stack>}
            <label>{axis === 'genre' ? (isKorean() ? '장르' : 'Genre') : axis === 'topic' ? (isKorean() ? '소재 고르기' : 'Choose a topic') :
                (isKorean() ? '활동 고르기' : 'Choose an activity')}
                <select value={selected.genre} onChange={event => setSelection({...selection,[axis]:event.target.value})} disabled={disabled}>
                    {groupsByAxis.map(s => <option key={s.genre} value={s.genre}>{s.title}</option>)}
                </select>
            </label>
            {groups.filter(([,items]) => items.length).map(([label,items]) => <section key={label}>
                {label && <Heading level={3}>{label}</Heading>}
                <ul>{items.map(item => <li key={item.id}><button type="button" disabled={disabled}
                data-session-id={item.id} onClick={() => onChoose(item)}>{item.title}
                {item.book && <small> · {item.book}</small>}
                {item.date && <small> · {item.date}</small>}</button></li>)}</ul></section>)}
        </Stack>
        {external.some(item => sourceUrl(item.url)) && <details className="agora-external-reading">
            <summary>{isKorean() ? '영어 기사 원문 열기' : 'Read the original articles in English'}</summary>
            <ul>{external.filter(item => sourceUrl(item.url)).map(item => <li key={item.url}>
                <a href={sourceUrl(item.url)} target="_blank" rel="noopener noreferrer">
                    {item.title}{item.publisher && ' · ' + item.publisher}
                </a>
            </li>)}</ul>
        </details>}
    </details>;
}

export function createHomeComposer(host, topicHost, {onScratch, onPlan, onUseTopic, onSuggest, onEdit, onMaterials, onPhoto, onSettings, onAge, onBrowse, onBrowseAge, onMoon, onBook, onLibrary, onReview, onFilter, onMake, onFocusRestored, api}) {
    const root = createRoot(host);
    const input = React.createRef();
    const picker = React.createRef();
    const topicsHeading = React.createRef();
    return {
        render({child, childId, age, hasInbox, busy, generating, hasTopic, materials, photo, readingPhoto, fallback, settings,
                browsing, hasConundrums, browseAge, library, catalog, external, rows, today, restoreFocus}) {
            const disabled = busy || !hasTopic || !hasInbox;
            const waiting = busy || generating || readingPhoto;
            const invalidTime = (settings.minutes && !numberSetting(settings.minutes, 1, 120)) || !validFocus(settings.coaching_weights);
            const buildDisabled = waiting || (!hasTopic && !photo) || !!invalidTime;
            const ageLabel = age != null ? (isKorean() ? age + '세' : 'Age ' + age) : '';
            const nameLabel = child && !['Child', '아이'].includes(child)
                ? (isKorean() ? child : 'For ' + child) : '';
            root.render(<Theme>
                <header className="agora-recommendation-head">
                    <div className="agora-hero-title">
                        {(nameLabel || ageLabel) && <Text className="agora-child" type="label">
                            {[nameLabel, ageLabel].filter(Boolean).join(' · ')}
                        </Text>}
                        <Heading level={1} id="agora-recommendations" ref={allowReturnFocus} weight="medium">{ui(browsing ? 'Conundrums' : 'Ready to explore')}</Heading>
                    </div>
                    <div className="agora-hero-actions">
                    {hasInbox && !browsing && <Button data-action="start-scratch" size="md" variant="primary"
                        label={isKorean() ? '처음부터 만들기' : 'Start from scratch'} isDisabled={waiting} onClick={onScratch}/>}
                    {hasConundrums && <Button label={ui(browsing ? 'Back to recommendations' : 'Browse conundrums')}
                        variant="ghost" size="sm" isDisabled={waiting} onClick={onBrowse}/>}
                    {Array.isArray(rows) && catalog?.length > 0 && <Button
                        label={isKorean() ? '주제별 수업' : 'Browse by topic'}
                        variant="ghost" size="sm" aria-controls="agora-topic-shelves" onClick={() => {
                            topicsHeading.current?.focus({preventScroll:true});
                            topicsHeading.current?.scrollIntoView({block:'start'});
                        }}/>}
                    </div>
                </header>
                {Array.isArray(rows) && <FeedShelves key={childId} rows={rows} today={today} disabled={waiting}
                    api={api} onChoose={onLibrary} onReview={onReview} onFilter={onFilter} onMake={onMake}
                    restoreFocus={restoreFocus} onFocusRestored={onFocusRestored}/>}
                {hasInbox && !browsing && <FeaturedSessions key={childId} disabled={waiting || !!invalidTime}
                    onMoon={onMoon} onBook={onBook}/>}
                {Array.isArray(rows) && catalog?.length > 0 && <TopicShelves key={childId} catalog={catalog}
                    sections={library || []} busy={waiting} onChoose={onLibrary} onReview={onReview}
                    restoreFocus={restoreFocus} onFocusRestored={onFocusRestored} headingRef={topicsHeading}/>}
                {hasInbox && !browsing && library?.length > 0 && <SessionLibrary key={childId} sections={library} catalog={catalog} external={external} disabled={waiting}
                    onChoose={onLibrary}/>}
                {browsing && <Selector label={ui('Conundrums by age')} value={browseAge} size="sm" isDisabled={waiting}
                    controlClassName="agora-planning-choice"
                    options={[
                        {value:'ALL', label:ui('All ages')},
                        {value:'4-5', label:ui('Ages 4–5')},
                        {value:'6-8', label:ui('Ages 6–8')},
                        {value:'9-11', label:ui('Ages 9–11')},
                    ]} onChange={onBrowseAge}/>}
                {hasInbox && createPortal(<Theme>
                <form className="agora-search-bar" aria-label={ui("Session ideas")}
                    onSubmit={event => {
                        event.preventDefault();
                        if (!buildDisabled) onPlan();
                    }}>
                    {photo && <img className="agora-material-preview" src={photo} alt={ui("Attached materials")} />}
                    <input ref={input} type="text" aria-label={ui("Your topic")} maxLength={160}
                        placeholder={photo ? ui('Add a note (optional)') : materials ? ui('What materials do you have?') : ui('Enter a topic or question')} autoComplete="off"
                        enterKeyHint="go" readOnly={busy} onInput={event => onEdit(event.currentTarget.value)} />
                    <input ref={picker} type="file" hidden aria-label={ui("Materials photo")}
                        accept="image/jpeg,image/png,image/webp" onChange={event => {
                            const file = event.currentTarget.files[0];
                            event.currentTarget.value = '';
                            if (file) onPhoto(file);
                        }} />
                    <Button label={photo ? ui('Remove photo') : ui('Add photo')} size="md" variant="ghost"
                        isDisabled={waiting} onClick={() => photo ? onPhoto(null) : picker.current.click()} />
                    <Button className="agora-update" type="submit" label={ui('Create a plan')}
                        size="md" variant="primary" isDisabled={buildDisabled}/>
                    {!materials && !photo && (fallback || generating) && <Button label={ui('Use my words as the plan')} variant="ghost"
                        isDisabled={disabled || !!invalidTime} onClick={onUseTopic}/>}
                    {materials && !photo && <Button label={ui('Back to topics')} size="sm" variant="ghost"
                        isDisabled={waiting} onClick={onMaterials}/>}
                </form>
                <details className="agora-planning-settings">
                    <summary>{ui('More planning options')}</summary>
                    <Stack direction="horizontal" wrap="wrap" gap={2}>
                        {!materials && !photo && <Button label={ui("Suggest openings")} size="sm" variant="ghost"
                            isDisabled={disabled || generating || !!invalidTime} onClick={onSuggest}/>}
                        {!materials && !photo && <Button label={ui('Use materials')} size="sm" variant="ghost"
                            isDisabled={waiting} onClick={() => { onMaterials(); input.current?.focus(); }}/>}
                    </Stack>
                    <PlanningOptions settings={settings} onChange={onSettings} disabled={waiting}/>
                    <ChildAge key={child} age={age} disabled={waiting} onSave={onAge}/>
                    <CoachingFocus value={settings.coaching_weights} disabled={waiting}
                        onChange={coaching_weights => onSettings({...settings, coaching_weights})}/>
                </details>
                </Theme>, topicHost)}
            </Theme>);
        },
        clear() { if (input.current) { input.current.value = ''; input.current.focus(); } },
        dispose() { root.unmount(); }
    };
}
