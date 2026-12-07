import React, {useEffect, useState} from 'react';
import {Button, Heading, Text, VStack} from './sds/primitives.jsx';

export function DesktopSetup({korean}) {
    const t = (en, ko) => korean ? ko : en;
    const native = navigator.userAgent.includes('Electron/');
    const [links, setLinks] = useState({});
    useEffect(() => {
        fetch('/desktop/support').then(reply => reply.ok ? reply.json() : {}).then(setLinks).catch(() => {});
    }, []);
    return <VStack gap={4} hAlign="stretch">
        <Heading level={1} size="lg">{t('Agora on your computer', '컴퓨터에 Agora 설치하기')}</Heading>
        {(links.windows || links.mac) && <VStack gap={2}>
            {links.windows && <Button label={t('Download for Windows', 'Windows용 다운로드')}
                onClick={() => location.assign(links.windows)}/>}
            {links.mac && <Button label={t('Download for Mac', 'Mac용 다운로드')}
                onClick={() => location.assign(links.mac)}/>}
            <Text>{t('The first release is free and by invitation.', '첫 출시는 초대받은 가족이 무료로 이용할 수 있어요.')}</Text>
        </VStack>}
        <Text>{t('You can also open Agora in Chrome or Edge on Windows or Mac.',
            'Windows와 Mac의 Chrome 또는 Edge에서도 Agora를 열 수 있어요.')}</Text>
        <VStack as="section" gap={2}>
            <Heading level={2} size="sm">Chrome</Heading>
            <Text>{t('Open the Chrome menu → Cast, save, and share → Install page as app.',
                'Chrome 메뉴에서 ‘전송, 저장, 공유’ → ‘페이지를 앱으로 설치’를 선택하세요.')}</Text>
        </VStack>
        <VStack as="section" gap={2}>
            <Heading level={2} size="sm">Edge</Heading>
            <Text>{t('Open the Edge menu → More tools → Apps → Install this site as an app.',
                'Edge 메뉴에서 ‘기타 도구’ → ‘앱’ → ‘이 사이트를 앱으로 설치’를 선택하세요.')}</Text>
        </VStack>
        <VStack as="section" gap={2}>
            <Heading level={2} size="sm">{t('Microphone', '마이크')}</Heading>
            <Text>{native ? t('Allow Agora to use the microphone when you start recording. If you blocked it earlier, check Microphone under your computer’s privacy settings.',
                '녹음을 시작할 때 Agora의 마이크 사용을 허용하세요. 전에 차단했다면 컴퓨터의 개인정보 설정에서 마이크 권한을 확인하세요.')
                : t('Allow the microphone when you start a conversation. If you blocked it earlier, open site permissions in the browser to allow it.',
                    '대화를 시작할 때 마이크 사용을 허용하세요. 전에 차단했다면 브라우저의 사이트 권한에서 허용할 수 있어요.')}</Text>
        </VStack>
        <VStack as="section" gap={2}>
            <Heading level={2} size="sm">{t('What stays in your account', '가족 계정에 남는 기록')}</Heading>
            <Text>{t('Agora discards audio after transcription. Conversation transcripts stay for 30 days. Your saved plans, summaries, project chats, and project versions stay until you delete them.',
                '음성은 전사 후 폐기해요. 대화 원문은 30일 동안 보관해요. 저장한 계획과 요약, 작업실 대화와 작품 버전은 삭제하기 전까지 남아요.')}</Text>
            <Text>{t('If your connection drops, sign in again to open what you saved. To remove family records, open Family history and use Data controls.',
                '연결이 끊기면 다시 로그인해서 저장한 내용부터 열어 보세요. 가족 기록은 ‘가족 기록’의 데이터 설정에서 삭제할 수 있어요.')}</Text>
        </VStack>
        <Button variant="primary" label={t('Open Agora', 'Agora 열기')}
            onClick={() => location.assign(korean ? '/account#ko' : '/account')}/>
        {links.support && <Button variant="ghost" label={t('Get help', '문의하기')} onClick={() => location.assign(links.support)}/>}
        {links.privacy && <Button variant="ghost" label={t('Privacy policy', '개인정보처리방침')} onClick={() => location.assign(links.privacy)}/>}
        {links.source && <a href={links.source}>{t('Source code for this version', '이 버전의 소스코드')}</a>}
    </VStack>;
}
