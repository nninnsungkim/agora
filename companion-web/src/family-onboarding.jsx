import React, {useEffect, useRef, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {Button, CheckboxInput, Heading, ProgressBar, Stack, Text, TextInput, Theme} from './sds/primitives.jsx';
import {ui} from '../../web/pilot-text.mjs';
import {WorkbenchSetup} from './workbench-onboarding.jsx';

const ages = [4, 5, 6, 7, 8, 9, 10, 11];
const topics = [
    ['space', 'Space'],
    ['animals', 'Animals and dinosaurs'],
    ['games', 'Games'],
    ['stories', 'Books and stories'],
    ['inventions', 'Things to invent'],
    ['community', 'Life at school'],
];
const youngTopics = [['stories', 'Animal stories'], ['everyday', 'Taking turns and sharing']];
const titles = ['How old is your child?', 'What sounds fun to talk about?', 'Keep a record of your conversations'];
const focusable = node => { if (node) node.tabIndex = -1; };

function Onboarding({language, remote, recordingOptions, complete}) {
    const t = text => ui(text, language);
    const [step, setStep] = useState(0);
    const [age, setAge] = useState(null);
    const [interest, setInterest] = useState('');
    const [parentName, setParentName] = useState('');
    const [childName, setChildName] = useState('');
    const [agreed, setAgreed] = useState(false);
    const [coaching, setCoaching] = useState(true);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState('');
    const submitted = useRef(false);
    const choices = age !== null && age <= 5 ? youngTopics : topics;

    useEffect(() => {
        document.getElementById('onboarding-step-title')?.focus();
    }, [step]);

    function chooseAge(value) {
        setAge(value);
        setStep(1);
    }

    function chooseTopic(value) {
        setInterest(value);
        setStep(2);
    }

    async function submit(event) {
        event.preventDefault();
        if (!agreed || submitted.current) return;
        submitted.current = true;
        setBusy(true);
        setError('');
        try {
            await complete({
                context_consent_active:true, first_session:{age, interest},
                parent_name:parentName.trim(), child_name:childName.trim(),
                ...(recordingOptions ? {recording_preferences:{coaching, review:coaching}} : {}),
            });
        } catch (failure) {
            setError(failure.status >= 400 && failure.status < 500 ? failure.message : 'setup-retry');
            setBusy(false);
            submitted.current = false;
        }
    }

    return <Theme>
        <Stack as="section" gap={4} className="agora-onboarding" aria-labelledby="onboarding-step-title">
            <Stack gap={2}>
                <ProgressBar label={t('Setup progress')} value={step + 1} max={3} isLabelHidden hasValueLabel
                    formatValueLabel={(value, max) => value + ' / ' + max}/>
                {step > 0 && <Button label={t('Previous step')} variant="ghost" size="sm" isDisabled={busy}
                    onClick={() => setStep(step - 1)}/>}
                <Heading level={1} size="lg" id="onboarding-step-title" ref={focusable}>{t(titles[step])}</Heading>
                {step === 0 && <Text color="secondary">{t('We’ll find a question you can explore together at their level.')}</Text>}
                {step === 1 && <Text color="secondary">{t('This helps us pick your first few ideas. You can choose something else later.')}</Text>}
                {step === 2 && <Text color="secondary">{t('Save the words from your sessions to find them later and get better suggestions.')}</Text>}
            </Stack>
            {step === 0 && <>
                <Stack as="section" direction="horizontal" wrap="wrap" gap={2} aria-label={t('Child’s age')}>
                    {ages.map(value => <Button key={value} name="onboarding-age" value={value}
                        label={language === 'ko' ? value + '세' : String(value)} width="4.25rem" size="lg"
                        variant={age === value ? 'primary' : 'secondary'} onClick={() => chooseAge(value)}/>)}
                </Stack>
                <Button name="onboarding-age" value="skip" label={t('Skip for now')} variant="ghost"
                    onClick={() => chooseAge(null)}/>
            </>}
            {step === 1 && <>
                <Stack as="section" direction="horizontal" wrap="wrap" gap={2} aria-label={t('First topic')}>
                    {choices.map(([value, label]) => <Button key={value} name="onboarding-interest" value={value}
                        label={t(label)} size="lg" variant={interest === value ? 'primary' : 'secondary'}
                        onClick={() => chooseTopic(value)}/>)}
                </Stack>
                <Button name="onboarding-interest" value="skip" label={t('Show me a mix')} variant="ghost"
                    onClick={() => chooseTopic('')}/>
            </>}
            {step === 2 && <form onSubmit={submit}>
                <Stack gap={3}>
                <Stack as="section" gap={1.5} className="agora-onboarding-data" aria-label={t('What gets saved')}>
                    <Text weight="medium">{t(remote ? 'The pilot host keeps the written record' : 'The written record stays in your family space')}</Text>
                    <Text color="secondary">{t('You can read, correct, or delete it and withdraw permission in Family history.')}</Text>
                    <details>
                        <summary>{t('How your data is handled')}</summary>
                        <Stack gap={1}>
                            <Text>{t(remote ? 'Audio passes through Cloudflare to Soniox for transcription. Agora discards raw audio after processing.'
                                : 'Soniox turns speech into text. Agora discards raw audio after processing.')}</Text>
                            <Text>{t('OpenAI may process text for planning, coaching, and session review. Everyone is asked before recording starts.')}</Text>
                            <Text>{t('Your child’s age and any names you add are saved. The topic is only used to pick your first questions.')}</Text>
                        </Stack>
                    </details>
                </Stack>
                <details className="agora-onboarding-names">
                    <summary>{t('Add names or nicknames (optional)')}</summary>
                    <Stack gap={2}>
                        <TextInput label={t('Your name')} value={parentName} onChange={setParentName}
                            htmlName="onboarding-parent" maxLength={100} isDisabled={busy}/>
                        <TextInput label={t("Child's name")} value={childName} onChange={setChildName}
                            htmlName="onboarding-child" maxLength={100} isDisabled={busy}/>
                    </Stack>
                </details>
                {recordingOptions && <Stack gap={1}>
                    <Text weight="medium">{t(coaching ? 'Live coaching and a review after each conversation' : 'Transcription only')}</Text>
                    <Text color="secondary">{t(coaching ? 'Soniox transcribes the audio. OpenAI processes the transcript to offer live ideas and write a review after you finish.' :
                        'Soniox still transcribes what you record. You can turn on coaching and review in Recording settings.')}</Text>
                    <Button label={t(coaching ? 'Set up with transcription only' : 'Turn on coaching and review')} type="button" variant="ghost" size="sm"
                        isDisabled={busy} onClick={() => {setCoaching(!coaching); setAgreed(false);}}/>
                </Stack>}
                <CheckboxInput label={t(recordingOptions && coaching ? 'I agree to save our records and use coaching and review' :
                    'I agree to save our family records')} value={agreed}
                    onChange={setAgreed} isDisabled={busy}/>
                <Button label={t('See first questions')} type="submit" variant="primary" size="lg" width="100%"
                    isDisabled={!agreed} isLoading={busy}/>
                {error && <Text as="p" role="alert" className="agora-error">{t(error === 'setup-retry'
                    ? 'Couldn’t finish setup. Try again.' : error)}</Text>}
                </Stack>
            </form>}
        </Stack>
    </Theme>;
}

export function mountFamilyOnboarding(host, complete) {
    const root = createRoot(host);
    return {
        render(language, remote, recordingOptions, workbench, account = false) {
            root.render(workbench || account
                ? <WorkbenchSetup language={language} recordingOptions={recordingOptions} complete={complete} account={account}/>
                : <Onboarding language={language} remote={remote} recordingOptions={recordingOptions} complete={complete}/>);
        },
        dispose() { root.unmount(); },
    };
}
