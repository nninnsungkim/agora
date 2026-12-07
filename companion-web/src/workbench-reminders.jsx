import React, {useEffect, useRef, useState} from 'react';
import {Button, HStack, Heading, Text, TextArea, TextInput, VStack} from './sds/primitives.jsx';
import {confirmedSchedule, quietNow, suggestedTime, timeFields} from './reminder-time.mjs';

export function reminderDraft(view, preview, text = '') {
    const versions = view.versions.filter(item => item.ready_at && !item.failed_at);
    return {id:crypto.randomUUID(), chatId:view.chat_id, text, versions,
        chosen:preview && versions.some(item => item.id === preview.id) ? [preview.id] : [],
        ...suggestedTime(text)};
}

function timestamp(item, language) {
    const original = new Date(item.local_time + 'Z');
    const originalLabel = new Intl.DateTimeFormat(language,{dateStyle:'medium', timeStyle:'short',timeZone:'UTC'}).format(original);
    const localZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (item.zone === localZone) return `${originalLabel} · ${item.zone}`;
    const local = new Intl.DateTimeFormat(language,{dateStyle:'medium',timeStyle:'short'}).format(new Date(item.due_at));
    return `${originalLabel} · ${item.zone} / ${local} · ${localZone}`;
}

function tomorrowFields() {
    const tomorrow = new Date();
    tomorrow.setDate(tomorrow.getDate()+1);
    if (quietNow(tomorrow)) tomorrow.setHours(16,0,0,0);
    return timeFields(tomorrow);
}

