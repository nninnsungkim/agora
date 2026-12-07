import {ui, isKorean} from './pilot-text.mjs';
// Presentation only: never invent, rewrite, score or truncate the model's words.
export function talkingPointParts(message) {
  const paragraphs = String(message ?? '').trim().split(/\r?\n\s*\r?\n/);
  return { lead: paragraphs[0] || '', detail: paragraphs.slice(1) };
}

export function supportingTurns(card, turns) {
  const ids = new Set(card?.guidance?.evidence_turn_ids || []);
  return turns.filter(t => ids.has(t.turn_id) && ['FINAL', 'CORRECTED'].includes(t.transcript_status));
}

export function talkingPointContext(card, glance, pending = false) {
  const matching = glance?.display_id === card?.display_id ? glance : null;
  const through = matching?.context_through_ms ?? card?.reviewed_through_ms ??
    card?.reference_delivery?.reviewed_through_ms;
  if (typeof through !== 'number' || !Number.isFinite(through) || through < 0) return '';
  const seconds = Math.floor(through / 1000);
  const clock = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
  if ((card.kind || card.fast_primary) && matching?.newer_completed_speech) {
    return ui('From earlier in the conversation');
  }
  if (isKorean()) return `${clock}까지의 대화` +
    (pending && matching?.newer_completed_speech ? ' · 새 발화를 살펴보는 중' : '');
  return 'Context through ' + clock +
    (pending && matching?.newer_completed_speech ? ' · Considering newer speech' : '');
}

export function updateTalkingPointContext(container, card, glance, pending = false) {
  let node = container.querySelector('.talking-point-context');
  if (!node) {
    node = container.ownerDocument.createElement('p');
    node.className = 'talking-point-context';
    container.querySelector('.talking-point')?.after(node);
  }
  const text = talkingPointContext(card, glance, pending);
  if (node.textContent !== text) node.textContent = text;
  node.hidden = !text;
}

