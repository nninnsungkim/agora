import {ui, isKorean, durationLabel} from '../../web/pilot-text.mjs';
import './companion.css';
import { appendSourceDate, recheckPlanOnReturn, sourceLink } from '../../web/conundrums.js';
import { createHomeComposer, planningPayload } from './home-composer.jsx';
import { createPlanShelf } from './plan-shelf.jsx';
import {createPlanningRoom} from './planning-room.jsx';
import {validFocus} from './coaching-focus.jsx';
import {mountProjectInvitation} from './project-workspace.jsx';
export {mountProjects} from './project-workspace.jsx';
export {mountFamilyOnboarding} from './family-onboarding.jsx';
export {mountWorkbenchNotes} from './workbench-onboarding.jsx';


const newsRetryDelays = [1500, 3500, 7000];
const conundrumShelf = 'conundrum-collection';
const feedTransfer = 'agora.feed.language-transfer';
const dayOfVisit = () => new Date().toDateString();
const conundrumTopics = {community:'Community', games:'Games', animals:'Animals', space:'Space',
    inventions:'Inventions', stories:'Stories', nature:'Nature', technology:'Technology',
    teams:'Teamwork', everyday:'Everyday life'};

import {preparePhoto} from '../../web/material-photo.mjs';

export function mountCompanion(element, { api, initialInbox, onStart, onProject }) {
    const doc = element.ownerDocument;
    const feedLabels = { continue: ui('Pick up together'), adjacent: ui('A related idea'), discover: ui('Discover') };
    const create = (tag, className, text = '') => {
        const node = doc.createElement(tag);
        node.className = className;
        node.textContent = text;
        return node;
    };
    const button = (className, text) => {
        const node = create('button', className, text);
        node.type = 'button';
        return node;
    };
    const home = create('section', 'agora-home');
    const header = create('div', 'agora-home-header');
    const topicHost = create('section', 'agora-topic-host');
    const composer = createHomeComposer(header, topicHost, {onScratch: () => customize(), onPlan: () => makePlan(), onUseTopic: () => makePlan(true),
        onSuggest: suggestOpenings, onEdit: editTopic, onMaterials: toggleMaterials, onPhoto: attachPhoto,
        onSettings: next => { settings = next; controls(); }, onAge: saveAge, onBrowse: toggleConundrums,
        onMoon: () => customize({id:isKorean() ? 'EA013-ko' : 'EA013'}), onBook: makeBookPlan,
        api, onLibrary: choice => customize(choice), onReview: choice => review(choice, '', true),
        onFilter: filterFeed, onMake: planFromFeed, onFocusRestored:() => { pendingFocus = null; },
        onBrowseAge: (value) => { browseAge = value; present(conundrumChoices()); }});
    const list = create('ul', 'agora-sessions');
    list.setAttribute('aria-labelledby', 'agora-recommendations');
    const feedback = create('div', 'agora-feedback');
    const status = create('p', '');
    status.setAttribute('role', 'status');
    const undo = button('agora-text-action', ui('Undo'));
    feedback.append(status, undo);
    const error = create('p', 'agora-error');
    error.setAttribute('role', 'alert');
    const retry = button('agora-text-action', ui('Try again'));
    const chooseTarget = create('section', 'agora-edit-target');
    chooseTarget.setAttribute('aria-label', ui('Choose a plan to change'));
    chooseTarget.hidden = true;
    const shelfHost = create('section', 'agora-plan-shelf');
    shelfHost.id = 'agora-plan-review';
    const roomHost = create('section', 'agora-room-host');
    roomHost.hidden = true;
    home.append(header, list, shelfHost, roomHost, feedback, error, retry, chooseTarget, topicHost);
    const projectHost = onProject ? create('section', 'agora-project-invitation-host') : null;
    const projectInvitation = projectHost ? mountProjectInvitation(projectHost, api, onProject) : null;
    if (projectHost) home.append(projectHost);
    element.replaceChildren(home);

    let inbox = initialInbox.value;
    let recommended;
    let active;
    let previous;
    let restored;
    let busy = false;
    let disposed = false;
    let generating = false;
    let options = [];
    let newsTimer;
    let revision = 0;
    let topic = '';
    let materials = false;
    let photo = null;
    let settings = {minutes:'', difficulty:null};
    let browseAge = 'ALL';
    let fallback = false;
    let readingPhoto = false;
    let reviewing = false;
    let returnFocus = null;
    let today = {text:'', day:dayOfVisit()};
    let dayTimer;
    let lastFocusedWork, pendingFocus;
    home.addEventListener('focusin', event => {
        const card = event.target.closest('[data-catalog-id]');
        const row = card?.closest('[data-row-id]');
        if (row) lastFocusedWork = {workId:card.dataset.catalogId, rowId:row.dataset.rowId};
    });
    const room = createPlanningRoom(roomHost, {api, getChild:() => inbox?.child_id, childName:() => inbox?.child_name,
        onVisibility:open => {
            home.classList.toggle('agora-planning', open);
            if (!open) {
                checkDay();
                if (returnFocus?.isConnected) returnFocus.focus({preventScroll:true});
            }
        },
        onOriginal:(choice, reviewed) => reviewed ? true : review(choice, '', true),
        onReview:(result, previous) => shelf.accept(result, previous),
        onChange:() => { void shelf.refresh(); }});
    const shelf = createPlanShelf(shelfHost, {api, getChild:() => inbox?.child_id, childName:() => inbox?.child_name, onStart,
        onResume:id => room.open({resume:id}), onCustomize:(original, saved) => customize(original, saved, true),
        onOutdated() {
            clearFeed();
            void refresh();
        },
        onReviewChange(open) {
            reviewing = open;
            home.classList.toggle('agora-reviewing', open);
            if (!open) checkDay();
            if (!open && returnFocus?.isConnected && home.getClientRects().length) returnFocus.focus({preventScroll:true});
        }});

    function customize(original, saved, reviewed = false) {
        if (!inbox?.child_id || (original?.child_id && original.child_id !== inbox.child_id)) return;
        ++revision; generating = false; clearTimeout(newsTimer);
        chooseTarget.hidden = true; returnFocus = doc.activeElement;
        return room.open({original, saved, reviewed});
    }

    function review(choice, edit = '', asIs = false) {
        if (choice.child_id && choice.child_id !== inbox?.child_id) return Promise.resolve(false);
        if (!validFocus(settings.coaching_weights)) {
            status.textContent = ui('Use whole numbers adding up to 100%.');
            return Promise.resolve(false);
        }
        ++revision;
        room.close();
        generating = false;
        clearTimeout(newsTimer);
        if (!returnFocus?.isConnected || !asIs || home.contains(doc.activeElement)) {
            const origin = doc.activeElement;
            if (origin?.getClientRects().length && origin !== doc.body) returnFocus = origin;
        }
        chooseTarget.hidden = true;
        return shelf.open(choice, edit, asIs ? undefined : planningPayload(settings).coaching_weights, asIs);
    }

    function familyEvidence(refs) {
        const details = create('details', 'agora-evidence');
        details.append(create('summary', '', ui('From your family history')));
        const words = create('div', '');
        details.append(words);
        let request = 0;
        details.ontoggle = async () => {
            const ticket = ++request;
            words.replaceChildren();
            if (!details.open) return;
            words.textContent = ui('Loading…');
            try {
                const records = await Promise.all(refs.slice(0, 3).map(ref =>
                    api('/family/source', { record_id: ref.source_id, revision: ref.revision })));
                if (details.open && request === ticket && !disposed) {
                    words.replaceChildren(...records.map(record => create('blockquote', '', record.text)));
                }
            } catch {
                if (details.open && request === ticket && !disposed) words.textContent = ui('Couldn’t open the current source.');
            }
        };
        return details;
    }

    function controls() {
        const browsing = active?.id === conundrumShelf;
        const showRows = Array.isArray(inbox?.feed_rows) && !browsing &&
            (!active || active.id === recommended?.id);
        composer.render({child: inbox?.child_name, childId: inbox?.child_id, age: inbox?.child_age, hasInbox: !!inbox, busy, generating,
            hasTopic: !!topic.trim(), materials, photo, readingPhoto, fallback, settings, browsing,
            browseAge, library: inbox?.library, catalog:inbox?.catalog_items, external:inbox?.external_items,
            rows:showRows ? inbox.feed_rows : null, today:inbox?.feed_today, restoreFocus:pendingFocus,
            hasConundrums: Boolean(inbox?.conundrums?.length)});
        undo.textContent = previous ? ui('Undo') : ui('Back to recommendations');
        undo.hidden = browsing || !previous && (!recommended || active?.id === recommended.id);
        undo.disabled = busy;
        retry.hidden = !!inbox || error.hidden;
        retry.disabled = busy;
        for (const { control } of options) {
            control.setAttribute('aria-disabled', String(busy));
            control.tabIndex = busy ? -1 : 0;
        }
    }

    function showError(message = '') {
        error.textContent = message;
        error.hidden = !message;
    }

    function present(invitation) {
        const rowView = Array.isArray(inbox?.feed_rows) && (!invitation || invitation.id === recommended?.id);
        const choices = rowView ? [] : invitation?.choices ?? [];
        if (active?.id !== invitation?.id || options.length !== choices.length ||
            invitation?.id === conundrumShelf && invitation !== active) {
            const compact = invitation?.id === conundrumShelf || (choices.length > 1 && choices[0].feed_lane &&
                choices.every(choice => choice.feed_lane === choices[0].feed_lane));
            list.classList.toggle('agora-single-lane', Boolean(compact));
            options = choices.map((choice, index) => {
                const item = create('li', '');
                item.dataset.lane = choice.feed_lane || ['continue', 'adjacent', 'discover'][index % 3];
                const control = create('a', 'agora-session');
                control.dataset.action = 'choose-session';
                control.href = '#agora-plan-review';
                const copy = create('span', 'agora-session-copy');
                let category = choice.session_type;
                if (!compact && choice.feed_lane) {
                    category = choice.feed_lane === 'continue' ? feedLabels.continue :
                        [feedLabels[choice.feed_lane], choice.session_type].filter(Boolean).join(' · ');
                }
                if (category) copy.append(create('small', 'agora-session-type', category));
                copy.append(create('strong', '', choice.title), create('span', '', choice.opening));
                const duration = create('small', 'agora-duration', choice.minutes ? durationLabel(choice.minutes) : '');
                duration.hidden = !choice.minutes;
                const arrow = create('span', 'agora-chevron', isKorean() ? '수업 고르기' : 'Choose session');
                if (!compact) {
                    const surface = create('span', 'agora-card-surface');
                    surface.setAttribute('aria-hidden', 'true');
                    control.append(surface);
                }
                control.append(copy, duration, arrow);
                item.append(control);
                control.onclick = event => { event.preventDefault(); if (!busy) void customize(choice); };
                const preview = create('a', 'agora-review-link agora-direct-plan', isKorean() ? '원안 바로 보기' : 'View original plan');
                preview.href = '#agora-plan-review';
                preview.setAttribute('aria-label', ui('Review & save') + ' — ' + choice.title);
                preview.onclick = event => { event.preventDefault(); if (!busy) void review(choice, '', true); };
                item.append(preview);
                if (choice.activity) {
                    const activity = create('details', 'agora-evidence');
                    activity.append(create('summary', '', ui('How to try it')), create('p', '', choice.activity));
                    item.append(activity);
                }
                if (choice.source?.publisher) {
                    const credit = create('small', 'agora-news-source');
                    const isMaterialReference = ['PRODUCT_REFERENCE', 'BOOK_REFERENCE'].includes(choice.source.kind);
                    const label = isMaterialReference ? choice.source.title : choice.source.publisher;
                    const link = sourceLink(label, choice.source.url);
                    link.title = choice.source.title || choice.source.publisher;
                    credit.append(link);
                    appendSourceDate(credit, choice.source.published_on);
                    item.append(credit);
                }
                if (choice.visible_materials?.length) {
                    item.append(create('small', 'agora-news-source', (isKorean() ? '사진 속 준비물: ' : 'Seen in the photo: ') + choice.visible_materials.join(', ')));
                }
                if (choice.source_refs?.length) item.append(familyEvidence(choice.source_refs));
                return { item, control };
            });
            list.replaceChildren(...options.map(option => option.item));
        }
        active = invitation;
        list.hidden = rowView || !active;
        list.classList.toggle('agora-sessions', !rowView);
        if (!active && inbox && !rowView) status.textContent = ui('No suggestions are available yet.');
        controls();
    }

    // The first three choices are usable while the shared news feeds warm up.
    // A late news response cannot replace a parent's revision, undo or selection.
    function updateWhenNewsArrives(attempt = 0) {
        clearTimeout(newsTimer);
        if (room.active || inbox?.timely_status !== 'REFRESHING' || attempt >= newsRetryDelays.length || !active?.choices[0]?.feed_lane) return;
        const ticket = revision;
        newsTimer = setTimeout(async () => {
            if (disposed || ticket !== revision || busy || reviewing || room.active || doc.hidden || !home.getClientRects().length) return;
            if (topic || materials || home.contains(doc.activeElement)) return;
            try {
                const next = await getInbox();
                if (disposed || ticket !== revision || busy || topic || materials || home.contains(doc.activeElement) || !home.getClientRects().length) return;
                receive(next, true);
                updateWhenNewsArrives(attempt + 1);
            } catch { /* Keep the available choices; the next visit refreshes the feed. */ }
        }, newsRetryDelays[attempt]);
    }

    function receive(value, keepRestored = false) {
        if (inbox && value.child_id !== inbox.child_id) {
            room.close();
            today = {text:'', day:dayOfVisit()};
            lastFocusedWork = null;
        }
        inbox = value;
        recommended = value.messages.find(message => message.id === value.recommendation_id);
        const latest = value.messages.findLast(message => message.choices?.length);
        const retained = keepRestored && (restored?.home ? recommended :
            restored?.against === latest?.id &&
            value.messages.find(message => message.id === restored?.id && message.choices?.length));
        if (!retained) restored = null;
        if (previous && !value.messages.some(message => message.id === previous.id && message.choices?.length)) previous = null;
        present(keepRestored && active?.id === conundrumShelf && value.conundrums?.length
            ? conundrumChoices() : retained || latest);
        if (value.child_id && !reviewing && home.getClientRects().length) {
            void projectInvitation?.show(value.child_id).catch(() => {});
        }
    }

    function conundrumChoices() {
        const [from, to] = browseAge.split('-').map(Number);
        const matches = inbox.conundrums.filter(choice => browseAge === 'ALL' ||
            choice.age_range?.[0] <= to && choice.age_range?.[1] >= from);
        return {id: conundrumShelf, choices: matches.map(choice => {
            const ages = choice.age_range?.join('–');
            const label = ages && (isKorean() ? ages + '세' : 'Ages ' + ages);
            return {...choice, session_type:[ui(conundrumTopics[choice.interest]), label].filter(Boolean).join(' · ')};
        })};
    }

    function toggleConundrums() {
        if (!inbox?.conundrums?.length || busy || generating) return;
        ++revision;
        clearTimeout(newsTimer);
        showError();
        chooseTarget.hidden = true;
        status.textContent = '';
        previous = null;
        if (active?.id === conundrumShelf) {
            restored = {home: true};
            present(recommended);
            updateWhenNewsArrives();
        } else {
            present(conundrumChoices());
        }
    }

    async function run(label, perform) {
        if (busy || disposed) return;
        revision++;
        generating = false;
        clearTimeout(newsTimer);
        busy = true;
        showError();
        status.textContent = label;
        controls();
        try {
            return await perform();
        } catch (failure) {
            if (!disposed) showError(failure?.message || ui('Couldn’t load this. Try again.'));
        } finally {
            if (!disposed) {
                busy = false;
                if (status.textContent === label) status.textContent = '';
                controls();
            }
        }
    }

    async function refresh() {
        if (busy || disposed || generating) return;
        async function reload(ticket) {
            const value = await getInbox();
            if (!disposed && ticket === revision) {
                receive(value, true);
                await shelf.refresh();
                updateWhenNewsArrives();
            }
        }
        if (!inbox) return run(ui('Loading ideas…'), () => reload(revision));
        // Already visible plans stay actionable while the family feed refreshes.
        // Opening or starting one supersedes this response.
        const ticket = ++revision;
        try { await reload(ticket); }
        catch (failure) { if (!disposed && ticket === revision) showError(failure.message); }
    }

    function getInbox(text = today.day === dayOfVisit() ? today.text : '') {
        return api('/companion/inbox', {feed_request:text});
    }

    function watchDay() {
        clearTimeout(dayTimer);
        if (!today.text) return;
        const next = new Date();
        next.setHours(24,0,0,0);
        dayTimer = setTimeout(checkDay, Math.max(1, next - Date.now()));
    }

    function checkDay() {
        if (!today.text || today.day === dayOfVisit()) return;
        if (busy) { dayTimer = setTimeout(checkDay, 1000); return; }
        if (reviewing || room.active) return;
        today = {text:'', day:dayOfVisit()};
        clearFeed();
        void refresh();
    }

    function clearFeed() {
        if (inbox && Array.isArray(inbox.feed_rows)) inbox = {...inbox, feed_rows:[], feed_today:null, messages:[]};
        previous = restored = recommended = null;
        present(null);
    }

    const foregroundFeed = recheckPlanOnReturn(doc, {
        active:() => !disposed && !room.active && !reviewing && home.getClientRects().length &&
            inbox?.feed_rows?.some(row => row.items.some(item => item.source_refs?.length)),
        cover:checking => home.classList.toggle('agora-verifying-feed', checking),
        async verify() {
            const ticket = revision;
            const result = await getInbox();
            if (!disposed && ticket === revision) receive(result, true);
        },
        unavailable() { if (!disposed) clearFeed(); },
    });

    function filterFeed(text) {
        const scope = inbox?.child_id;
        if (!scope || disposed) return;
        return run(ui('Loading ideas…'), async () => {
            const ticket = revision;
            const result = await getInbox(text);
            if (disposed || ticket !== revision || inbox?.child_id !== scope || result.child_id !== scope) return;
            today = {text, day:dayOfVisit()};
            watchDay();
            previous = restored = null;
            receive(result);
            present(recommended);
        });
    }

    function planFromFeed(text) {
        if (!text || !inbox || disposed) return;
        return run(ui('Preparing your plan…'), async () => {
            returnFocus = doc.activeElement;
            if (await room.open({writing:true})) await room.send(text);
        });
    }

    // Hand a one-use filter to this tab only when the parent explicitly switches language.
    function carryFeedToLanguage(language) {
        if ((!today.text && !lastFocusedWork) || today.day !== dayOfVisit() || !inbox?.child_id) return;
        try {
            sessionStorage.setItem(feedTransfer, JSON.stringify({...today, focus:lastFocusedWork,
                child:inbox.child_id, language, at:Date.now()}));
        } catch { /* Browsing without storage remains available. */ }
    }

    function takeLanguageTransfer() {
        try {
            const raw = sessionStorage.getItem(feedTransfer);
            sessionStorage.removeItem(feedTransfer);
            if (!raw) return '';
            const value = JSON.parse(raw);
            if (value.child === inbox?.child_id && value.day === dayOfVisit() && Date.now() - value.at < 60000 &&
                value.language === (isKorean() ? 'ko' : 'en')) return value;
        } catch { /* A missing or expired transfer starts with the ordinary feed. */ }
        return '';
    }

    function makePlan(useOwnWords = false) {
        const text = topic.trim();
        const withMaterials = !useOwnWords && (photo || materials);
        if ((!text && !photo) || !inbox || busy || (generating && !useOwnWords) || readingPhoto || disposed) return;
        const planning = planningPayload(settings);
        if (!withMaterials && !useOwnWords && !Object.keys(planning).length) {
            return run(ui('Preparing your plan…'), async () => {
                if (await room.open({writing:true})) await room.send(text, true);
            });
        }
        const intent = withMaterials ? 'material_plan' : useOwnWords || inbox.mode !== 'REAL_LLM' ? 'exact' : 'plan';
        const payload = {intent, text, planning, request_id: crypto.randomUUID()};
        if (withMaterials && photo) payload.photo = photo;
        return run(ui('Preparing your plan…'), async () => {
            try {
                const reply = await api('/companion/reply', payload);
                if (disposed) return false;
                previous = active;
                fallback = false;
                photo = null;
                receive(reply);
                return review(reply.starting_choice);
            } catch (error) {
                fallback = intent === 'plan';
                throw error;
            }
        });
    }

    function makeBookPlan(text) {
        const scope = inbox?.child_id;
        if (!text || !scope || disposed) return;
        return run(ui('Preparing your plan…'), async () => {
            const reply = await api('/companion/reply', {
                intent:'book', text, planning:planningPayload(settings), request_id:crypto.randomUUID()
            });
            if (disposed || inbox?.child_id !== scope || reply.child_id !== scope) return;
            previous = active;
            receive(reply);
            return review(reply.starting_choice);
        });
    }

    function saveAge(age) {
        return run(ui('Saving…'), async () => {
            const child = inbox.child_id;
            const saved = await api('/family/child-age', {child_id: child, age});
            if (disposed || inbox.child_id !== saved.child_id) return;
            inbox = {...inbox, child_age: saved.age};
        });
    }
    async function suggestOpenings(asNewTopic = false) {
        const text = topic.trim();
        if (!text || photo || materials || !inbox || busy || generating || readingPhoto || disposed) return;
        // The general topic box has no selected plan. An apparent edit must have an explicit target.
        // A plan's own editor always applies the full request directly, regardless of wording.
        if (asNewTopic !== true && active?.choices?.length &&
            (/^(?:please\s+)?(?:make (?:it|that|them)\s+(?!about\b|on\b)|keep (?:it|the|that)\b|shorter\b|easier\b|harder\b|no materials\b|(?:we (?:only )?have|only)\s+(?:\w+\s+)?minutes?\b)/i.test(text) || (isKorean() && /^(?:더 (?:쉽게|어렵게|짧게)|준비물 없이|(?:\d+|오|십)분(?:으로|만| 안에))/.test(text)))) {
            if (active.choices.length === 1) return review(active.choices[0], text);
            const useTopic = button('agora-text-action', ui('Use as a new topic'));
            useTopic.onclick = () => { chooseTarget.hidden = true; void suggestOpenings(true); };
            chooseTarget.replaceChildren(create('p', '', ui('Which plan would you like to change?')),
                ...active.choices.map(choice => {
                    const use = button('agora-text-action', choice.title);
                    use.onclick = () => review(choice, text);
                    return use;
                }), useTopic);
            chooseTarget.hidden = false;
            chooseTarget.querySelector('button')?.focus();
            return;
        }
        const ticket = ++revision;
        const payload = { intent: 'openings',
            text, planning: planningPayload(settings), request_id: crypto.randomUUID() };
        generating = true;
        showError();
        status.textContent = ui('Finding openings…');
        controls();
        try {
            const next = await api('/companion/reply', payload);
            if (disposed || ticket !== revision) return;
            previous = active;
            receive(next);
            status.textContent = ui('Choose a plan to review.');
        } catch (failure) {
            if (!disposed && ticket === revision) {
                fallback = true;
                status.textContent = '';
                showError(failure?.message || ui('Couldn’t generate a question. Your topic is ready to use.'));
            }
        } finally {
            if (!disposed && ticket === revision) {
                generating = false;
                controls();
            }
        }
    }
    retry.onclick = refresh;
    function toggleMaterials() {
        materials = !materials;
        photo = null;
        status.textContent = '';
        showError();
        controls();
    }

    async function attachPhoto(file) {
        if (!file) {
            photo = null;
            controls();
            return;
        }
        readingPhoto = true;
        showError();
        controls();
        try {
            photo = await preparePhoto(file, doc);
        } catch (failure) {
            if (!disposed) showError(failure?.message || ui('Use a JPEG, PNG or WebP photo.'));
        } finally {
            readingPhoto = false;
            if (!disposed) controls();
        }
    }

    function editTopic(value) {
        topic = value;
        fallback = false;
        chooseTarget.hidden = true;
        if (generating) {
            revision++;
            generating = false;
        }
        status.textContent = '';
        showError();
        controls();
    }
    undo.onclick = () => {
        revision++;
        generating = false;
        topic = '';
        photo = null;
        materials = false;
        const invitation = previous || recommended;
        restored = invitation.id === recommended?.id ? { home: true } : { id: invitation.id, against: active.id };
        previous = null;
        showError();
        present(invitation);
        status.textContent = restored.home ? ui('Back to recommendations.') : ui('Previous topics restored.');
        composer.clear();
    };
    showError(initialInbox.error?.message);
    doc.addEventListener('visibilitychange', checkDay);
    if (inbox) {
        receive(inbox);
        void shelf.refresh();
        updateWhenNewsArrives();
        const transferred = takeLanguageTransfer();
        if (transferred) {
            const applied = transferred.text ? filterFeed(transferred.text) : null;
            if (transferred.focus) Promise.resolve(applied).then(() => {
                if (!disposed && !reviewing && !room.active) {
                    pendingFocus = transferred.focus; controls();
                }
            });
        }
    }
    else present(null);

    return {
        dispose() { disposed = true; clearTimeout(newsTimer); clearTimeout(dayTimer); doc.removeEventListener('visibilitychange', checkDay); foregroundFeed.dispose(); room.dispose(); shelf.dispose(); composer.dispose(); projectInvitation?.dispose(); element.replaceChildren(); },
        carryFeedToLanguage,
        planFromParentNotes(child, text) {
            if (child !== inbox?.child_id) return false;
            return room.open({writing:true, initialText:text});
        },
        review,
        get childId() { return inbox?.child_id; },
        leavePlan() { room.close(true); shelf.close(); },
        invalidatePlans() { ++revision; clearFeed(); room.close(); shelf.invalidate(); },
        refresh,
    };
}
