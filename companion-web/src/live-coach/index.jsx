import {durationLabel, ui} from '../../../web/pilot-text.mjs';
import React, {Fragment, useEffect, useLayoutEffect, useRef, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {flushSync} from 'react-dom';
import {Button, ChatComposer, ChatComposerInput, ChatMessage, ChatMessageBubble, ChatMessageList, HStack, Heading, Icon, Link, Text, Theme, VStack} from '../sds/primitives.jsx';
import './live-coach.css';

function ChatGlyph(props) {
  return <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6"
    strokeLinejoin="round" strokeLinecap="round" {...props}>
    <path d="M5 4.5h14a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-8l-5.5 3v-3H5a2 2 0 0 1-2-2v-9a2 2 0 0 1 2-2Z"/>
    <path d="M8 9h8m-8 4h5"/>
  </svg>;
}

function PanelTitle({icon, children}) {
  return <HStack className="lc-panel-title" gap={2} align="center">
    <Icon icon={icon} size="sm"/>
    <Heading level={2}>{children}</Heading>
  </HStack>;
}

function Flow({rows}) {
  const openQuestion = rows.find(row => row.kind === 'OPEN_QUESTION');
  return <aside className="lc-flow" aria-label={ui("Conversation")}>
    <PanelTitle icon="microphone">{ui("Conversation")}</PanelTitle>
    {openQuestion && <VStack className="lc-open-question" gap={1}>
      <Text as="p" display="block" type="label" weight="semibold">{ui(openQuestion.label)}</Text>
      <Text as="p" display="block">{openQuestion.text}</Text>
    </VStack>}
    <slot name="transcript" />
  </aside>;
}

function Knowledge({rows, standalone = false}) {
  if (!standalone && !rows.length) return null;
  const label = ui(standalone ? 'Background knowledge' : 'Worth knowing');
  const articles = rows.filter(row => row.text);
  const links = rows.filter(row => !row.text);
  return <aside className="lc-knowledge" aria-label={label}>
    <PanelTitle icon="info">{label}</PanelTitle>
    {articles.map(row => <article className="lc-reference" key={row.url + row.text}>
      {row.title && <Heading level={3}>{row.title}</Heading>}
      <Text as="p" display="block">{row.text}</Text>
      <Link href={row.url} target="_blank" rel="noopener noreferrer" title={row.title || undefined}>
        {row.publisher ? `${ui('Source')} · ${row.publisher}` : ui('Open source')}
      </Link>
    </article>)}
    {links.length > 0 && <VStack gap={2} className="lc-source-list">
      <Text as="p" type="label" weight="semibold">{ui('Source material')}</Text>
      {links.map(row => <Link key={row.url} href={row.url} target="_blank" rel="noopener noreferrer">{row.title || row.publisher}</Link>)}
    </VStack>}
    {!articles.length && !links.length && <Text as="p" color="secondary">{ui('No sourced background for this topic yet.')}</Text>}
  </aside>;
}

function Opening({guide, guided = false, first = true}) {
  if (!guide) return null;
  const title = ui(guided ? (first ? 'Say this first' : 'Opening question') : 'Start here');
  return <section className={guided ? 'lc-opening lc-first-words' : 'lc-opening'} aria-label={title}>
    <Heading level={2}>{title}</Heading>
    <Text as="p" display="block" weight="semibold" className="lc-opening-lead">{guide.opening}</Text>
    {guided && first && <Text as="p" display="block" color="secondary">{ui('Then give your child time to answer.')}</Text>}
    {!guided && guide.follow_up && <VStack gap={1} className="lc-opening-next">
      <Text as="p" display="block" type="label" weight="semibold">{ui("If you need a follow-up")}</Text>
      <Text as="p" display="block">{guide.follow_up}</Text>
    </VStack>}
  </section>;
}

function SessionPlan({plan, first, clock}) {
  const extras = <>
    {!!plan.choices?.length && <details><summary>{ui('Choices to read together')}</summary>
      <ol>{plan.choices.map(choice => <li key={choice}>{choice}</li>)}</ol>
    </details>}
    {plan.clue && <section><Heading level={3}>{ui('Next clue')}</Heading><Text as="p">{plan.clue}</Text></section>}
    {plan.finish && <section><Heading level={3}>{ui('To finish')}</Heading><Text as="p">{plan.finish}</Text></section>}
    {plan.original_opening && <details><summary>{ui('Read the full setup')}</summary>
      <Text as="p">{plan.original_opening}</Text>
    </details>}
  </>;
  return <VStack as="section" className="lc-session-plan" aria-label={ui('Session plan')} gap={3}>
    <HStack className={plan.has_child_turn ? 'lc-opening-wide' : undefined} align="center" justify="between" gap={2} wrap="wrap">
      <Heading level={2}>{ui('Session plan')}</Heading>
      {clock && <Text className="lc-plan-clock" type="label" color="secondary" aria-label={ui('Elapsed and planned time')}>
        {clock}{plan.minutes ? ` / ${durationLabel(plan.minutes)}` : ''}
      </Text>}
    </HStack>
    {plan.has_child_turn ? <>
      <details className="lc-opening-reference"><summary>{ui('See the opening question')}</summary>
        <Text as="p" className="lc-opening-lead">{plan.opening}</Text>
      </details>
      {extras}
    </> : <><Opening guide={plan} guided first={first}/>{extras}</>}
  </VStack>;
}

function PlanRoutes({routes}) {
  if (!routes.length) return null;
  return <details className="lc-plan-routes">
    <summary>{ui('Other ways to explore')}</summary>
    <VStack gap={3}>{routes.map(route => <section key={route.id} className="lc-plan-route">
      {route.title && <Heading level={3}>{route.title}</Heading>}
      <Text as="p" weight="semibold">{route.question}</Text>
      {(route.when || route.explanation || route.skip || route.hint || route.extension) &&
        <details>
          <summary>{ui('When to use it')}</summary>
          <VStack gap={2}>
            {route.when && <Text as="p">{route.when}</Text>}
            {route.explanation && <Text as="p">{route.explanation}</Text>}
            {route.skip && <Text as="p" color="secondary">{ui('Skip if')} {route.skip}</Text>}
            {route.hint && <Text as="p">{route.hint}</Text>}
            {route.extension && <Text as="p">{route.extension}</Text>}
          </VStack>
        </details>}
    </section>)}</VStack>
  </details>;
}

function ParentChat({state, ask}) {
  const [draft, setDraft] = useState('');
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  const active = useRef(true);
  const inFlight = useRef(false);
  const chatLog = useRef(null);
  const latestAnswer = useRef(null);
  const following = useRef(true);
  useEffect(() => {
    active.current = true;
    return () => { active.current = false; };
  }, []);
  const history = state.messages;
  const busy = sending || state.chatPending;
  const tooLong = Array.from(draft.trim()).length > 650;
  const lastAnswer = history.at(-1)?.answer;
  useLayoutEffect(() => {
    const log = chatLog.current;
    if (following.current && log && latestAnswer.current) {
      log.scrollTop += latestAnswer.current.getBoundingClientRect().top - log.getBoundingClientRect().top;
    }
  }, [history.length, lastAnswer]);
  async function send(value) {
    const question = value.trim();
    if (!question || tooLong || !state.chatEnabled || busy || inFlight.current) return;
    inFlight.current = true;
    following.current = true;
    setError('');
    setSending(true);
    try {
      const applied = await ask(question);
      if (active.current && applied) setDraft('');
    } catch (err) {
      if (active.current) {
        setDraft(value);
        setError(ui(err.message || 'Couldn’t get a reply. Try again.'));
      }
    } finally {
      inFlight.current = false;
      if (active.current) setSending(false);
    }
  }
  return <aside className="lc-chat" aria-label={ui("Parent-only chat")}>
    <PanelTitle icon={ChatGlyph}>{ui("Ask Agora")}</PanelTitle>
    <Text as="p" type="supporting" color="secondary">{ui("Only available during this conversation.")}</Text>
    <section className="lc-chat-body" aria-label={ui("Chat messages and reply")}>
      <section className="lc-chat-log" role="log" aria-label={ui("Private messages")} aria-live="polite" ref={chatLog}
        onScroll={event => {
          const log = event.currentTarget;
          following.current = log.scrollHeight - log.scrollTop - log.clientHeight < 8;
        }}>
        <ChatMessageList gap={3}>
          {history.map((item, index) => <Fragment key={index}>
            <ChatMessage sender="user"><ChatMessageBubble><Text>{item.question}</Text></ChatMessageBubble></ChatMessage>
            <ChatMessage sender="assistant">
              <article ref={index === history.length - 1 ? latestAnswer : undefined}><Text as="p">{item.answer}</Text></article>
            </ChatMessage>
          </Fragment>)}
        </ChatMessageList>
      </section>
      <VStack gap={1} className="lc-composer">
        {state.chatEnabled && !draft && !busy && state.flow.some(row => ['Child','아이'].includes(row.label)) &&
          <Button label={ui("Help them ask a question")} variant="secondary" size="sm"
            onClick={() => send(ui('How could I help my child ask the next question?'))} />}
        <ChatComposer density="compact" elevation="none" value={draft}
          onChange={value => {setDraft(value); if (error) setError('');}}
          onSubmit={send} isDisabled={!state.chatEnabled || busy}
          sendButton={tooLong ? <Button label={ui("Send")} size="sm" isDisabled /> : undefined}
          input={<ChatComposerInput label={ui("Message to Agora")} hasHistory={false}
            placeholder={ui("Ask about the conversation")} onKeyDown={event => {
              if (tooLong && event.key === 'Enter' && !event.shiftKey) event.preventDefault();
            }} />} />
        <p className="lc-chat-status" role="status">
          {tooLong ? ui('Use 650 characters or fewer.') : error || (busy ? ui('Waiting for a reply…') : state.chatHint)}
        </p>
      </VStack>
    </section>
  </aside>;
}

function Workspace({data, ask, conversationKey, showChat}) {
  if (data.guided || Array.isArray(data.inquiryRoutes)) return <Theme>
    <section aria-label={ui('Live coaching workspace')} className={`lc-layout lc-inquiry${data.liveCardFirst ? ' lc-card-first' : ''}`}>
      <section className="lc-center lc-guidance" aria-label={ui('Live coaching')}>
        {!data.sessionPlan && <Opening guide={data.opening} guided />}
        {data.hasSuggestions && <VStack className="lc-suggestion-intro" gap={1}>
          <Heading level={2}>{ui('Questions and clues')}</Heading>
        </VStack>}
        {data.keepListening && <Text as="p" display="block" color="secondary" className="lc-listening-cue">
          {ui('Keep listening. You can look back here when you need another idea.')}
        </Text>}
        <slot name="guidance" />
        {!Array.isArray(data.inquiryRoutes) && <PlanRoutes routes={data.planRoutes}/>}
      </section>
      {(data.sessionPlan || data.knowledge.length > 0) && <VStack as="aside" className="lc-session-reference" gap={3}>
        {data.sessionPlan && <SessionPlan plan={data.sessionPlan}
          first={data.liveCardFirst ? !data.sessionPlan.has_child_turn : Boolean(data.opening)} clock={data.recordingClock}/>}
        {data.knowledge.length > 0 && <Knowledge rows={data.knowledge} standalone />}
      </VStack>}
      <section className="lc-session-tools" aria-label={ui('Conversation tools')}>
        <slot name="transcript" />
        <slot name="project" />
        {showChat && data.chatEnabled && <details className="lc-optional-chat">
          <summary>{ui('Ask Agora')}</summary>
          <ParentChat key={conversationKey} state={data} ask={ask} />
        </details>}
      </section>
    </section>
  </Theme>;
  return <Theme>
    <section aria-label={ui("Live coaching workspace")} className={showChat ? 'lc-layout' : 'lc-layout lc-without-chat'}>
      <Flow rows={data.flow} />
      <section className="lc-center" aria-label={ui("Live coaching")}>
        <section className="lc-guidance" aria-label={ui("Live talking points")} tabIndex={0}>
          <Opening guide={data.opening}/>
          <slot name="guidance" />
        </section>
        <PlanRoutes routes={data.planRoutes}/>
        <Knowledge rows={data.knowledge} />
      </section>
      {showChat && <ParentChat key={conversationKey} state={data} ask={ask} />}
    </section>
  </Theme>;
}

const emptyData = {
  sessionId: null, flow: [], knowledge: [], planRoutes: [], messages: [], chatRevision: -1,
  chatEnabled: false, chatPending: false, chatHint: ''
};

// Keep legacy nodes in the document for transcript corrections, render ACKs and action listeners.
export function mountLiveCoach(container, {slots, onAsk, showChat = true, initialData = emptyData}) {
  const doc = container.ownerDocument;
  const host = doc.createElement('div');
  host.className = 'lc-host';
  const shadow = host.attachShadow({mode: 'open'});
  const sheet = doc.createElement('link');
  sheet.rel = 'stylesheet';
  sheet.href = '/live-coach.css';
  const app = doc.createElement('div');
  shadow.append(sheet, app);
  const portals = Object.entries(slots).map(([name, node]) => {
    const marker = doc.createComment('Live coach slot: ' + name);
    const oldSlot = node.getAttribute('slot');
    node.before(marker);
    node.slot = name;
    host.append(node);
    return {marker, node, oldSlot};
  });
  container.append(host);
  const root = createRoot(app);
  let data = emptyData;
  let generation = 0;
  let closed = false;

  async function ask(question) {
    const sessionId = data.sessionId;
    const origin = generation;
    const response = await onAsk({question, sessionId});
    if (closed || origin !== generation || !data.chatEnabled || sessionId !== response.session_id) return false;
    if (response.status !== 'READY' || !Array.isArray(response.messages) ||
        !Number.isInteger(response.revision)) throw new Error(ui('The reply was cut off. Try again.'));
    if (response.revision < data.chatRevision) return false;
    update({...data, messages: response.messages, chatRevision: response.revision,
      chatPending: Boolean(response.pending)});
    return true;
  }
  function update(next) {
    if (closed) return;
    const nextSession = next.sessionId !== data.sessionId;
    const incoming = {...emptyData, ...next};
    if (!nextSession && incoming.chatRevision < data.chatRevision) {
      for (const key of ['chatEnabled', 'chatHint', 'chatPending', 'chatRevision', 'messages']) incoming[key] = data[key];
    }
    if (nextSession || data.chatEnabled !== incoming.chatEnabled) generation++;
    data = incoming;
    root.render(<Workspace data={data} ask={ask} conversationKey={generation} showChat={showChat}/>);
  }
  function destroy() {
    if (closed) return;
    closed = true;
    root.unmount();
    for (const {marker, node, oldSlot} of portals) {
      if (oldSlot === null) node.removeAttribute('slot');
      else node.setAttribute('slot', oldSlot);
      marker.replaceWith(node);
    }
    host.remove();
  }
  flushSync(() => update(initialData));
  return {update, destroy};
}