export function WorkbenchReminders({request, copy, language, view, checkIn, editor, setEditor, onOpen, onSaved}) {
    const [items,setItems] = useState([]);
    const [notice,setNotice] = useState(null);
    const [expanded,setExpanded] = useState(false);
    const [busy,setBusy] = useState(false);
    const [error,setError] = useState('');
    const [nextTime,setNextTime] = useState(null);
    const [savedTime,setSavedTime] = useState(null);
    const [handled,setHandled] = useState(new Set());
    const generation = useRef(0);
    const announcement = useRef(null);
    const actionBusy = useRef(false);
    const formHeading = useRef(null);
    const noticeHeading = useRef(null);
    const desktopAlert = useRef(null);
    const desktopAvailable = window.isSecureContext && 'Notification' in window;
    const storageKey = `agora.workbench.notices.${view.reminder_scope}`;
    const [desktopOptIn,setDesktopOptIn] = useState(() => localStorage.getItem(storageKey) === 'on');
    const desktopEnabled = desktopAvailable && desktopOptIn && Notification.permission === 'granted';
    const offer = !notice && !editor && checkIn && !handled.has(checkIn.project_id) ? checkIn : null;
    const twoVersions = offer?.preview_ids.length === 2;
    const offerTime = offer ? tomorrowFields() : null;
    const offerHour = offerTime && new Intl.DateTimeFormat(language,{timeStyle:'short'})
        .format(new Date(`${offerTime.day}T${offerTime.time}`));

    useEffect(() => {
        if (editor) formHeading.current?.focus();
    }, [editor?.id,editor?.revision]);

    async function refresh(claim = false) {
        const ticket = ++generation.current;
        const result = await request('reminders/list',{claim,utc_offset_minutes:-new Date().getTimezoneOffset()});
        if (ticket !== generation.current) return;
        setItems(result.items);
        const id = result.announcement || announcement.current;
        const current = result.items.find(item => item.id === id?.id && item.revision === id.revision);
        announcement.current = current || null;
        setNotice(current || null);
        if (!current && desktopAlert.current) {
            desktopAlert.current.close();
            desktopAlert.current = null;
        }
        if (current && result.announcement && desktopEnabled && localStorage.getItem(storageKey) === 'on'
                && (document.hidden || !document.hasFocus())) {
            try {
                const alert = new Notification('Agora', {
                    body:copy('Ready to pick up where you left off?','하던 작품을 다시 열어볼 시간이야.'),
                    tag:`agora-reminder-${current.id}-${current.revision}`,
                });
                desktopAlert.current = alert;
                alert.onclick = () => { window.focus(); noticeHeading.current?.focus(); alert.close(); };
            } catch { /* The workbench still has the invitation and saved reminder. */ }
        }
    }

    useEffect(() => {
        let checking = false;
        async function tick() {
            const foreground = !document.hidden && document.hasFocus();
            const desktop = desktopEnabled && localStorage.getItem(storageKey) === 'on' && Notification.permission === 'granted';
            if (checking || actionBusy.current || (!foreground && !desktop)) return;
            checking = true;
            try { await refresh(!announcement.current && !quietNow(new Date())); }
            catch (failure) {
                if (['WORKBENCH_ACCESS_REQUIRED','CONTEXT_CONSENT_REQUIRED'].includes(failure.message)) {
                    desktopAlert.current?.close();
                    announcement.current = null;
                    setNotice(null);
                    setItems([]);
                }
            }
            finally { checking = false; }
        }
        void tick();
        const timer = setInterval(tick,4000);
        document.addEventListener('visibilitychange', tick);
        window.addEventListener('focus', tick);
        return () => {
            ++generation.current;
            clearInterval(timer);
            document.removeEventListener('visibilitychange', tick);
            window.removeEventListener('focus', tick);
        };
    }, [request,desktopEnabled,language]);

    useEffect(() => {
        function syncOptIn(event) {
            if (event.key !== storageKey) return;
            setDesktopOptIn(event.newValue === 'on');
            if (event.newValue !== 'on') desktopAlert.current?.close();
        }
        window.addEventListener('storage',syncOptIn);
        return () => window.removeEventListener('storage',syncOptIn);
    }, [storageKey]);

    useEffect(() => () => desktopAlert.current?.close(), []);

    async function toggleDesktop() {
        setError('');
        if (desktopOptIn) {
            localStorage.removeItem(storageKey);
            setDesktopOptIn(false);
            desktopAlert.current?.close();
            return;
        }
        try {
            if (await Notification.requestPermission() === 'granted') {
                localStorage.setItem(storageKey,'on');
                setDesktopOptIn(true);
                return;
            }
        } catch { /* Keep the in-app reminders usable. */ }
        setError(copy('Windows alerts are blocked. Your reminders will still be here.',
            'Windows 알림이 차단돼 있어요. 예약한 알림은 여기서 볼 수 있어요.'));
    }

    function edit(changes) {
        setNextTime(null);
        setError('');
        setEditor(current => current && {...current,...changes});
    }

    async function act(task) {
        if (actionBusy.current) return;
        actionBusy.current = true;
        ++generation.current;
        setBusy(true);
        setError('');
        setSavedTime(null);
        try { await task(); await refresh(); }
        catch (failure) {
            setError(failure.message === 'REMINDER_CHANGED' ? copy('This reminder has already changed.', '이 알림은 이미 바뀌었어요.')
                : failure.message === 'REMINDER_TIME_PASSED' ? copy('Choose a time that hasn’t passed.', '아직 지나지 않은 시간을 골라요.')
                : copy('Couldn’t update the reminder. Try again.', '알림을 바꾸지 못했어요. 다시 해 봐요.'));
            if (failure.message === 'REMINDER_CHANGED') await refresh().catch(() => {});
        } finally { actionBusy.current = false; setBusy(false); }
    }

    function save(event) {
        event.preventDefault();
        if (busy) return;
        const time = confirmedSchedule(editor.day,editor.time);
        if (time.error) {
            setNextTime(time.next || null);
            setError({
                missing:copy('Pick a day and time.', '날짜와 시간을 골라요.'),
                invalid:copy('That time doesn’t occur. Choose another.', '그날은 그 시각이 없어요. 다른 시간을 골라요.'),
                ambiguous:copy('That time occurs twice. Choose another.', '그날은 같은 시각이 두 번 와요. 다른 시간을 골라요.'),
                past:copy('Choose a time that hasn’t passed.', '아직 지나지 않은 시간을 골라요.'),
                quiet:copy('Reminders pause from 9 pm to 8 am.', '밤 9시부터 아침 8시까지는 알림을 쉬어요.'),
            }[time.error]);
            return;
        }
        const fields = {id:editor.id,...time};
        if (!editor.revision) {
            if (!editor.text.trim() || editor.text.length > 1000) {
                setError(copy('Write what you want to come back to.', '다시 해 보고 싶은 걸 적어요.'));
                return;
            }
            Object.assign(fields,{chat_id:editor.chatId,text:editor.text,preview_ids:editor.chosen});
        } else fields.revision = editor.revision;
        void act(() => saveFields(fields, editor));
    }

    async function saveFields(fields, draft) {
        await request(draft.revision ? 'reminders/snooze' : 'reminders/save',fields);
        onSaved(draft);
        setEditor(null);
        if (draft.projectId) {
            setHandled(previous => new Set(previous).add(draft.projectId));
            setSavedTime(fields);
        }
        else setExpanded(true);
    }

    function followUp() {
        const draft = reminderDraft(view, null, twoVersions ? copy('Try both versions. Which one would you keep?',
            '두 판을 써 보고 어느 쪽을 남길지 골라보기') : copy('Try your project once more.', '만든 작품을 한 번 더 써 보기'));
        return {...draft, ...offerTime, chosen:offer.preview_ids, projectId:offer.project_id};
    }

    function scheduleTomorrow() {
        const draft = followUp();
        const time = confirmedSchedule(draft.day,draft.time);
        if (time.error) { setEditor(draft); return; }
        return act(() => saveFields({id:draft.id,chat_id:draft.chatId,text:draft.text,preview_ids:draft.chosen,...time},draft));
    }

    function itemActions(item) {
        return <HStack gap={2} wrap="wrap">
            <Button size="sm" label={item.preview_ids.length === 2 ? copy('Open both versions','두 판 열기')
                : item.preview_ids.length ? copy('Open that version','그 판 열기') : copy('Open conversation','대화 열기')}
                isDisabled={busy} clickAction={() => act(() => onOpen(item))}/>
            <Button size="sm" variant="ghost" label={copy('Remind me later','나중에 알려줘')} isDisabled={busy}
                onClick={() => { setError(''); setNextTime(null); setEditor({id:item.id,revision:item.revision,day:'',time:''}); }}/>
            <Button size="sm" variant="ghost" label={copy('Skip this one','이번엔 넘기기')} isDisabled={busy}
                clickAction={() => act(() => request('reminders/dismiss',{id:item.id,revision:item.revision}))}/>
            <Button size="sm" variant="ghost" label={copy('Turn off for this project','이 작품 알림 끄기')} isDisabled={busy}
                clickAction={() => act(() => request('reminders/off',{project_id:item.project_id}))}/>
        </HStack>;
    }

    return <VStack as="section" gap={3} aria-label={copy('Project reminders','프로젝트 알림')}>
        {notice && <VStack className="gallery-edition" gap={2} data-reminder-notice={notice.id}>
            <Heading level={2} ref={noticeHeading} tabIndex={-1}>{notice.preview_ids.length === 2
                ? copy('Want to try both versions now?','지금 두 판을 열어볼래?')
                : copy('Want to pick up where you left off?','이어서 해볼래?')}</Heading>
            <Text as="p" className="workbench-message" role="status">{notice.text}</Text>
            <Text>{notice.project_title}</Text>
            {itemActions(notice)}
        </VStack>}
        {offer && <VStack className="gallery-edition" gap={2} data-project-check-in>
            <Heading level={2}>{twoVersions ? copy('Want to try the two versions side by side?','두 판을 번갈아 써볼래?')
                : copy('Want to give it another try tomorrow?','내일 이 작품을 한 번 더 열어볼래?')}</Heading>
            <HStack gap={2} wrap="wrap">
                <Button size="sm" label={copy(`Remind me tomorrow at ${offerHour}`,`내일 ${offerHour}에 알려줘`)}
                    isDisabled={busy} clickAction={scheduleTomorrow}/>
                <Button size="sm" variant="ghost" label={copy('Pick a time','시간 고르기')} isDisabled={busy}
                    onClick={() => setEditor(followUp())}/>
                <Button size="sm" variant="ghost" label={copy('No thanks','괜찮아')} isDisabled={busy}
                    clickAction={() => act(async () => {
                        await request('reminders/decline-check-in',{project_id:offer.project_id});
                        setHandled(previous => new Set(previous).add(offer.project_id));
                    })}/>
            </HStack>
        </VStack>}
        {savedTime && !notice && <Text role="status" className="workbench-message">{copy(
            `I’ll remind you then. ${timestamp(savedTime,language)}`,`${timestamp(savedTime,language)}에 다시 알려줄게.`)}</Text>}
        {items.length > 0 && <HStack gap={2} wrap="wrap">
            <Button size="sm" variant="ghost" label={copy('My reminders','부탁해 둔 일')}
                onClick={() => setExpanded(value => !value)} aria-expanded={expanded}/>
            {desktopAvailable && <Button size="sm" variant="ghost" label={desktopOptIn
                ? copy('Turn off Windows alerts','Windows 알림 끄기') : copy('Turn on Windows alerts','Windows 알림 켜기')}
                clickAction={toggleDesktop}/>}
        </HStack>}
        {expanded && items.filter(item => item.id !== notice?.id).map(item =>
            <VStack as="article" className="gallery-edition" gap={2} key={item.id}>
                <Text className="workbench-message">{item.text}</Text>
                <Text className="workbench-message">{item.project_title} · {timestamp(item,language)}</Text>
                {itemActions(item)}
            </VStack>)}
        {editor && <VStack as="form" className="gallery-edition" gap={3} onSubmit={save} data-reminder-editor>
            <Heading level={2} ref={formHeading} tabIndex={-1}>{editor.revision ? copy('Pick a new time','다시 알려 줄 시간') : copy('Set a reminder','알림 예약')}</Heading>
            {!editor.revision && <>
                <TextArea label={copy('What do you want to come back to?','다시 해 보고 싶은 일')}
                    rows={3} value={editor.text} onChange={text => edit({text})}/>
                {!!editor.versions.length && <VStack gap={1}>
                    <Text>{copy('Versions to open','함께 열어 볼 판')}</Text>
                    {editor.versions.map((version,index) => {
                        const checked=editor.chosen.includes(version.id);
                        return <Button key={version.id} variant={checked ? 'secondary' : 'ghost'} size="sm"
                            label={copy(`Version ${index+1}`, `${index+1}판`) + ' · ' + version.title} aria-pressed={checked}
                            isDisabled={!checked && editor.chosen.length >= 2}
                            onClick={() => edit({chosen:checked ? editor.chosen.filter(id => id !== version.id) : [...editor.chosen,version.id]})}/>;
                    })}
                </VStack>}
            </>}
            <HStack gap={2} wrap="wrap">
                <TextInput type="date" label={copy('Day','날짜')} value={editor.day} onChange={day => edit({day})}/>
                <TextInput type="time" label={copy('Time','시각')} value={editor.time} onChange={time => edit({time})}/>
            </HStack>
            <Text>{Intl.DateTimeFormat().resolvedOptions().timeZone} · {copy('Shown in this workbench','이 작업실에서 알려줘요')}</Text>
            {nextTime && <Button size="sm" label={copy('Use 8 am instead','아침 8시로 바꾸기')} onClick={() => edit(nextTime)}/>}
            <HStack gap={2} wrap="wrap">
                <Button type="submit" label={copy('Save reminder','이때 알려줘')} variant="primary" isDisabled={busy}/>
                <Button label={copy('Cancel','취소')} variant="ghost" isDisabled={busy}
                    onClick={() => { setEditor(null); setError(''); setNextTime(null); }}/>
            </HStack>
        </VStack>}
        {error && <Text role="status">{error}</Text>}
    </VStack>;
}
