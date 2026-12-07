import React, {useEffect, useLayoutEffect, useMemo, useRef, useState} from 'react';
import {Button, Heading, Icon, IconButton, Stack, TextInput} from './sds/primitives.jsx';
import {isKorean, ui} from '../../web/pilot-text.mjs';
import {dictateFeedRequest, localFeedRecognizer} from './feed-dictation.js';

const label = (en, ko) => isKorean() ? ko : en;

const TOPIC_SHELVES = [
    {id:'everyday-science', title:['Science around us','우리 주변의 과학'], genre:'phenomena'},
    {id:'space', title:['Space exploration','우주 탐사'], topics:['space']},
    {id:'games', title:['Games and rules','게임과 규칙'], topics:['games']},
    {id:'inventions', title:['Inventions and technology','발명과 기술'], topics:['inventions','technology']},
    {id:'history', title:['Moments in history','역사의 갈림길'], genre:'history'},
    {id:'stories', title:['Books and stories','책과 이야기'], genre:'books', topics:['stories']},
];

function Reason({choice, api}) {
    const [quotes, setQuotes] = useState(null);
    const revision = useRef(0);
    useEffect(() => () => { revision.current++; }, []);
    if (!choice.reason && !choice.source_refs?.length) return null;
    async function fetchSources(event) {
        const ticket = ++revision.current;
        setQuotes(null);
        if (!event.currentTarget.open) return;
        try {
            const sources = await Promise.all(choice.source_refs.slice(0,3).map(ref =>
                api('/family/source', {record_id:ref.source_id, revision:ref.revision})));
            if (ticket === revision.current) setQuotes(sources.map(source => source.text));
        } catch {
            if (ticket === revision.current) setQuotes([]);
        }
    }
    return <details className="agora-feed-reason" data-action="reason">
        <summary>{label('Why this session?', '왜 이 수업인가요?')}</summary>
        {choice.reason && <p>{choice.reason}</p>}
        {choice.source_refs?.length > 0 && <details onToggle={fetchSources}>
            <summary>{ui('From your family history')}</summary>
            {quotes === null ? ui('Loading…') : quotes.length ? quotes.map((text, i) =>
                <blockquote key={i}>{text}</blockquote>) : ui('Couldn’t open the current source.')}
        </details>}
    </details>;
}

