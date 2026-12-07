// Account form adapted from the Astryx login-card template.
// Copyright (c) Meta Platforms, Inc. and affiliates.
import React, {useEffect, useRef, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {Button, Card, Heading, Text, TextInput, Theme, VStack} from './sds/primitives.jsx';
import {DesktopSetup} from './desktop-setup.jsx';
import {notifyAccountChange, watchAccountChanges} from '../../web/account-device.mjs';
import './sds/sds.css';
import './account.css';

const home = '/library?companion=1&beta=1';
const desktop = location.pathname === '/desktop';
const headings = {
    login: ['Parent sign-in', '부모 로그인'],
    register: ['Create a parent account', '부모 계정 만들기'],
    recover: ['Reset your password', '비밀번호 재설정'],
    code: ['Save your recovery code', '복구 코드 보관하기'],
    manage: ['Parent account', '부모 계정'],
};
const failures = {
    ACCOUNT_CREDENTIALS: ['Check your email and password.', '이메일과 비밀번호를 확인해 주세요.'],
    ACCOUNT_EXISTS: ['You already have an account with this email. Please sign in.', '이메일에 연결된 계정이 있어요. 로그인해 주세요.'],
    ACCOUNT_INPUT: ['Enter an email address and a password of 12–128 characters.', '이메일을 입력하고 비밀번호는 12~128자로 정해 주세요.'],
    ACCOUNT_RATE_LIMIT: ['Too many attempts. Try again in a minute.', '여러 번 시도했어요. 잠시 뒤 다시 시도해 주세요.'],
    ACCOUNT_INVITE_REQUIRED: ['Check the invitation code and the email it was sent to.', '초대 코드와 초대받은 이메일을 확인해 주세요.'],
    retry: ['Couldn’t reach Agora. Check your connection and try again.', 'Agora에 연결하지 못했어요. 인터넷 연결을 확인하고 다시 시도해 주세요.'],
    invalidRecovery: ['Check your email and recovery code.', '이메일과 복구 코드를 확인해 주세요.'],
};

async function account(action, payload = {}) {
    const reply = await fetch('/account/' + action, {
        method:'POST', credentials:'same-origin', cache:'no-store',
        headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload),
    });
    const result = await reply.json();
    if (!reply.ok || result.accepted === false) throw new Error(result.code || result.error || 'retry');
    return result;
}