export function renderTalkingPoint(container, card, turns, openHistoricalSource, glance, pending = false) {
  const doc = container.ownerDocument;
  const el = (tag, text, cls) => {
    const node = doc.createElement(tag);
    node.textContent = text;
    if (cls) node.className = cls;
    return node;
  };
  const { lead, detail } = talkingPointParts(card.guidance.message);
  const content = el('div', '', 'talking-point');
  content.dataset.guidanceMessage = card.guidance.message;
  content.dataset.displayId = card.display_id;
  content.append(el('h3', lead, 'talking-point-lead'));
  const foldDetail = detail.length > 0 && /\?["”’']?$/.test(lead) && !card.boundary_support &&
    doc.body?.classList.contains('landscape-coach');
  if (!foldDetail) {
    for (const paragraph of detail) content.append(el('p', paragraph, 'talking-point-detail'));
  }
  container.replaceChildren(content);
  if (card.card_context?.title) content.before(el('p', card.card_context.title, 'talking-point-basis'));
  updateTalkingPointContext(container, card, glance, pending);
  if (card.guidance_source === 'PREPARED_SESSION') {
    container.append(el('p', ui('From the session plan'), 'talking-point-basis'));
  }
  const evidence = supportingTurns(card, turns);
  const sources = card.context_sources || [];
  const knowledge = (card.knowledge_sources || []).filter(source => /^https?:\/\//i.test(source.url));
  const explanation = card.card_context?.why;
  if (!explanation && !foldDetail && !evidence.length && !sources.length && !knowledge.length) return;
  const disclosure = doc.createElement('details');
  disclosure.className = 'talking-point-evidence';
  disclosure.append(el('summary', explanation || foldDetail ? ui('Context and evidence') :
    knowledge.length ? ui('Evidence and sources') : ui('From your conversation')));
  if (explanation) disclosure.append(el('p', explanation, 'talking-point-detail'));
  if (foldDetail) {
    for (const paragraph of detail) disclosure.append(el('p', paragraph, 'talking-point-detail'));
  }
  for (const turn of evidence) {
    const quote = el('blockquote', '');
    quote.dataset.turnId = turn.turn_id;
    quote.append(el('small', {PARENT:ui('Parent'), CHILD:ui('Child'), OTHER:ui('Speaker')}[turn.speaker] || ui('Speaker')),
      el('p', turn.text));
    disclosure.append(quote);
  }
  for (const source of sources) {
    const button = el('button', ui('See earlier evidence'), 'link');
    button.type = 'button';
    button.onclick = () => openHistoricalSource?.(source, button);
    disclosure.append(button);
  }
  for (const source of knowledge) {
    const link = el('a', source.title || source.publisher);
    link.href = source.url;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    disclosure.append(link);
  }
  container.append(disclosure);
}

// The server's slot order keeps a refinement in place and appends new options.
// Filtering for paint must not reorder it or bring a retired row back.
export function visibleStackItems(stack, mayDisplay) {
  return stack.map(card => {
    if (mayDisplay(card)) return card;
    const previous = card.previous_wording;
    return previous?.stack_id === card.stack_id && previous?.delivery_status === 'RENDER_CONFIRMED'
      ? previous : null;
  }).filter(card => card?.guidance);
}

export function waitsForReader(container, card) {
  const previous = card?.previous_wording;
  if (!previous || previous.delivery_status !== 'RENDER_CONFIRMED' ||
      previous.stack_id !== card.stack_id) return false;
  const rows = container.dataset?.inquiryBoard ? container.querySelectorAll('.stack-point') : container.children;
  return [...rows].some(row => row.dataset.displayId === previous.display_id &&
    row.querySelector('.talking-point-evidence[open]'));
}

const TRACKS = ['QUESTION', 'ACTION'];

// Keep a lead per path, followed by other still-current suggestions that
// arrived while the parent was away. The server owns retirement and coverage.
export function inquiryCards(cards, reading = new Set()) {
  if (cards.some(card => card.boundary_support)) return cards.filter(card => card.boundary_support);
  const chosen = new Map();
  for (const card of cards) {
    const kind = card.route_kind === 'ACTION' ? 'ACTION' : 'QUESTION';
    const current = chosen.get(kind);
    if (!current || (!reading.has(current.display_id) &&
        (reading.has(card.display_id) || (card.issued_at_ms ?? 0) > (current.issued_at_ms ?? 0)))) {
      chosen.set(kind, card);
    }
  }
  const leads = TRACKS.map(kind => chosen.get(kind)).filter(Boolean);
  return [...leads, ...cards.filter(card => (card.opening_material || card.buffered_while_hidden) && !leads.includes(card))];
}

function routePanel(doc, kind) {
  const section = doc.createElement('section');
  section.className = 'inquiry-track';
  section.dataset.kind = kind;
  const heading = doc.createElement('h2');
  heading.className = 'inquiry-track-heading';
  heading.textContent = ui(kind === 'QUESTION' ? 'Follow a question' : 'Try it together');
  const prepared = doc.createElement('p');
  prepared.className = 'inquiry-track-current';
  const live = doc.createElement('div');
  live.className = 'inquiry-track-live';
  section.append(heading, prepared, live);
  return section;
}

function showLine(element, value) {
  if (element.textContent !== value) element.textContent = value;
  element.hidden = !value;
}

// A prepared option can be a verbatim sentence from a multi-sentence opening.
export function repeatsOpening(line, opening) {
  if (!line || !opening) return false;
  const normalize = text => text.trim().replace(/[.!?。！？]+$/u, '').replace(/\s+/gu, ' ');
  const wording = normalize(line);
  return normalize(opening) === wording ||
    opening.split(/(?<=[.!?。！？])\s+|\n/u).some(sentence => normalize(sentence) === wording);
}

export function renderInquiryTracks(container, routes, cards, turns, openSource, glance, pending, opening = '',
                                    {latest = null, prioritize = false} = {}) {
  if (!container.dataset.inquiryBoard) {
    container.replaceChildren(...TRACKS.map(kind => routePanel(container.ownerDocument, kind)));
    container.dataset.inquiryBoard = 'true';
  }
  let primary = container.querySelector('.latest-live-point');
  if (prioritize && !primary) {
    primary = container.ownerDocument.createElement('div');
    primary.className = 'latest-live-point';
    container.prepend(primary);
  } else if (!prioritize && primary) {
    primary.remove();
    primary = null;
  }
  if (primary) {
    container.dataset.liveCardFirst = 'true';
    renderTalkingPointStack(primary, cards.filter(card => card.display_id === latest), turns, openSource, glance, pending);
  } else delete container.dataset.liveCardFirst;
  for (const section of [...container.children].filter(row => row.dataset.kind)) {
    const kind = section.dataset.kind;
    const route = routes.find(item => item.kind === kind);
    const pathCards = cards.filter(item => (item.route_kind || 'QUESTION') === kind);
    const card = pathCards[0];
    const [, current, live] = section.children;
    const prepared = repeatsOpening(route?.current, opening) ? '' : route?.current || '';
    const shown = !!(card || prepared);
    section.hidden = !shown;
    section.dataset.active = String(shown);
    showLine(current, card ? '' : prepared);
    const remaining = primary ? pathCards.filter(item => item.display_id !== latest) : pathCards;
    renderTalkingPointStack(live, remaining, turns, openSource, glance, pending);
    if (card && primary && card.display_id === latest) {
      section.hidden = !remaining.length && !prepared;
      showLine(current, remaining.length ? '' : prepared);
    }
    if (route) section.dataset.routeId = route.id;
    else delete section.dataset.routeId;
  }
}

export function renderTalkingPointStack(container, cards, turns, openHistoricalSource, glance, pending) {
  const scrollPane = container.closest('.lc-host')?.shadowRoot?.querySelector('.lc-guidance');
  const focused = container.ownerDocument.activeElement?.closest('.stack-point');
  const reading = focused?.parentElement === container ? focused :
    [...container.children].find(row => row.querySelector('.talking-point-evidence[open]'));
  const before = reading && scrollPane ? reading.getBoundingClientRect().top : null;
  const keys = new Set(cards.map(card => card.stack_id || card.display_id));
  const rows = new Map();
  for (const row of [...container.children]) {
    if (keys.has(row.dataset.stackId)) rows.set(row.dataset.stackId, row);
    else row.remove();
  }
  let next = container.firstElementChild;
  for (const card of cards) {
    const key = card.stack_id || card.display_id;
    const row = rows.get(key) || container.ownerDocument.createElement('article');
    row.dataset.stackId = key;
    row.className = 'stack-point';
    if (row.dataset.displayId !== card.display_id) {
      const disclosure = row.querySelector('.talking-point-evidence');
      const wasOpen = disclosure?.open;
      const focusedSummary = disclosure?.querySelector('summary') === row.ownerDocument.activeElement;
      renderTalkingPoint(row, card, turns, openHistoricalSource, glance, pending);
      const updated = row.querySelector('.talking-point-evidence');
      if (wasOpen && updated) updated.open = true;
      if (focusedSummary) updated?.querySelector('summary')?.focus({preventScroll:true});
      row.dataset.displayId = card.display_id;
    } else {
      updateTalkingPointContext(row, card, glance, pending);
    }
    if (row === next) next = row.nextElementSibling;
    else container.insertBefore(row, next);
  }
  if (before !== null && reading.isConnected) {
    scrollPane.scrollTop += reading.getBoundingClientRect().top - before;
  }
}