function FeedRow({row, api, busy, onChoose, onReview, restoreFocus, onFocusRestored, topic = false}) {
    const [expanded, setExpanded] = useState(false);
    const [edges, setEdges] = useState({previous:false, next:false});
    const track = useRef(null);
    const limit = topic ? 6 : 3;
    const canExpand = row.items.length > limit;
    const titleId = 'agora-feed-heading-' + row.id;
    const trackId = 'agora-feed-track-' + row.id;

    function measureTrack() {
        const list = track.current;
        if (!list) return;
        const previous = list.scrollLeft > 1;
        const next = list.scrollLeft + list.clientWidth < list.scrollWidth - 1;
        setEdges(edges => edges.previous === previous && edges.next === next ? edges : {previous, next});
    }

    useLayoutEffect(() => {
        if (!topic || expanded) return;
        const observer = new ResizeObserver(measureTrack);
        observer.observe(track.current);
        measureTrack();
        return () => observer.disconnect();
    }, [topic, expanded, row.items.length]);

    function moveTrack(direction) {
        const list = track.current;
        const [first, second] = list.children;
        if (!second) return;
        const stride = second.offsetLeft - first.offsetLeft;
        const steps = Math.max(1, Math.floor((list.clientWidth + 1) / stride));
        const behavior = matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth';
        list.scrollBy({left:direction * stride * steps, behavior});
    }

    useLayoutEffect(() => {
        if (!restoreFocus || restoreFocus.rowId !== row.id || busy) return;
        const index = row.items.findIndex(item => item.catalog_id === restoreFocus.workId);
        if (index < 0) return;
        if (index >= limit && !expanded) { setExpanded(true); return; }
        const card = track.current?.querySelector('[data-catalog-id="' + CSS.escape(restoreFocus.workId) + '"]');
        if (card) { card.focus(); onFocusRestored(); }
    }, [row, restoreFocus, busy, expanded, limit, onFocusRestored]);

    return <li><section className="agora-feed-row" aria-labelledby={titleId} data-row-id={row.id}>
        <Stack direction="horizontal" align="center" justify={topic ? 'between' : 'start'} gap={3} wrap="wrap">
            <Heading level={topic ? 3 : 2} id={titleId}>{row.title}</Heading>
            <Stack direction="horizontal" align="center" gap={1}>
                {canExpand && <Button size="sm" variant="ghost" aria-expanded={expanded} aria-controls={trackId}
                    label={expanded ? label('Show as a row','한 줄로 보기') : label('Show all','전체 보기')}
                    aria-label={topic ? (expanded ? label('Show as a row','한 줄로 보기') : label('Show all','전체 보기')) + ' · ' + row.title : undefined}
                    onClick={() => setExpanded(!expanded)}/>}
                {topic && !expanded && (edges.previous || edges.next) && <>
                    <IconButton label={label('Previous sessions','이전 수업') + ' · ' + row.title}
                        variant="secondary" size="sm" icon={<Icon icon="chevronLeft"/>}
                        aria-controls={trackId} aria-disabled={!edges.previous} isDisabled={busy}
                        onClick={() => { if (edges.previous) moveTrack(-1); }}/>
                    <IconButton label={label('Next sessions','다음 수업') + ' · ' + row.title}
                        variant="secondary" size="sm" icon={<Icon icon="chevronRight"/>}
                        aria-controls={trackId} aria-disabled={!edges.next} isDisabled={busy}
                        onClick={() => { if (edges.next) moveTrack(1); }}/>
                </>}
            </Stack>
        </Stack>
        <ul ref={track} id={trackId} className="agora-sessions agora-feed-track" data-expanded={expanded}
            aria-labelledby={titleId} onScroll={topic && !expanded ? measureTrack : undefined}>
            {(expanded ? row.items : row.items.slice(0,limit)).map(choice => <li key={choice.catalog_id || choice.id}
                data-lane={choice.feed_lane || row.id} data-cover={
                    ['phenomena','history'].includes(choice.genre) ? 'rings' :
                    ['books','concepts'].includes(choice.genre) ? 'pages' : 'orbit'}>
                <a className="agora-session" href="#agora-plan-review" data-action="choose-session"
                    data-session-id={choice.id} data-catalog-id={choice.catalog_id}
                    aria-disabled={busy} tabIndex={busy ? -1 : 0}
                    onClick={event => { event.preventDefault(); if (!busy) onChoose(choice); }}>
                    <span className="agora-card-surface" aria-hidden="true"/>
                    <span className="agora-session-copy">
                        {choice.session_type && <small className="agora-session-type">{choice.session_type}</small>}
                        <strong>{choice.title}</strong>
                        <span>{choice.activity_label || choice.opening}</span>
                    </span>
                    <span className="agora-chevron">{label('Choose session','수업 고르기')}</span>
                </a>
                <a className="agora-review-link agora-direct-plan" href="#agora-plan-review"
                    aria-label={ui('Review & save') + ' — ' + choice.title}
                    aria-disabled={busy} tabIndex={busy ? -1 : 0}
                    onClick={event => { event.preventDefault(); if (!busy) onReview(choice); }}>
                    {label('View original plan','원안 바로 보기')}
                </a>
                <Reason key={choice.id + JSON.stringify(choice.source_refs || [])} choice={choice} api={api}/>
            </li>)}
        </ul>
    </section></li>;
}

export function TopicShelves({catalog, sections, headingRef, ...props}) {
    const rows = useMemo(() => {
        const genreTitles = new Map(sections.map(genre => [genre.genre, genre.title]));
        return TOPIC_SHELVES.map(({id, title, genre, topics = []}) => ({
            id:'browse-' + id,
            title:label(...title),
            items:catalog.filter(work => work.genre === genre || work.topic_tags?.some(tag => topics.includes(tag)))
                .map(work => ({...work, session_type:genreTitles.get(work.genre)})),
        })).filter(row => row.items.length);
    }, [catalog, sections]);
    if (!rows.length) return null;
    return <section className="agora-topic-shelves" id="agora-topic-shelves" aria-labelledby="agora-topic-shelves-title">
        <Heading level={2} id="agora-topic-shelves-title" ref={headingRef} tabIndex={-1}>
            {label('Browse by topic','주제별 수업')}
        </Heading>
        <ul className="agora-topic-rows">{rows.map(row => <FeedRow key={row.id} row={row} topic {...props}/>)}</ul>
    </section>;
}

