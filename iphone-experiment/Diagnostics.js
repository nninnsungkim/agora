import React, { useState } from 'react';
import { Pressable, Text, View } from 'react-native';

export default function Diagnostics({ data, onRefresh, busy, styles }) {
  const [expanded, setExpanded] = useState(false);
  const timeline = expanded && data ? [
    ...data.events.slice(-20).map(event => ({ at: event.received_at_ms, kind: event.event_type, text: event.text })),
    ...(data.decision_timeline || []).map(decision => ({ at: decision.decided_at_ms,
      kind: decision.decision, text: [decision.reason_codes.join(', '), decision.message].filter(Boolean).join('\n') })),
    ...data.presentation_events.slice(-20).map(event => ({ at: event.at_ms, kind: event.action, text: event.reason })),
  ].sort((a, b) => (a.at ?? Infinity) - (b.at ?? Infinity)).slice(-36) : [];
  return (
    <View style={styles.panel}>
      <Pressable accessibilityRole="button" accessibilityState={{ expanded }} onPress={() => setExpanded(!expanded)}>
        <Text style={styles.heading}>{expanded ? 'Hide' : 'Show'} development diagnostics</Text>
      </Pressable>
      {expanded && data ? <>
        <Text selectable style={styles.caption}>{data.schema_version} · State v{data.state_version}</Text>
        <Text selectable style={styles.caption}>Session {data.session_id}</Text>
        <Text style={styles.caption}>{data.input_kind} · {data.stt_mode} · {data.coach_mode}</Text>
        <Pressable accessibilityRole="button" disabled={busy} onPress={onRefresh}>
          <Text style={styles.heading}>Refresh recorded state</Text>
        </Pressable>
        <Text style={styles.heading}>Recorded context</Text>
        <Text style={styles.caption}>Question detection currently uses punctuation. Semantic question and hypothesis relationships are still under development.</Text>
        <Text selectable style={styles.caption}>{JSON.stringify(data.context, null, 2)}</Text>
        <Text style={styles.heading}>Decision and source evidence</Text>
        <Text selectable style={styles.caption}>{JSON.stringify(data.last_decision, null, 2)}</Text>
        <Text style={styles.heading}>Transcript and coaching timeline</Text>
        {timeline.map((entry, index) => (
          <Text key={index} selectable style={styles.caption}>
            {entry.at != null ? `${entry.at} ms` : 'Time unavailable'} · {entry.kind}
            {entry.text ? `\n${entry.text}` : ''}
          </Text>
        ))}
        <Text style={styles.heading}>Audio processing and retention</Text>
        <Text selectable style={styles.caption}>{JSON.stringify(data.speakers, null, 2)}</Text>
        <Text selectable style={styles.caption}>{JSON.stringify({ providers: data.speech_providers, operations: data.audio_operations, retention: data.retention }, null, 2)}</Text>
        <Text style={styles.caption}>Buffer clearing is an application action. Physical memory erasure has not been verified.</Text>
      </> : null}
    </View>
  );
}
