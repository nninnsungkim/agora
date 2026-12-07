import React from 'react';
import {Button, Text, TextInput} from './sds/primitives.jsx';
import {ui} from '../../web/pilot-text.mjs';

const labels = {
    curiosity: 'Curiosity', creativity: 'Creativity',
    critical_thinking: 'Critical thinking', persistence: 'Persistence',
};
const even = {curiosity:25, creativity:25, critical_thinking:25, persistence:25};
const invent = {curiosity:0, creativity:70, critical_thinking:0, persistence:30};
const entries = value => Object.keys(labels).map(key => value[key]);

export function validFocus(value) {
    return !value || (entries(value).every(part => /^\d{1,3}$/.test(String(part)) && Number(part) <= 100)
        && entries(value).reduce((sum, part) => sum + Number(part), 0) === 100);
}

export function focusSummary(value) {
    if (!value) return ui('Open focus');
    return Object.entries(labels).filter(([key]) => Number(value[key]) > 0)
        .sort(([a], [b]) => value[b] - value[a])
        .map(([key, label]) => ui(label) + ' ' + value[key] + '%').join(' · ');
}

export function CoachingFocus({value, onChange, disabled, onApply, changed}) {
    const shown = value || even;
    const total = entries(shown).reduce((sum, part) => sum + (Number(part) || 0), 0);
    return <details className="agora-coaching-focus">
        <summary>{ui('Coaching focus')} · {validFocus(value) ? focusSummary(value) : ui('Editing')}</summary>
        <Text color="secondary">{ui('Choose what to practice today. Your child can take either path.')}</Text>
        <section className="agora-focus-presets" aria-label={ui('Focus presets')}>
            <Button type="button" size="sm" variant="secondary" label={ui('Creativity 70% · Persistence 30%')}
                isDisabled={disabled} onClick={() => onChange({...invent})}/>
            <Button type="button" size="sm" variant="ghost" label={ui('Equal shares')}
                isDisabled={disabled} onClick={() => onChange({...even})}/>
        </section>
        <section className="agora-focus-values" aria-label={ui('Percent by skill')}>
            {Object.entries(labels).map(([key, label]) =>
                <TextInput key={key} label={ui(label) + ' (%)'} size="sm" inputMode="numeric" maxLength={3}
                    controlClassName="agora-planning-input" isDisabled={disabled} value={String(shown[key])}
                    onChange={part => onChange({...shown, [key]:part})}/>)}
        </section>
        <Text type="label" color="secondary" role="status">{ui('Total')} {total}%{validFocus(value) ? '' : ' · ' + ui('Use whole numbers adding up to 100%.')}</Text>
        {onApply && changed && <Button type="button" size="sm" label={ui('Update paths')} variant="primary"
            isDisabled={disabled || !validFocus(value)} onClick={onApply}/>}
    </details>;
}