function Dictate({onText, disabled}) {
    const language = isKorean() ? 'ko-KR' : 'en-US';
    const [recognizer, setRecognizer] = useState(null);
    const [listening, setListening] = useState(false);
    const [failed, setFailed] = useState(false);
    const stop = useRef(null);
    useEffect(() => {
        let mounted = true;
        localFeedRecognizer(window.SpeechRecognition || window.webkitSpeechRecognition, language)
            .then(Type => { if (mounted) setRecognizer(() => Type); });
        const hide = () => { if (document.hidden) stop.current?.(); };
        document.addEventListener('visibilitychange', hide);
        return () => {
            mounted = false;
            stop.current?.();
            document.removeEventListener('visibilitychange', hide);
        };
    }, [language]);
    useEffect(() => { if (disabled) stop.current?.(); }, [disabled]);
    if (!recognizer) return null;
    function toggle() {
        if (stop.current) { stop.current(); return; }
        setFailed(false);
        try {
            const abort = dictateFeedRequest(recognizer, language, onText, error => {
                if (error) setFailed(true);
                stop.current?.();
            });
            const timer = setTimeout(() => stop.current?.(), 15000);
            stop.current = () => {
                stop.current = null;
                clearTimeout(timer);
                abort();
                setListening(false);
            };
            setListening(true);
        } catch { setFailed(true); }
    }
    return <><Button type="button" variant="ghost" size="sm" isDisabled={disabled} aria-pressed={listening}
        label={listening ? label('Stop dictating','받아쓰기 멈추기') : label('Dictate on this device','이 기기에서 받아쓰기')}
        onClick={toggle} onBlur={() => stop.current?.()}/>
        {failed && <small role="status">{label('Dictation is unavailable. You can type your request.','받아쓰기를 사용할 수 없어요. 원하는 내용을 적어 주세요.')}</small>}</>;
}

export function FeedShelves({rows, today, disabled, api, onChoose, onReview, onFilter, onMake, restoreFocus, onFocusRestored}) {
    const applied = today?.text || '';
    const [input, setInput] = useState(applied);
    const [editing, setEditing] = useState(false);
    useEffect(() => setInput(applied), [applied]);
    const text = input.trim();
    return <>
        <details className="agora-feed-filter" onToggle={event => setEditing(event.currentTarget.open)}>
            <summary>{label('Change today’s picks','오늘 추천 바꾸기')}{applied && ' · ' + applied}</summary>
            <Stack gap={2}>
                <Stack direction="horizontal" wrap="wrap" gap={2}>
                    {[['Compare','비교'],['Experiment','실험'],['Observe','관찰']].map(([en,ko]) =>
                        <Button key={en} size="sm" variant="secondary" label={label(en, ko)}
                            isDisabled={disabled} onClick={() => onFilter(label(en, ko))}/>)}
                </Stack>
                <form className="agora-plan-edit" onSubmit={event => {
                    event.preventDefault(); if (text && !disabled) onFilter(text);
                }}>
                    <TextInput id="agora-feed-request" value={input} onChange={setInput} maxLength={160}
                        label={label('What sounds good today?', '오늘은 뭘 해볼까요?')}
                        placeholder={label('Try something about games','게임 규칙을 비교해 보고 싶어요')}
                        isReadOnly={disabled} size="sm" controlClassName="agora-planning-input"/>
                    {editing && <Dictate onText={setInput} disabled={disabled}/>}
                    <Button type="submit" data-action="apply-feed" isDisabled={disabled || !text}
                        size="sm" label={label('Update picks','추천 바꾸기')}/>
                    {applied && <Button data-action="clear-feed" variant="ghost" size="sm"
                        isDisabled={disabled} label={label('Reset picks','원래 추천 보기')} onClick={() => onFilter('')}/>}
                </form>
            </Stack>
        </details>
        {rows.some(row => row.items.length)
            ? <ul className="agora-feed-rows" aria-labelledby="agora-recommendations">{rows.filter(row => row.items.length)
                .map(row => <FeedRow key={row.id} row={row} api={api} busy={disabled} onChoose={onChoose} onReview={onReview}
                    restoreFocus={restoreFocus} onFocusRestored={onFocusRestored}/>)}</ul>
            : <p role="status">{applied ? label('No sessions match this request yet.', '이 조건에 맞는 수업이 아직 없어요.')
                : label('No sessions are available yet.', '지금 고를 수 있는 수업이 없어요.')}</p>}
        {applied && <Button data-action="make-from-feed" size="sm" variant="secondary" isDisabled={disabled}
            label={label('Make a session from this idea','이걸로 수업 만들기')} onClick={() => onMake(applied)}/>}
    </>;
}