function App() {
    const [lang, setLang] = useState(location.hash === '#ko' ? 'ko' : 'en');
    const t = (en, ko) => lang === 'ko' ? ko : en;
    const [page, setPage] = useState('loading');
    const [email, setEmail] = useState('');
    const [ready, setReady] = useState(true);
    const [invited, setInvited] = useState(false);
    const [invitation, setInvitation] = useState('');
    const [password, setPassword] = useState('');
    const [recovery, setRecovery] = useState('');
    const [issuedCode, setIssuedCode] = useState('');
    const newAccount = useRef(false);
    const [error, setError] = useState('');
    const [busy, setBusy] = useState(false);
    const ongoing = useRef(false);
    const heading = useRef(null);
    const [check, setCheck] = useState(0);
    useEffect(() => watchAccountChanges(), []);
    useEffect(() => {
        if (desktop) return;
        let active = true;
        account('status').then(status => {
            if (!active) return;
            setEmail(status.email || '');
            setReady(status.family_ready !== false);
            setInvited(status.invite_required === true);
            setPage(status.authenticated ? 'manage' : 'login');
        }).catch(() => { if (active) { setPage('unavailable'); setError('retry'); } });
        return () => { active = false; };
    }, [check]);
    useEffect(() => {
        document.documentElement.lang = lang;
        document.title = 'Agora · ' + (desktop ? t('Install and get help', '설치 및 도움말') : t('Parent account', '부모 계정'));
    }, [lang]);
    useEffect(() => { heading.current?.focus(); }, [page]);

    function changePage(next) {
        setPassword(''); setRecovery(''); setInvitation(''); setError(''); setPage(next);
    }
    async function perform(action, payload) {
        if (ongoing.current) return;
        ongoing.current = true;
        setBusy(true); setError('');
        try {
            const result = await account(action, payload);
            setPassword(''); setRecovery(''); setInvitation('');
            notifyAccountChange();
            if (action === 'login') { location.replace(home); return; }
            if (action === 'logout' || action === 'logout-all') {
                setEmail(''); setIssuedCode(''); setPage('login'); return;
            }
            newAccount.current = action === 'register';
            setIssuedCode(result.recovery_code); setPage('code');
        } catch (problem) {
            setError(action === 'recover' && problem.message === 'ACCOUNT_CREDENTIALS'
                ? 'invalidRecovery' : problem.message);
        } finally { ongoing.current = false; setBusy(false); }
    }
    function submit(event) {
        event.preventDefault();
        if (!password || (page !== 'login' && (password.length < 12 || password.length > 128))) {
            setError('ACCOUNT_INPUT'); return;
        }
        void perform(page, {email:email.trim(), password, ...(page === 'recover' && {recovery_code:recovery.trim()}),
            ...(page === 'register' && invited && {invite_code:invitation.trim()})});
    }
    const form = ['login','register','recover'].includes(page);
    return <Theme>
        <VStack className="account-column" gap={4} hAlign="stretch">
            <VStack as="header" gap={2} hAlign="center">
                <span className="account-brand"><img alt="" width="42" height="42" src="/agora-icon.svg"/>Agora</span>
                <Button size="sm" variant="ghost" label={t('한국어', 'English')} onClick={() => {
                    const next = lang === 'ko' ? 'en' : 'ko';
                    setLang(next); history.replaceState(null, '', location.pathname + (next === 'ko' ? '#ko' : ''));
                }}/>
            </VStack>
            <Card padding={6} width="100%">
                {desktop ? <DesktopSetup korean={lang === 'ko'}/> : <VStack gap={4} hAlign="stretch">
                    {headings[page] && <Heading level={1} size="lg" ref={heading} tabIndex={-1}>{t(...headings[page])}</Heading>}
                    {page === 'loading' && <Text role="status">{t('Opening Agora…', 'Agora를 여는 중이에요.')}</Text>}
                    {page === 'login' && <Text color="secondary">{t('Sign in to pick up a plan or a project.', '로그인하면 저장한 계획과 아이가 만들던 작품을 이어 볼 수 있어요.')}</Text>}
                    {page === 'recover' && <Text color="secondary">{t('Use the recovery code you saved when you set up your account.', '가입할 때 보관한 복구 코드를 입력하고 새 비밀번호를 정해 주세요.')}</Text>}
                    {form && <VStack key={page} as="form" onSubmit={submit} gap={4}>
                        <TextInput type="email" htmlName="email" label={t('Parent email', '부모 이메일')}
                            value={email} onChange={setEmail} required autoComplete="username" autoCapitalize="none" maxLength={254}/>
                        {page === 'recover' && <TextInput htmlName="recovery-code" type="password" label={t('Recovery code', '복구 코드')}
                            value={recovery} onChange={setRecovery} autoComplete="off" maxLength={128} required/>}
                        {page === 'register' && invited && <TextInput htmlName="invite-code" type="password" label={t('Invitation code', '초대 코드')}
                            value={invitation} onChange={setInvitation} autoComplete="off" maxLength={32} required/>}
                        <TextInput htmlName="password" label={page === 'recover' ? t('New password', '새 비밀번호') : t('Password', '비밀번호')}
                            type="password" autoComplete={page === 'login' ? 'current-password' : 'new-password'}
                            description={page === 'login' ? undefined : t('Use at least 12 characters.', '12자 이상 입력해 주세요.')}
                            value={password} onChange={setPassword} minLength={page === 'login' ? 1 : 12} maxLength={128} required/>
                        <Button type="submit" variant="primary" width="100%" isLoading={busy} isDisabled={busy}
                            label={page === 'login' ? t('Sign in', '로그인') : page === 'register'
                                ? t('Create account', '계정 만들기') : t('Set new password', '비밀번호 바꾸기')}/>
                    </VStack>}
                    {error && <Text role="alert">{t(...(failures[error] || failures.retry))}</Text>}
                    {page === 'login' && <VStack gap={1}>
                        <Button variant="secondary" label={t('Create a parent account', '부모 계정 만들기')} isDisabled={busy} onClick={() => changePage('register')}/>
                        <Button variant="ghost" label={t('Forgot password?', '비밀번호를 잊으셨나요?')} isDisabled={busy} onClick={() => changePage('recover')}/>
                    </VStack>}
                    {(page === 'register' || page === 'recover') && <Button variant="ghost" label={t('Back to sign-in', '로그인으로 돌아가기')}
                        isDisabled={busy} onClick={() => changePage('login')}/>}
                    {page === 'code' && <>
                        <Text>{t('Keep this code in your password manager or write it down. You’ll need it if you forget your password.', '비밀번호를 잊었을 때 쓸 코드예요. 비밀번호 관리자에 저장하거나 종이에 적어 두세요.')}</Text>
                        <Text as="code" className="account-code">{issuedCode}</Text>
                        <Button variant="primary" label={t('I saved the code. Open Agora', '코드를 보관했어요 · 가족 공간 열기')} isDisabled={busy}
                            onClick={async () => {
                                setBusy(true); setError('');
                                try {
                                    if (newAccount.current) {
                                        const saved = await fetch('/family/language', {method:'POST', headers:{'Content-Type':'application/json'},
                                            body:JSON.stringify({language:lang})});
                                        if (!saved.ok) throw new Error();
                                    }
                                    setIssuedCode(''); location.replace(home);
                                } catch { setError('retry'); setBusy(false); }
                            }}/>
                    </>}
                    {page === 'manage' && <>
                        {email && <Text>{email}</Text>}
                        {ready ? <Button variant="primary" label={t('Open family space', '가족 공간 열기')} onClick={() => location.replace(home)}/>
                            : <Text role="status">{t('We’ll open your family space once we’ve verified your consent. Use Help if you need a hand.',
                                '보호자 동의 확인이 끝나면 가족 공간을 열 수 있어요. 확인이 필요하면 도움말에서 문의해 주세요.')}</Text>}
                        <Button variant="secondary" label={t('Sign out of this device', '이 기기에서 로그아웃')} isDisabled={busy} onClick={() => perform('logout', {})}/>
                        <Button variant="ghost" label={t('Sign out of all devices', '모든 기기에서 로그아웃')} isDisabled={busy} onClick={() => {
                            if (window.confirm(t('Sign out of Agora on every device?', '모든 기기에서 로그아웃할까요?'))) void perform('logout-all', {});
                        }}/>
                    </>}
                    {page === 'unavailable' && <Button label={t('Try again','다시 시도')} onClick={() => { setPage('loading'); setError(''); setCheck(check + 1); }}/>}
                </VStack>}
            </Card>
            {!desktop && <Button variant="ghost" label={t('Install Agora or get help', 'Agora 설치 및 도움말')}
                onClick={() => location.assign(lang === 'ko' ? '/desktop#ko' : '/desktop')}/>}
        </VStack>
    </Theme>;
}
createRoot(document.getElementById('account')).render(<App/>);
