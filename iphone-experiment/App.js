import React, { useCallback, useEffect, useRef, useState } from 'react';
import { AppState, Linking, Platform, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { SafeAreaProvider, SafeAreaView } from 'react-native-safe-area-context';
import { requestRecordingPermissionsAsync, useAudioStream } from 'expo-audio';
import { fetch } from 'expo/fetch';
import { CAPTURE_LIMIT_MS, LiveAudioCapture } from './live.mjs';
import { PresentationCursor, nextViewDelay } from './presentation.mjs';
import Diagnostics from './Diagnostics';
import FamilyLibrary from './FamilyLibrary';

const apiUrl = process.env.EXPO_PUBLIC_AGORA_URL;
const apiKey = process.env.EXPO_PUBLIC_AGORA_TOKEN;
const roles = { PARENT: 'Parent', CHILD: 'Child' };
const coachingStatusCopy = {
  LLM_NOT_CONFIGURED: 'Coaching is off for this test. You can still try the conversation and save it.',
  UNCERTAIN_TRANSCRIPT_OR_SPEAKER: 'Coaching is waiting for a clearer transcript or speaker match.',
};

async function request(path, input, headers = {}, options = {}) {
  if (!apiUrl || !apiKey) throw new Error('Launch Agora from its Windows test script to connect to the test server.');
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 20_000);
  const abort = () => controller.abort();
  options.signal?.addEventListener('abort', abort, { once: true });
  const binary = input instanceof ArrayBuffer;
  const requestStartedAt = performance.now();
  try {
    const response = await fetch(`${apiUrl}${path}`, {
      method: 'POST',
      headers: { 'X-Agora-Key': apiKey, 'Content-Type': binary ? 'audio/wav' : 'application/json', ...headers },
      body: binary ? input : JSON.stringify(input),
      signal: controller.signal,
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'The rehearsal request failed.');
    result.clientRequestStartedAt = requestStartedAt;
    return result;
  } catch (error) {
    if (controller.signal.aborted) throw new Error('The PC did not respond in time. Check the connection and try again.');
    throw error;
  } finally {
    clearTimeout(timeout);
    options.signal?.removeEventListener('abort', abort);
    if (binary) new Uint8Array(input).fill(0);
  }
}

function Button({ title, onPress, disabled = false, secondary = false }) {
  return (
    <Pressable accessibilityRole="button" disabled={disabled} onPress={onPress}
      style={({ pressed }) => [styles.button, secondary && styles.secondary, (disabled || pressed) && styles.dim]}>
      <Text style={[styles.buttonText, secondary && styles.secondaryText]}>{title}</Text>
    </Pressable>
  );
}

function Experiment({familySettings,onLibrary}) {
  const [consent, setConsent] = useState(false);
  const [session, setSession] = useState(null);
  const [phase, setPhase] = useState('setup');
  const [paused, setPaused] = useState(false);
  const [busy, setBusy] = useState(false);
  const [listening, setListening] = useState(null);
  const [error, setError] = useState('');
  const [turns, setTurns] = useState([]);
  const [coachingCards, setCoachingCards] = useState([]);
  const [coachStatus, setCoachStatus] = useState({});
  const [diagnostics, setDiagnostics] = useState(null);
  const [editing, setEditing] = useState(null);
  const [transcriptOpen, setTranscriptOpen] = useState(false);
  const [samples, setSamples] = useState([]);
  const [decisions, setDecisions] = useState({});
  const capture = useRef(null);
  const captureTimer = useRef(null);
  const isBusy = useRef(false);
  const finish = useRef(null);
  const presentation = useRef(null);
  const renderedCards = useRef(new Map());
  const liveResult = useRef(null);
  const captureError = useRef(null);
  const sessionClock = useRef(0);
  const [typedWords,setTypedWords]=useState('');
  const [typedRole,setTypedRole]=useState('CHILD');
  const [earlierEvidence,setEarlierEvidence]=useState(null);
  const textMode=familySettings?.inputKind==='SYNTHETIC_TEXT';
  useEffect(()=>setEarlierEvidence(record=>record && coachingCards.some(card=>card.display_id===record.displayId)
    ? record : null),[coachingCards]);

  const onBuffer = useCallback((buffer) => {
    const active = capture.current;
    if (!active) return;
    active.push(buffer, performance.now());
  }, []);
  const { stream, isStreaming } = useAudioStream({ sampleRate: 16000, channels: 1, encoding: 'int16', onBuffer });

  function stopCapture() {
    const active = capture.current;
    capture.current = null;
    clearTimeout(captureTimer.current);
    if (active || stream.isStreaming) stream.stop();
    setListening(null);
    return active;
  }

  useEffect(() => {
    const subscription = AppState.addEventListener('change', (state) => {
      if (state !== 'active' && (capture.current || stream.isStreaming)) {
        void capture.current?.cancel().catch(() => {});
        capture.current = null;
        clearTimeout(captureTimer.current);
        stream.stop();
        setListening(null);
        setCoachingCards([]);
        setError('The microphone stopped when you left the app. Read the turn again when ready.');
      }
    });
    return () => {
      subscription.remove();
      clearTimeout(captureTimer.current);
      void capture.current?.cancel().catch(() => {});
      capture.current = null;
      if (stream.isStreaming) stream.stop();
    };
  }, [stream]);

  useEffect(() => {
    if (phase !== 'live') return;
    let cancelled = false, timer;
    const poll = async () => {
      if (cancelled) return;
      let delay = 900;
      if (AppState.currentState !== 'active') {timer=setTimeout(poll,delay); return;}
      const cursor = presentation.current;
      try {
        const query = { session_id: session.session_id,
          since_revision:cursor && cursor.revision >= 0 ? cursor.revision : null };
        let data = await request('/session/view', query);
        if (cancelled || cursor !== presentation.current) return;
        const proposed = cursor?.pendingVerification(data);
        if (proposed && AppState.currentState === 'active') {
          data = await request('/session/view', {...query, verify_display_id:proposed.display_id});
        }
        if (cancelled || cursor !== presentation.current) return;
        delay = nextViewDelay(data.status);
        applyPresentation(data, data.clientRequestStartedAt);
        if (data.status?.error) setError('Coaching is temporarily unavailable. You can keep talking or pause.');
        if (transcriptOpen) {
          const detail = await request('/diagnostics', { session_id: session.session_id });
          if (cancelled) return;
          setDiagnostics(detail);
          setTurns(detail.turns.filter(turn => turn.transcript_status !== 'RETRACTED')
            .map(turn => ({ ...turn, id: turn.turn_id })));
        }
      } catch (problem) {
        if (!cancelled) setError(problem.message);
      } finally { if (!cancelled) timer=setTimeout(poll,delay); }
    };
    timer=setTimeout(poll,0);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [phase, session?.session_id, transcriptOpen]);

  function applyPresentation(view, sentAt = performance.now()) {
    if (!presentation.current?.accept(view, {sentAt, now: performance.now()})) return;
    if (view.status) setCoachStatus(view.status);
    const cards = presentation.current.cards;
    setCoachingCards(previous => previous.length===cards.length &&
      previous.every((card,index)=>card.display_id===cards[index].display_id) ? previous : cards);
    for (const card of cards) {
      if (renderedCards.current.has(card.display_id)) void confirmRender(card.display_id);
    }
  }

  async function confirmRender(displayId) {
    const entry = renderedCards.current.get(displayId);
    const cursor = presentation.current;
    if (!entry || entry.pending || entry.confirmed || cursor?.confirmed.has(displayId) ||
        !cursor?.canAcknowledge(displayId, performance.now()) ||
        AppState.currentState !== 'active') return;
    entry.pending = true;
    try {
      await request('/guidance/rendered', { session_id: cursor.sessionId, display_id: displayId, client_kind:'IPHONE' });
      entry.confirmed = true;
      cursor.confirm(displayId);
    } catch {
      // Retry this same ID on the next view. A lost ACK must not issue a new card.
    } finally { entry.pending = false; }
  }

  async function run(action) {
    if (isBusy.current) return;
    isBusy.current = true;
    setBusy(true);
    setError('');
    try {
      await action();
    } catch (problem) {
      setError(problem.message || 'Something went wrong. Please try again.');
    } finally {
      isBusy.current = false;
      setBusy(false);
    }
  }

  function present(result, active = null) {
    if (result.diagnostics) setDiagnostics(result.diagnostics);
    if (result.diagnostics) applyPresentation(result.diagnostics, result.clientRequestStartedAt);
    if (result.turn?.transcript_status === 'RETRACTED') {
      setTurns(previous => previous.filter(turn => turn.id !== result.turn.id));
    } else if (result.turn) {
      setTurns((previous) => previous.some((turn) => turn.id === result.turn.id)
        ? previous.map((turn) => turn.id === result.turn.id ? result.turn : turn)
        : [...previous, result.turn]);
    }
    if (result.turn?.transcript_status === 'FINAL') {
      setDecisions((previous) => ({ ...previous, [result.decision]: (previous[result.decision] || 0) + 1 }));
    }
  }

  liveResult.current = (result, active) => {
    if (capture.current !== active) return;
    if (result.view) applyPresentation(result.view, result.clientRequestStartedAt);
    if (result.diagnostics) setDiagnostics(result.diagnostics);
    if (result.diagnostics) applyPresentation(result.diagnostics, result.clientRequestStartedAt);
    for (const update of result.updates || []) {
      present({ ...update, transcription_ms: result.transcription_ms }, active);
    }
  };

  captureError.current = (problem, active) => {
    if (capture.current !== active) return;
    stopCapture();
    setCoachingCards([]);
    setError(problem.message);
  };

  finish.current = () => {
    const active = capture.current;
    if (!active || isBusy.current) return;
    clearTimeout(captureTimer.current);
    stream.stop();
    setListening(null);
    void run(async () => {
      try {
        await active.finish();
      } finally {
        if (capture.current === active) capture.current = null;
      }
    });
  };

  function measureLayout(displayId) {
    requestAnimationFrame(() => {
      if (AppState.currentState !== 'active') return;
      if (!presentation.current?.canAcknowledge(displayId, performance.now())) {
        setCoachingCards(cards => cards.filter(card => card.display_id !== displayId));
        return;
      }
      if (!renderedCards.current.has(displayId)) {
        renderedCards.current.set(displayId, { pending: false, confirmed: false });
        setSamples(previous => [...previous, { displayId }]);
      }
      void confirmRender(displayId);
    });
  }

  async function start() {
    if (!textMode) {
      const permission = await requestRecordingPermissionsAsync();
      if (!permission.granted) throw new Error('Allow microphone access in device settings before trying again.');
    }
    const result = await request('/start', { adult_script_consent: consent,
      ...(familySettings?.context?{input_kind:familySettings.inputKind,topic:familySettings.topic,
        child_id:familySettings.childId||null,child_assent:consent,parent_only:!!familySettings.parentOnly,from_source_id:familySettings.fromSourceId||null}:{}) });
    sessionClock.current=performance.now()-(result.diagnostics?.server_now_ms||0);
    presentation.current = new PresentationCursor(result.session_id);
    renderedCards.current.clear();
    setSession(result);
    if(familySettings?.parentOnly)setTypedRole('PARENT');
    setDiagnostics(result.diagnostics);
    setPhase('live');
    if (!textMode) await readTurn('AUTO', result);
  }

  async function readTurn(role, activeSession = session, resuming = false) {
    if (AppState.currentState !== 'active' || (paused && !resuming) || capture.current) return;
    const active = new LiveAudioCapture(request, {
      sessionId: activeSession.session_id, speaker: role,
      onResult: result => liveResult.current?.(result, active),
      onError: problem => captureError.current?.(problem, active),
      onLimit: () => finish.current?.(),
    });
    capture.current = active;
    setListening(role);
    try {
      await active.start();
      if (capture.current !== active || AppState.currentState !== 'active') return;
      await stream.start();
      if (capture.current !== active || AppState.currentState !== 'active') {
        stopCapture();
        await active.cancel();
        return;
      }
      captureTimer.current = setTimeout(() => finish.current?.(), CAPTURE_LIMIT_MS);
    } catch (problem) {
      stopCapture();
      await active.cancel().catch(() => {});
      throw problem;
    }
  }

  async function control(action) {
    presentation.current = null; // Fence any outstanding pre-control response.
    const active = stopCapture();
    if (active) await active.cancel();
    setCoachingCards([]);
    const result = await request('/control', { session_id: session.session_id, action });
    if (action === 'end') {
      setTurns([]);
      setDiagnostics(null);
      setEditing(null);
      setPhase('ended');
    } else {
      setPaused(result.paused);
      if (action === 'resume' && !result.paused) {
        presentation.current = new PresentationCursor(session.session_id);
        if (!textMode) await readTurn('AUTO', session, true);
      }
    }
  }

  function reset() {
    presentation.current = null;
    renderedCards.current.clear();
    setSession(null);
    setDiagnostics(null);
    setSamples([]);
    setDecisions({});
    setPaused(false);
    setConsent(false);
    setTranscriptOpen(false);
    setPhase('setup');
  }

  return (
    <SafeAreaView style={styles.safe}>
      <ScrollView contentContainerStyle={styles.page} keyboardShouldPersistTaps="handled">
        <Text style={styles.brand}>Agora</Text>
        {phase!=='live'&&onLibrary?<Button title="Family history" secondary onPress={onLibrary}/>:null}
        <Text style={styles.eyebrow}>ENGLISH VOICE REHEARSAL</Text>
        {error ? <Text accessibilityRole="alert" style={styles.error}>{error}</Text> : null}

        {phase === 'setup' && <>
          <Text style={styles.title}>Make room for a good conversation.</Text>
          <Text style={styles.copy}>Put the phone nearby and talk together. Short suggestions will appear when they can help. You can pause or end at any time.</Text>
          <Pressable accessibilityRole="checkbox" accessibilityState={{ checked: consent }}
            style={styles.panel} onPress={() => setConsent(!consent)}>
            <Text style={styles.copy}>{consent ? '☑' : '☐'} {familySettings?.context?'The people taking part are ready for this session. Transcripts and context will be kept under my storage settings; original audio is deleted after processing.':'I am an adult reading a script. I agree to send live audio over my private Wi-Fi to this PC for transcription and session-only voice matching. When AI coaching is enabled, conversation text is sent to OpenAI. Recordings are not saved. Voice profiles are cleared when I end the session.'}</Text>
          </Pressable>
          <Button title="Start conversation" onPress={() => run(start)} disabled={!consent || busy} />
        </>}

        {phase === 'live' && <>
          <Text style={styles.title}>{session.topic}</Text>
          {session.coach_mode !== 'REAL_LLM' ? <Text style={styles.error}>
            Coaching is not connected. Listening and transcription are available.
          </Text> : null}
          <Text style={styles.status} accessibilityLiveRegion="polite">
            {paused ? 'Paused · mic off' : isStreaming ? `Listening · ${listening === 'AUTO' ? 'automatic speakers' : roles[listening] || 'selected role'}`
              : busy ? 'Working…' : 'Microphone off'}
          </Text>
          {!textMode&&!listening && !paused ? <Button title="Continue listening" onPress={() => run(() => readTurn('AUTO'))} disabled={busy || !!editing} /> : null}
          {textMode?<View style={styles.panel}>
            <TextInput accessibilityLabel="Words from the conversation" style={styles.input} multiline value={typedWords} onChangeText={setTypedWords} maxLength={4000}/>
            <View style={styles.row}>{(familySettings?.parentOnly?['PARENT']:['PARENT','CHILD']).map(role=><Button key={role} secondary title={(typedRole===role?'✓ ':'')+roles[role]} onPress={()=>setTypedRole(role)}/>)}</View>
            <Button title="Add words" disabled={busy||paused||!typedWords.trim()} onPress={()=>run(async()=>{
              const elapsed=Math.max(0,Math.floor(performance.now()-sessionClock.current)-20);
              present(await request('/events',{schema_version:'guided.turn.v1',session_id:session.session_id,event_id:`event-${Date.now()}-${Math.random()}`,event_type:'TRANSCRIPT_FINAL',turn_id:`turn-${Date.now()}`,transcript_version:1,speaker:typedRole,speaker_id:typedRole.toLowerCase(),role_source:'MANUAL_INPUT',text:typedWords,start_ms:elapsed,end_ms:elapsed,source:'PARENT_ENTERED_TEXT',input_kind:'SYNTHETIC_TEXT',timing_source:'SYNTHETIC',asr_confidence:1,speaker_confidence:null,overlap_ms:null,word_timings:[]}));setTypedWords('');
            })}/>
          </View>:null}
          {__DEV__ && listening ? <Button title="Finish capture · development" secondary disabled={busy} onPress={() => finish.current?.()} /> : null}
          <View style={styles.row}>
            <Button title={paused ? 'Resume' : 'Pause'} secondary disabled={busy} onPress={() => run(() => control(paused ? 'resume' : 'pause'))} />
            <Button title="End session" secondary disabled={busy} onPress={() => run(() => control('end'))} />
          </View>
          {coachingCards.length ? coachingCards.map(coaching => (
            <View key={coaching.stack_id||coaching.display_id} style={styles.card}>
             <View key={coaching.display_id} onLayout={() => measureLayout(coaching.display_id)}>
              <Text style={styles.eyebrow}>FOR THE PARENT</Text>
              {coaching.guidance ? <Text style={styles.copy}>{coaching.guidance.message}</Text> : (coaching.proposals || []).map((proposal) => (
                <View key={proposal.intent} style={styles.option}>
                  <Text style={styles.heading}>{proposal.parent_instruction}</Text>
                  {proposal.suggested_question ? <Text style={styles.copy}>{proposal.suggested_question}</Text> : null}
                </View>
              ))}
              {(coaching.knowledge_sources || []).map((source) => (
                <Pressable key={source.source_id} accessibilityRole="link"
                  accessibilityLabel={`Open source: ${source.title}`}
                  onPress={() => run(() => Linking.openURL(source.url))}>
                  <Text style={[styles.copy, { textDecorationLine: 'underline', fontSize: 13 }]}>Source: {source.publisher}</Text>
                </Pressable>
              ))}
              {(coaching.context_sources||[]).map(source=><Button key={source.source_id} title="See earlier evidence" secondary onPress={()=>run(async()=>{
                const record=await request('/family/source',{record_id:source.source_id,revision:source.revision});
                if(presentation.current?.cards.some(card=>card.display_id===coaching.display_id))
                  setEarlierEvidence({displayId:coaching.display_id,text:record.text});
              })}/>)}
              {earlierEvidence?.displayId===coaching.display_id?<Text style={styles.caption}>{earlierEvidence.text}</Text>:null}
             </View>
            </View>
          )) : <View style={styles.panel}>
            <Text style={styles.heading}>{coachStatus.pending || coachStatus.decision === 'DEFER' ? 'Following the conversation' : 'Space to think'}</Text>
            <Text style={styles.copy}>{coachingStatusCopy[session.coach_mode] || coachingStatusCopy[coachStatus.reason_codes?.[0]] ||
              'Keep talking. A new hint will appear when it can help.'}</Text>
          </View>}

          <Button title={transcriptOpen ? 'Hide conversation' : 'View conversation'} secondary disabled={busy}
            onPress={() => { setTranscriptOpen(!transcriptOpen); setEditing(null); }} />
          {transcriptOpen && <>
          <Text style={styles.heading}>Conversation</Text>
          {editing ? <View style={styles.panel}>
            <TextInput accessibilityLabel="Corrected transcript" style={styles.input} value={editing.text} multiline
              maxLength={1000} onChangeText={(text) => setEditing({ ...editing, text })} />
            <View style={styles.row}>
              <Button title="Apply correction" disabled={busy || paused || !editing.text.trim()} onPress={() => run(async () => {
                present(await request('/correct', { session_id: session.session_id, turn_id: editing.id,
                  transcript_version: editing.transcript_version, text: editing.text, speaker: editing.speaker }));
                setEditing(null);
              })} />
              <Button title="Cancel" secondary disabled={busy} onPress={() => setEditing(null)} />
            </View>
          </View> : null}
          {turns.slice().reverse().map((turn) => (
            <View style={styles.panel} key={turn.id}>
              <Text style={styles.eyebrow}>{turn.speaker_id || 'Listening'}{roles[turn.speaker] ? ` · ${roles[turn.speaker]}` : ''}</Text>
              <Text style={styles.copy}>{turn.text}</Text>
              {__DEV__ ? <Text selectable style={styles.caption}>{turn.transcript_status} · revision {turn.transcript_version} · {turn.start_ms}–{turn.end_ms} ms</Text> : turn.transcript_status === 'PARTIAL' ? <Text style={styles.caption}>Transcribing…</Text> : null}
              <Button title="Correct turn" secondary disabled={busy || paused || !!listening} onPress={() => setEditing(turn)} />
            </View>
          ))}
          </>}
          {__DEV__ ? <Diagnostics data={diagnostics} busy={busy} styles={styles}
            onRefresh={() => run(async () => setDiagnostics(await request('/diagnostics', { session_id: session.session_id })))} /> : null}
        </>}

        {phase === 'ended' && <>
          <Text style={styles.title}>Session ended</Text>
          <Text style={styles.copy}>{familySettings?.context?'The microphone is off. Your transcript is saved in family history.':'The microphone is off. Session transcripts have been cleared.'}</Text>
          <View style={styles.panel}>
            <Text style={styles.heading}>Development measurements</Text>
            <Text selectable style={styles.copy}>{Object.entries(decisions).map(([decision, count]) => `${decision}: ${count}`).join(' · ') || 'No completed turns'}</Text>
            {samples.map((sample, index) => <Text key={index} selectable style={styles.caption}>
              Card {index + 1}: render callback observed. Speech-to-screen latency is not measured.
            </Text>)}
            <Text style={styles.caption}>Frame timings are rehearsal estimates. The audio detector and device layout can affect them.</Text>
          </View>
          <Button title="Done" disabled={busy} onPress={() => run(async () => {
            await request('/control', { session_id: session.session_id, action: 'discard' });
            reset();
          })} />
        </>}
      </ScrollView>
    </SafeAreaView>
  );
}

export default function App() {
  const familyEnabled=process.env.EXPO_PUBLIC_AGORA_FAMILY_CONTEXT!=='0';
  const [familySettings,setFamilySettings]=useState(null),[libraryOpen,setLibraryOpen]=useState(familyEnabled);
  return <SafeAreaProvider><SafeAreaView style={{flex:1}}>{libraryOpen?<FamilyLibrary request={request} onConversation={settings=>{setFamilySettings(settings);setLibraryOpen(false);}}/>:<Experiment familySettings={familySettings} onLibrary={familyEnabled?()=>setLibraryOpen(true):undefined}/>}</SafeAreaView></SafeAreaProvider>;
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: '#faf8f1' },
  page: { padding: 22, paddingBottom: 40, gap: 14 },
  brand: { fontSize: 18, fontWeight: '700', color: '#2b4b3b' },
  eyebrow: { fontSize: 11, color: '#526458', fontWeight: '700', letterSpacing: 1.1 },
  title: { fontSize: 30, fontWeight: '700', color: '#172a21' },
  heading: { fontSize: 17, fontWeight: '600', color: '#172a21' },
  copy: { fontSize: 16, lineHeight: 23, color: '#304139' },
  caption: { fontSize: 13, lineHeight: 18, color: '#526458' },
  status: { fontSize: 14, color: '#2b4b3b', fontWeight: '600' },
  row: { flexDirection: 'row', flexWrap: 'wrap', gap: 10 },
  button: { minHeight: 44, justifyContent: 'center', backgroundColor: '#2c4d3a', padding: 12, borderRadius: 9 },
  buttonText: { color: 'white', fontWeight: '600', fontSize: 15 },
  secondary: { backgroundColor: '#e8eee6' },
  secondaryText: { color: '#253f31' },
  dim: { opacity: 0.55 },
  panel: { padding: 14, backgroundColor: '#fffdf9', borderWidth: 1, borderColor: '#e3e6dc', borderRadius: 10, gap: 9 },
  card: { padding: 16, backgroundColor: '#e5eee4', borderRadius: 10, gap: 12 },
  option: { gap: 4 },
  input: { color: '#172a21', fontSize: 16, minHeight: 55 },
  error: { color: '#873025', backgroundColor: '#f9e8e1', padding: 10, borderRadius: 8 },
});
