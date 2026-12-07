import React, {useEffect, useRef, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {Button, Theme} from './sds/primitives.jsx';
import {isKorean, ui} from '../../web/pilot-text.mjs';
import {createPlanningVoice} from './planning-voice.js';
import {preparePhoto} from '../../web/material-photo.mjs';

const say = (en, ko) => isKorean() ? ko : en;
const voiceErrors = {
    permission: ['The microphone is off. You can keep going in writing.', '마이크 권한이 꺼져 있어요. 글로 이어가도 돼요.'],
    speaker: ['Check your speaker, or keep planning in writing.', '스피커를 확인하거나 글로 이어가세요.'],
    turn_unsaved: ['The last turn may be missing. Check the conversation before continuing.', '마지막 말이 빠졌을 수 있어요. 아래 대화를 확인해 주세요.'],
    idle: ['Voice chat paused. Your planning notes are here.', '잠시 말이 없어 마이크를 껐어요. 나눈 이야기는 여기 있어요.'],
    limit: ['Voice time is up. You can finish in writing.', '음성 대화 시간이 끝났어요. 글로 이어갈 수 있어요.'],
};
const planErrors = {
    PLANNING_PHOTO_DAILY_LIMIT: ['Today’s photo checks are used up. You can still describe what you have.', '오늘은 사진을 더 살펴볼 수 없어요. 준비물을 말이나 글로 알려주세요.'],
    PLANNING_DAILY_LIMIT: ['Today’s new plans are used up. Your draft is saved for tomorrow.', '오늘 만들 수 있는 계획을 모두 만들었어요. 내일 이 초안에서 이어가세요.'],
    PLANNING_COST_LIMIT: ['There isn’t enough planning credit left today. Your draft is saved.', '오늘은 남은 비용 한도로 새 계획을 만들 수 없어요. 초안은 그대로 있어요.'],
    PLANNING_INPUT_TOO_LONG: ['There is too much to fit in one plan. Start a fresh draft with the part you want to explore.', '한 계획에 담기에는 내용이 길어요. 이번에 다룰 부분만 골라 새 초안을 시작해 주세요.'],
    PLANNING_REQUEST_ALREADY_RESERVED: ['This plan was already requested. Reopen the draft to check its latest version.', '이미 생성을 요청한 계획이에요. 초안을 다시 열어 최신 상태를 확인해 주세요.'],
};
const materialMessages = {
    'Three photos have been checked for this draft. Describe the material in words.': '이 초안에서는 사진을 세 장까지 볼 수 있어요. 더 필요한 준비물은 말이나 글로 알려주세요.',
    'Photo recognition is unavailable. Describe what you have in the conversation.': '지금은 사진을 확인하기 어려워요. 어떤 물건인지 말이나 글로 알려주세요.',
    'This photo request was already attempted. Reopen the current draft.': '이미 확인을 요청한 사진이에요. 초안을 다시 열어 어떤 설명이 남았는지 봐주세요.',
    'That photo could not be read.': '사진을 열 수 없어요. 다른 사진을 골라주세요.',
    'Choose a JPEG or PNG photo of your materials.': '준비물이 보이는 JPG나 PNG 사진을 골라주세요.',
    'Try a clearer photo of the materials or add a short description.': '물건이 잘 보이는 사진을 고르거나 어떤 물건인지 말로 알려주세요.',
    'Couldn’t identify the materials in that photo. Add a short description to continue.': '사진만으로는 어떤 물건인지 알기 어려워요. 말이나 글로 알려주세요.',
};

function PlanningMaterial({material, busy, active, onPhoto, onCorrection}) {
    const [description, setDescription] = useState('');
    const [editing, setEditing] = useState(false);
    const input = useRef(null);
    const label = material?.label || material?.description;
    const details = material?.description !== label ? material?.description : '';
    return <details className="agora-planning-material">
        <summary>{label ? say('Planning with ', '이번에 쓸 것 · ') + label : say('Add a book or material', '책이나 준비물 더하기')}</summary>
        {label && <section aria-live="polite">
            <p><strong>{label}</strong>{details && ' · ' + details}</p>
            {!!material.visible_materials?.length && <p>{material.visible_materials.filter(item => item !== label).join(', ')}</p>}
            {material.tentative && <small>{say('This is a first guess. Tell me if I missed something.', '사진을 보고 짐작한 내용이에요. 다르면 말로 고쳐주세요.')}</small>}
            <Button size="sm" variant="ghost" isDisabled={busy} label={say('Edit the description', '설명 직접 고치기')}
                onClick={() => {setDescription(label); setEditing(true);}}/>
            {editing && <form onSubmit={async e => {
                e.preventDefault();
                if (description.trim() && await onCorrection(description.trim())) setEditing(false);
            }}>
                <label htmlFor="planning-material-description">{say('What is it?', '어떤 물건인가요?')}</label>
                <input id="planning-material-description" maxLength={1200} value={description}
                    onChange={e => setDescription(e.target.value)} readOnly={busy}/>
                <Button type="submit" label={say('Save description', '이 설명 쓰기')} isDisabled={busy || !description.trim()}/>
            </form>}
        </section>}
        <p>{say('Choose a photo for OpenAI to identify. Agora keeps the description.', '사진을 고르면 OpenAI가 무엇인지 살펴봐요. Agora에는 설명만 남아요.')}{active &&
            ' ' + say('Voice chat will pause.', '사진을 넣는 동안 음성 대화는 잠시 멈춰요.')}</p>
        <input ref={input} type="file" data-action="material-photo" accept="image/jpeg,image/png,image/webp" hidden
            onChange={e => { const file = e.currentTarget.files[0]; e.currentTarget.value = ''; if (file) void onPhoto(file); }}/>
        <Button variant="secondary" size="sm" isDisabled={busy} onClick={() => input.current?.click()}
            label={label ? say('Choose another photo', '다른 사진 고르기') : say('Choose a photo', '사진 고르기')}/>
    </details>;
}

function PlanningRoom({draft, original, childName, busy, fail, voice, typing, quota, initialText, actions}) {
    const [text, setText] = useState(initialText || '');
    const heading = useRef(null), input = useRef(null), bottom = useRef(null);
    const turns = draft?.turns || [];
    const active = ['connecting', 'listening', 'speaking', 'muted'].includes(voice.status);
    const selected = Boolean(original || draft?.base_id);
    const voiceLabel = {
        connecting: say('Connecting…', '연결 중…'), listening: say('Listening', '듣고 있어요'),
        speaking: say('Agora is speaking', 'Agora가 말하고 있어요'), muted: say('Mic muted', '마이크가 꺼져 있어요'),
    };
    useEffect(() => { heading.current?.focus({preventScroll:true}); }, []);
    useEffect(() => { if (typing) input.current?.focus(); }, [typing]);
    useEffect(() => {
        const list = bottom.current;
        if (list && turns.length > 1 && list.scrollHeight - list.scrollTop - list.clientHeight < 180)
            list.scrollTop = list.scrollHeight;
    }, [turns.length]);
    const title = draft?.title;
    const opening = draft && (draft.opening || original?.opening || original?.brief?.kid_opening);
    async function send(event) {
        event.preventDefault();
        if (!text.trim() || busy) return;
        const value = text;
        if (await actions.send(value.trim())) setText(current => current === value ? '' : current);
    }
    if (!draft && busy) return <section className="agora-planning-room" aria-busy="true">
        <header className="agora-plan-bar"><Button variant="ghost" size="sm" label={say('Back', '돌아가기')} onClick={actions.back}/></header>
        <p role="status" tabIndex={-1} ref={heading}>{busy}</p>
    </section>;
    return <section className="agora-planning-room" data-planning-mode={draft?.mode || (selected ? 'selected' : 'scratch')}>
        <header className="agora-plan-bar">
            <Button variant="ghost" size="sm" label={say('Back', '돌아가기')} onClick={actions.back}/>
            {childName && <span>{childName}</span>}
        </header>
        <h1 tabIndex={-1} ref={heading}>{title || say('What would you like to explore together?', '아이와 어떤 이야기를 나누고 싶으세요?')}</h1>
        {opening && <p className="agora-planning-opening">{opening}</p>}
        {selected && !turns.length && <p>{say('Keep this plan, or tell me what you’d like to change.', '그대로 써도 되고, 바꾸고 싶은 점만 이야기해도 돼요.')}</p>}
        {turns.length > 0 && <ol className="agora-planning-turns" ref={bottom} aria-label={say('Planning conversation', '계획하며 나눈 이야기')}>
            {turns.map((turn,index) => <li key={turn.id || index} data-role={turn.role}>
                <strong>{turn.role === 'assistant' ? 'Agora' : say('You', '나')}</strong><p>{turn.text}</p>
            </li>)}
        </ol>}
        <section className="agora-planning-controls">
            {active ? <>
                <p role="status" className="agora-voice-state">{voiceLabel[voice.status]}</p>
                <div className="agora-plan-actions">
                    <Button label={voice.status === 'muted' ? say('Unmute mic', '마이크 켜기') : say('Mute mic', '마이크 끄기')}
                        isDisabled={voice.status === 'connecting'} onClick={actions.mute}/>
                    <Button variant="secondary" label={say('End voice chat', '음성 대화 닫기')} onClick={actions.endVoice}/>
                    <Button variant="ghost" label={say('Type instead', '글로 이어가기')} onClick={actions.type}/>
                </div>
            </> : typing ? <form className="agora-planning-message" onSubmit={send}>
                <label htmlFor="planning-parent-turn">{say('Your message', '하고 싶은 말')}</label>
                <textarea ref={input} id="planning-parent-turn" value={text} maxLength={4000} onChange={e => setText(e.target.value)}
                    readOnly={busy} rows={3} onKeyDown={e => {
                        if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                            e.preventDefault(); e.currentTarget.form?.requestSubmit();
                        }
                    }}/>
                <div className="agora-plan-actions">
                    <Button type="submit" label={say('Send', '보내기')} isDisabled={busy || !draft || !text.trim()}/>
                    <Button variant="ghost" label={say('Switch to voice', '말로 이야기하기')} onClick={actions.showVoice} isDisabled={busy}/>
                </div>
            </form> : <>
                <p className="agora-planning-privacy">{say('This is just for planning. While you talk, your voice goes to OpenAI. Agora saves the words.', '지금은 부모님과 계획만 짜요. 이야기하는 동안 음성은 OpenAI로 전송되고 Agora에는 글만 남아요.')} <a
                    href="https://developers.openai.com/api/docs/guides/your-data" target="_blank" rel="noopener noreferrer">{say('Data policy', '데이터 처리 안내')}</a></p>
                <div className="agora-plan-actions">
                    <Button data-action="talk" label={say('Talk with Agora', '말로 이야기하기')} isDisabled={busy || !draft} onClick={actions.talk}/>
                    <Button data-action="type" variant="ghost" label={say('Type instead', '글로 이야기하기')} isDisabled={busy || !draft} onClick={actions.type}/>
                </div>
            </>}
            {(fail || voice.reason) && <p role="alert">{fail || say(...(voiceErrors[voice.reason] ||
                ['Voice chat is unavailable. You can keep planning in writing.', '음성 연결이 어려워요. 글로 이어갈 수 있어요.']))}</p>}
            {busy && <p role="status">{busy}</p>}
        </section>
        {draft && <PlanningMaterial material={draft.material} active={active} busy={!!busy}
            onPhoto={actions.photo} onCorrection={actions.correctMaterial}/>}
        <div className="agora-planning-next">
            {selected && draft && (original || draft.base_id) && <Button
                data-action="use-original" variant="secondary" label={say('Use as is', '그대로 쓰기')} onClick={actions.original} isDisabled={!!busy}/>}
            {(draft?.choice || draft?.material || turns.some(t => t.role === 'parent')) && <Button data-action="finish"
                label={draft?.status === 'READY' ? say('View plan', '계획 보기') : say('Make this plan', '이대로 계획 만들기')}
                onClick={actions.finish} isDisabled={!!busy || Boolean(text.trim())}/>}
            {quota && draft?.status !== 'READY' && <small>{say(`New plans left today: ${quota.remaining} of ${quota.limit}.`,
                `오늘 더 만들 수 있는 계획은 ${quota.remaining}개예요. 하루에 ${quota.limit}개까지 만들 수 있어요.`)}
                {quota.resets_at && ' ' + say('Resets at ', '다시 만들 수 있는 시간 · ') +
                    new Date(quota.resets_at).toLocaleTimeString(isKorean() ? 'ko-KR' : 'en-US',{hour:'numeric',minute:'2-digit'})}</small>}
            {draft && (turns.length > 0 || draft.material) && !active && <Button variant="ghost" size="sm" label={say('Discard this draft', '이 초안 지우기')}
                isDisabled={!!busy} onClick={actions.discard}/>}
        </div>
    </section>;
}

