const englishDays = ['sunday', 'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday'];
const koreanDays = ['일요일', '월요일', '화요일', '수요일', '목요일', '금요일', '토요일'];
const pad = value => String(value).padStart(2, '0');

export function timeFields(date) {
    return {
        day:`${date.getFullYear()}-${pad(date.getMonth()+1)}-${pad(date.getDate())}`,
        time:`${pad(date.getHours())}:${pad(date.getMinutes())}`,
    };
}

export function asksForReminder(text) {
    const direct = /^(?:please\s+|(?:can|could|would) you\s+)?remind (?:me|us)\b/i.test(text.trim());
    return direct && /\b(?:remind (?:me|us) to|today|tomorrow|later|[a-z]+day|next week|in \d+ (?:minute|hour)s?)\b/i.test(text) ||
        /(?:알려\s*(?:줘|줄래|줄 수 있어)|기억해\s*(?:줘|줄래))\s*[?!.。]?$/u.test(text.trim()) &&
        /(?:알림|내일|모레|요일|\d+\s*(?:분|시간|시)|나중에|다음에)/u.test(text);
}

export function suggestedTime(text, now = new Date()) {
    const clean = text.toLowerCase();
    const delta = clean.match(/\bin\s+(\d{1,4})\s*(minutes?|hours?)\b|(?<!\d)(\d{1,4})\s*(분|시간)\s*(?:뒤|후)/u);
    if (delta) {
        const minutes = Number(delta[1] ?? delta[3]) * (/^hour|시간/u.test(delta[2] ?? delta[4]) ? 60 : 1);
        if (minutes > 0) return timeFields(new Date(Math.ceil((now.getTime()+minutes*60000)/60000)*60000));
    }
    const day = new Date(now);
    const enDay = englishDays.findIndex(name => new RegExp(`\\b${name}\\b`).test(clean));
    const koDay = koreanDays.findIndex(name => clean.includes(name));
    const weekday = enDay >= 0 ? enDay : koDay;
    if (/\b(?:the )?day after tomorrow\b|모레/u.test(clean)) day.setDate(day.getDate()+2);
    else if (/\btomorrow\b|내일/u.test(clean)) day.setDate(day.getDate()+1);
    else if (weekday >= 0) day.setDate(day.getDate()+(weekday-day.getDay()+7)%7);
    else if (!/\btoday\b|오늘/u.test(clean)) return {day:'', time:''};

    const english = clean.match(/\b(\d{1,2})(?::(\d\d))?\s*(am|pm)\b/);
    const korean = clean.match(/(오전|오후)\s*(\d{1,2})\s*시(?:\s*(\d\d?)\s*분)?/u);
    const hour = Number(english?.[1] ?? korean?.[2]);
    const minute = Number(english?.[2] ?? korean?.[3] ?? 0);
    const pm = english?.[3] === 'pm' || korean?.[1] === '오후';
    return {day:timeFields(day).day, time:hour >= 1 && hour <= 12 && minute < 60 ? `${pad(hour%12+(pm?12:0))}:${pad(minute)}` : ''};
}

export function quietNow(date) {
    return date.getHours() >= 21 || date.getHours() < 8;
}

export function confirmedSchedule(day, time, now = new Date()) {
    if (!day || !time) return {error:'missing'};
    const local_time = `${day}T${time}`;
    const date = new Date(local_time);
    if (!Number.isFinite(date.getTime())) return {error:'invalid'};
    const matches = value => {
        const local = timeFields(value);
        return local.day === day && local.time === time;
    };
    if (!matches(date)) return {error:'invalid'};
    for (const delta of [-86400000, 86400000]) {
        const offset = new Date(date.getTime()+delta).getTimezoneOffset()-date.getTimezoneOffset();
        if (offset && matches(new Date(date.getTime()+offset*60000))) return {error:'ambiguous'};
    }
    if (date <= now) return {error:'past'};
    if (quietNow(date)) {
        const next = new Date(date);
        if (next.getHours() >= 21) next.setDate(next.getDate()+1);
        next.setHours(8,0,0,0);
        return {error:'quiet', next:timeFields(next)};
    }
    return {due_at:date.toISOString(), local_time, zone:Intl.DateTimeFormat().resolvedOptions().timeZone};
}
