import React, {useEffect, useRef, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {Button, CheckboxInput, Heading, Stack, Text, TextArea, TextInput, Theme} from './sds/primitives.jsx';

export function WorkbenchSetup({language, recordingOptions, complete, account = false}) {
    const t = (en, ko) => language === 'ko' ? ko : en;
    const [name, setName] = useState('');
    const [agreed, setAgreed] = useState(false);
    const [coaching, setCoaching] = useState(true);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState(false);
    const submitting = useRef(false);
    async function submit(event) {
        event.preventDefault();
        if (!agreed || submitting.current) return;
        submitting.current = true;
        setBusy(true);
        setError(false);
        try {
            await complete({context_consent_active:true, child_name:name.trim(), first_session:{age:null, interest:''},
                ...(recordingOptions && {recording_preferences:{coaching, review:coaching}})});
        } catch {
            submitting.current = false;
            setBusy(false);
            setError(true);
        }
    }
    return <Theme><Stack className="agora-onboarding" gap={4}>
        <Heading level={1} size="lg">{account ? t('Set up your family space', '우리 가족 공간 만들기') : t('Set up a workbench', '아이의 작업실 열기')}</Heading>
        <Text>{account ? t('Plan a conversation together or open a workbench for your child. Sign in here again to pick up where you left off.',
            '가족 대화를 준비하거나 아이의 작업실을 열 수 있어요. 다음에 로그인하면 저장한 계획과 작품을 이어갈 수 있어요.')
            : t('Your child can make something here and pick it up tomorrow on this computer.',
                '아이가 직접 만들고, 내일 이 컴퓨터에서 하던 작품을 이어갈 수 있어요.')}</Text>
        <form onSubmit={submit}>
            <TextInput htmlName="onboarding-child" label={t('Child’s nickname (optional)', '아이 별명 (선택)')}
                value={name} onChange={setName} maxLength={100} isDisabled={busy}/>
            <Text color="secondary">{t('Project chats and saved versions stay in your family space. Codex receives the project request when your child sends it.',
                '작품을 만들며 나눈 대화와 저장한 버전은 가족 공간에 남아요. 아이가 보낸 제작 요청은 Codex가 받아요.')}</Text>
            <details><summary>{t('Family conversations and recordings', '가족 대화와 녹음')}</summary>
                <Stack gap={2}><Text>{t('Recording asks for everyone’s permission. Soniox transcribes speech and Agora discards the audio. You can manage your records and withdraw permission in Family history.',
                    '녹음을 시작할 때는 참여자에게 따로 동의를 받아요. Soniox가 말을 글로 옮긴 뒤 Agora는 음성을 버려요. 가족 기록에서 저장 내용을 관리하거나 동의를 철회할 수 있어요.')}</Text>
                    {recordingOptions && <CheckboxInput label={t('Use OpenAI for live coaching and reviews of recorded conversations',
                        '녹음한 대화의 라이브 코칭과 회고에 OpenAI 사용')} value={coaching}
                        onChange={value => {setCoaching(value); setAgreed(false);}} isDisabled={busy}/>}
                </Stack>
            </details>
            <CheckboxInput label={recordingOptions && coaching
                ? t('Allow saved family records, live coaching and reviews', '가족 기록 저장과 대화 코칭·회고에 동의해요')
                : t('Allow Agora to save family records', '가족 기록 저장에 동의해요')}
                value={agreed} onChange={setAgreed} isDisabled={busy}/>
            <Button type="submit" label={account ? t('Open family space','가족 공간 열기') : t('Set up workbench','작업실 만들기')} variant="primary"
                isDisabled={!agreed || busy} isLoading={busy}/>
            {error && <Text role="alert">{t('Couldn’t finish setup. Try again.', '작업실을 열지 못했어요. 다시 시도해 주세요.')}</Text>}
        </form>
    </Stack></Theme>;
}

function ParentNotes({language, childName, initial, save, close, handoff, plan, reload}) {
    const t = (en, ko) => language === 'ko' ? ko : en;
    const [notes, setNotes] = useState(initial);
    const [step, setStep] = useState('moment');
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState('');
    const [conflict, setConflict] = useState(false);
    const pending = useRef(false);
    const heading = useRef(null);
    const edit = (field, value) => setNotes(current => ({...current, [field]:value}));
    const changeObservation = value => setNotes(current => ({...current, observation:value,
        ...(value === current.observation ? {} : {shared_idea:''}), remember:!!value.trim() && current.remember}));
    useEffect(() => { heading.current?.focus(); }, [step]);
    async function finish(destination) {
        if (pending.current) return;
        pending.current = true;
        setBusy(true);
        setError('');
        try {
            const saved = await save(notes);
            setNotes(saved);
            if (destination === 'child') await handoff();
            else if (destination === 'plan') await plan(saved);
            else close();
        } catch (failure) {
            if (/VERSION|CONFLICT/.test(failure.message)) {
                setConflict(true);
                setError(t('These notes changed. Open the latest copy before saving.', '메모가 바뀌었어요. 최근 저장본을 열어 확인해 주세요.'));
            } else setError(t('Couldn’t finish. Your edits are still here. Try again.', '마치지 못했어요. 입력한 내용은 그대로 있어요. 다시 시도해 주세요.'));
        } finally { pending.current = false; setBusy(false); }
    }
    const field = (key, label, placeholder) => <TextArea htmlName={'onboarding-'+({parent_wish:'wish',shared_idea:'shared'}[key] || key)}
        label={label} value={notes[key]} onChange={key === 'observation' ? changeObservation : value => edit(key,value)}
        placeholder={placeholder} maxLength={500} rows={2} isDisabled={busy}/>;
    return <Theme><Stack className="agora-onboarding" gap={4}>
        <Text color="secondary">{childName}</Text>
        <Heading level={1} size="lg" id="workbench-notes-heading" ref={heading} tabIndex={-1}>
            {step === 'moment' ? t('What caught their eye lately?', '아이가 요즘 뭘 재미있어했나요?')
                : notes.can_offer ? t('What would you like to pass along?', '아이에게 어떤 말을 건넬까요?')
                    : t('Pick up the project', '하던 작품 이어가기')}</Heading>
        {step === 'moment' ? <>
            {field('observation',t('Something you noticed (optional)', '부모가 본 장면 (선택)'),
                t('Yesterday my kid made a paper train ticket for our cat.', '어제 고양이한테 종이 승차권을 만들어 줬어요.'))}
            {notes.observation.trim() && <>
                <Text color="secondary">{t('This stays in your parent notes, even after your child starts.',
                    '아이가 작업을 시작한 뒤에도 부모 메모에 남아요.')}</Text>
                <CheckboxInput label={t('Also use this for future suggestions',
                    '다음 추천에도 활용하기')} value={notes.remember} onChange={value=>edit('remember',value)}/>
            </>}
            <details open={notes.parent_wish ? true : undefined}><summary>{t('A note for yourself', '부모에게만 보이는 메모')}</summary>
                {field('parent_wish',t('Something you want to try as a parent', '내가 해보고 싶은 일'),
                    t('Let them try it before I suggest a fix.', '고칠 방법을 말하기 전에 아이가 먼저 해보게 기다리기.'))}</details>
            <Stack direction="horizontal" wrap="wrap" gap={2}>
                <Button label={t('Next','다음')} variant="primary" onClick={()=>setStep('offer')} isDisabled={busy || conflict}/>
                <Button label={t('Save for later','나중에 열기')} variant="ghost" onClick={()=>finish('later')} isDisabled={busy || conflict}/>
            </Stack>
        </> : <>
            {notes.can_offer ? <><Text>{t('Your child sees only the line below. They can change it or start with an idea of their own.',
                '아이는 아래에 적은 한 줄만 봐요. 마음대로 고치거나 다른 걸 시작할 수 있어요.')}</Text>
            {field('shared_idea',t('Show this line to my child (optional)','아이에게 보여줄 한 줄 (선택)'),
                t('Leave blank to start fresh.', '아이가 자유롭게 시작하려면 비워 두세요.'))}
            {notes.observation.trim() && !notes.shared_idea && <Button label={t('Use my words, then edit', '내가 쓴 장면에서 고쳐 쓰기')}
                variant="ghost" onClick={()=>edit('shared_idea',notes.observation.trim())} isDisabled={busy}/>}
            </> : <Text>{t('Their project chat stays where they left it. Your notes stay in the parent space.',
                '아이는 지난 작품 대화에서 이어갈 수 있어요. 부모 메모는 여기 남아요.')}</Text>}
            <Stack direction="horizontal" wrap="wrap" gap={2}>
                <Button label={t('Hand over the keyboard','아이에게 키보드 건네기')} variant="primary" onClick={()=>finish('child')} isDisabled={busy||conflict}/>
                <Button label={t('Save for later','나중에 열기')} onClick={()=>finish('later')} isDisabled={busy||conflict}/>
                {plan && <Button label={t('Plan a family conversation','함께할 대화 준비')} onClick={()=>finish('plan')} isDisabled={busy||conflict}/>}
                <Button label={t('Back','뒤로')} variant="ghost" onClick={()=>setStep('moment')} isDisabled={busy}/>
            </Stack>
        </>}
        {error && <Text role="alert">{error}</Text>}
        {conflict && <Button label={t('Open latest copy','최근 저장본 열기')} onClick={reload}/>}
    </Stack></Theme>;
}

export function mountWorkbenchNotes(host, props) {
    const root = createRoot(host);
    root.render(<ParentNotes {...props}/>);
    return {dispose(){root.unmount();}};
}