export function createPlanningRoom(host, {api, getChild, childName, onVisibility, onReview, onOriginal, onChange}) {
    const root = createRoot(host);
    let entry = null, draft = null, speech = null, epoch = 0, busy = '', fail = '', typing = false, quota = null;
    let voice = {status:'closed'}, pendingFinish = null, pendingTurn = null, closingVoice = null;
    const current = ticket => entry && ticket === epoch && entry.child === getChild();
    const request = (name, body) => api('/family/planning/' + name, body);
    const ref = () => ({child_id:entry.child, draft_id:draft.id, version:draft.version});
    function draw() {
        root.render(entry ? <Theme><PlanningRoom key={epoch} draft={draft}
            original={entry.original} childName={childName()} busy={busy} fail={fail} voice={voice} typing={typing} quota={quota} initialText={entry.initialText}
            actions={{back:async () => { const ticket = epoch; await stopVoice(); if (current(ticket)) close(true); },
                discard, original:useOriginal, finish:() => finish(), send, talk,
                photo:file => material({file}), correctMaterial:correction => material({correction}),
                mute:() => speech?.setMuted(voice.status !== 'muted'), endVoice:stopVoice,
                type:async () => {
                    const ticket = epoch;
                    if (speech || closingVoice) await stopVoice();
                    if (current(ticket)) { typing = true; draw(); }
                },
                showVoice:() => { typing = false; draw(); }}}/></Theme> : null);
    }
    function close(refresh = false) {
        const wasOpen = Boolean(entry);
        ++epoch;
        const controller = speech;
        speech = null; entry = null; draft = null; busy = ''; fail = ''; pendingFinish = null; pendingTurn = null;
        voice = {status:'closed'}; typing = false; host.hidden = true; quota = null;
        if (controller) void controller.stop().catch(() => {});
        if (wasOpen) { draw(); onVisibility(false); }
        if (wasOpen && refresh) onChange();
    }
    async function open({original, saved, resume, reviewed = false, writing = false, initialText = ''} = {}) {
        close();
        const ticket = ++epoch;
        entry = {child:getChild(), original, saved, reviewed, initialText}; typing = writing; host.hidden = false;
        busy = say('Opening your planning conversation…', '기획 대화를 여는 중…');
        onVisibility(true); draw();
        try {
            const result = resume ? await request('status', {child_id:entry.child, draft_id:resume}) :
                await request('open', {child_id:entry.child, ...(original && {starter:{id:original.id}}),
                    ...(original?.catalog_revision && {catalog_revision:original.catalog_revision}),
                    ...(!original && !saved && {fresh:true}),
                    ...(reviewed && {reviewed:true}),
                    ...(saved?.plan_id && {plan_id:saved.plan_id, plan_version:saved.version})});
            if (!current(ticket)) return false;
            if (!result.draft) throw Error(say('This draft is no longer available.', '이제 열 수 없는 초안이에요.'));
            draft = result.draft; quota = result.planning_quota || null;
            return true;
        } catch (error) {
            if (current(ticket)) fail = error.message;
            return false;
        } finally { if (current(ticket)) { busy = ''; draw(); } }
    }
    async function stopVoice() {
        if (closingVoice) return closingVoice;
        const controller = speech;
        if (!controller) return;
        const stopping = controller.stop();
        closingVoice = stopping;
        try { await stopping; }
        finally {
            if (closingVoice === stopping) closingVoice = null;
            if (speech === controller) { speech = null; voice = {status:'closed'}; draw(); }
        }
    }
    async function useOriginal() {
        if (busy || !entry) return;
        const ticket = epoch, reviewed = entry.reviewed;
        const choice = !reviewed && entry.original?.catalog_revision && draft.base_id
            ? {...entry.original, id:draft.base_id} : entry.original || {id:draft.base_id};
        await stopVoice();
        if (!current(ticket)) return;
        close(true); await onOriginal(choice, reviewed);
    }
    async function discard() {
        if (!draft || busy || !host.ownerDocument.defaultView.confirm(say('Delete these planning notes?', '지금까지 나눈 기획 대화를 지울까요?'))) return;
        const ticket = epoch;
        busy = say('Removing draft…', '초안을 지우는 중…'); draw();
        try {
            await request('discard', ref());
            if (current(ticket)) close(true);
        } catch (error) { if (current(ticket)) { busy = ''; fail = error.message; draw(); } }
    }
    async function material({file, correction}) {
        if (busy || !draft) return false;
        const ticket = epoch;
        busy = file ? say('Looking at the photo…', '사진을 살펴보는 중…') : say('Updating the description…', '설명을 고치는 중…');
        fail = ''; draw();
        try {
            await stopVoice();
            if (!current(ticket)) return false;
            const attachment = file ? {photo:await preparePhoto(file, host.ownerDocument)} : {correction};
            if (!current(ticket)) return false;
            const result = await request('material', {...ref(), request_id:crypto.randomUUID(), ...attachment});
            if (!current(ticket)) return false;
            draft = result.draft; pendingFinish = null; pendingTurn = null; quota = result.planning_quota || quota;
            busy = ''; draw(); return true;
        } catch (error) { await showFailure(ticket, error); return false; }
    }
    async function send(text, createRequested = false) {
        if (!draft || busy) return false;
        const ticket = epoch;
        pendingTurn = pendingTurn?.text === text && pendingTurn.version === draft.version ? pendingTurn :
            {...ref(), text, role:'parent',channel:'text',request_id:crypto.randomUUID(), ...(createRequested && {request_plan:true})};
        busy = say('Thinking it through…', '답변을 기다리는 중…'); fail = ''; draw();
        try {
            const result = await request('turn', pendingTurn);
            if (!current(ticket)) return false;
            pendingTurn = null; pendingFinish = null; draft = result.draft; quota = result.planning_quota || quota; busy = '';
            voice = {status:'closed'};
            if (result.reply_unavailable) fail = say('Your message is saved. You can add more or make the plan now.', '말씀하신 내용은 남았어요. 더 덧붙이거나 지금 계획을 만들 수 있어요.');
            draw();
            if (createRequested || result.plan_requested) await finish();
            return true;
        } catch (error) {
            await showFailure(ticket, error);
            return false;
        }
    }
    async function showFailure(ticket, error) {
        if (!current(ticket)) return;
        if (draft && error.status >= 400 && error.status < 500) {
            const latest = await request('status', {child_id:entry.child, draft_id:draft.id}).catch(() => null);
            if (!current(ticket)) return;
            if (!latest?.draft) { close(true); return; }
            if (latest.draft.version !== draft.version) {
                draft = latest.draft; pendingTurn = null; pendingFinish = null;
                error = Error(say('This draft changed in another window. Check the latest conversation before you continue.',
                    '다른 창에서 초안이 바뀌었어요. 아래에서 최신 대화를 확인해 주세요.'));
            }
            quota = latest.planning_quota || quota;
        }
        const code = Object.keys(planErrors).find(key => error.message?.includes(key));
        busy = ''; fail = code ? say(...planErrors[code]) : isKorean() && materialMessages[error.message] || ui(error.message); draw();
    }
    async function finish() {
        if (!draft || busy) return;
        const ticket = epoch;
        busy = say('Putting your plan together…', '나눈 이야기로 계획을 만드는 중…'); fail = ''; draw();
        try {
            const wasTalking = Boolean(speech);
            await stopVoice();
            if (!current(ticket)) return;
            if (wasTalking && voice.reason === 'turn_unsaved') {
                busy = ''; draw(); return;
            }
            pendingFinish ||= {...ref(), request_id:crypto.randomUUID()};
            const result = await request('finish', pendingFinish);
            if (!current(ticket)) return;
            const previous = entry.original || (draft.choice && draft.choice.id !== result.choice.id ? draft.choice : null);
            close(); await onReview(result, previous);
        } catch (error) {
            await showFailure(ticket, error);
        }
    }
    async function talk() {
        if (speech || closingVoice || !draft || busy) return;
        const ticket = epoch, identity = {child_id:entry.child, draft_id:draft.id};
        fail = '';
        const controller = createPlanningVoice({
            connect:({sdp}) => request('voice/open', {...identity, version:draft.version, sdp, processing_consent:true}),
            disconnect:({call_id}) => request('voice/close', {...identity, call_id}),
            async onTurn({role, text, item_id}) {
                if (!current(ticket)) throw Error('Planning room closed.');
                const result = await request('turn', {...ref(), role, text, channel:'voice', request_id:item_id});
                if (!current(ticket)) return;
                draft = result.draft; quota = result.planning_quota || quota; pendingFinish = null; draw();
                return result;
            },
            onPlanRequest() { if (current(ticket)) void finish(); },
            onState(state) {
                if (!current(ticket) || speech !== controller) return;
                voice = state;
                if (state.status === 'error' || state.reason) typing = true;
                if (state.status === 'closed' || state.status === 'error') speech = null;
                draw();
            },
        });
        speech = controller;
        try { await controller.start(); }
        catch { if (current(ticket)) { speech = null; typing = true; voice = {status:'error',reason:'connection'}; draw(); } }
    }
    // A returning parent must not see a draft derived from a corrected or deleted family source.
    let visibilityCheck = 0;
    async function visibility() {
        const check = ++visibilityCheck, ticket = epoch;
        if (!entry) return;
        if (host.ownerDocument.hidden) {
            host.hidden = true; void stopVoice();
        } else if (draft) {
            try {
                const result = await request('status', {child_id:entry.child, draft_id:draft.id});
                if (check !== visibilityCheck || !current(ticket)) return;
                if (!result.draft) { close(true); return; }
                draft = result.draft; pendingFinish = null; pendingTurn = null;
                host.hidden = false; draw();
            } catch { if (check === visibilityCheck && current(ticket)) close(true); }
        } else { host.hidden = false; }
    }
    const doc = host.ownerDocument;
    doc.addEventListener('visibilitychange', visibility);
    return {open, close, send, get active() { return Boolean(entry); }, dispose() {
        doc.removeEventListener('visibilitychange', visibility); close(); root.unmount();
    }};
}
