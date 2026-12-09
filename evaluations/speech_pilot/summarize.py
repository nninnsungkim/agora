"""Summarize saved real responses without additional model calls."""
from html import escape
import json

from evaluations.speech_pilot.prepare import REPORT
from evaluations.speech_pilot.run import comparable_text, save
from src.voice_benchmark import word_errors


def main():
    manifest = json.loads((REPORT/'manifest.json').read_text())
    records = []
    sections = []
    for fixture in manifest['fixtures']:
        cells = []
        for provider in ('soniox', 'xai'):
            path = REPORT/(fixture['id']+'-'+provider+'.json')
            if not path.exists():
                cells.append('<div>Not run</div>')
                continue
            row = json.loads(path.read_text())
            metrics = row.get('metrics', {})
            score = metrics.get('reference_text_errors', {})
            comparable = word_errors(comparable_text(fixture['reference']), comparable_text(row.get('result',{}).get('text','')))
            record = dict(fixture=fixture['id'], provider=provider, status=row['status'],
                dataset=fixture['dataset'], age=fixture.get('age'), audio_seconds=fixture['duration'],
                reference_kind=fixture['reference_kind'], reference_error_rate=score.get('wer'),
                reference_words=score.get('reference_words'), errors=score.get('errors'),
                comparable_text_errors=comparable,
                substitutions=score.get('substitutions'), deletions=score.get('deletions'), insertions=score.get('insertions'),
                first_text_ms=metrics.get('first_text_ms'), final_word_delay=metrics.get('final_word_delay'),
                speaker_diagnostic=metrics.get('speaker_diagnostic'),
                predicted_speakers=metrics.get('predicted_speaker_count'))
            records.append(record)
            if row['status'] != 'COMPLETE':
                cells.append('<div><h3>'+provider+'</h3><p>Failed: '+escape(str(row.get('error_code')))+'</p></div>')
                continue
            edits = metrics['edits']
            snippets = []
            for edit in edits:
                text = edit['hypothesis'] if edit['hypothesis'] is not None else '['+edit['reference']+']'
                snippets.append('<span class="'+edit['operation']+'">'+escape(text)+'</span>')
            paragraphs = []
            previous = object()
            for word in row['result']['words']:
                speaker = word.get('speaker')
                if speaker != previous:
                    paragraphs.append(f'<br><b>{word["start"]:.2f}s · Speaker {escape(str(speaker))}</b> ')
                    previous = speaker
                paragraphs.append(escape(word['text'])+' ')
            delay = metrics['final_word_delay']['median_ms']
            cells.append(f'<div><h3>{provider}</h3><p><b>{score["wer"]:.1%}</b> reference-text errors '
                f'({score["errors"]}/{score["reference_words"]}); common-normalized: <b>{comparable["wer"]:.1%}</b>; median final-word delay: '
                +(f'{delay/1000:.2f}s' if delay is not None else 'not measured')+'</p>'
                +'<p class="transcript">'+escape(row['result']['text'])+'</p>'
                +'<details><summary>Reference differences (not all are proven recognition errors)</summary><p>'
                +' '.join(snippets)+'</p></details><details><summary>Timed speaker word view</summary>'
                +''.join(paragraphs)+'</details></div>')
        sections.append('<section><h2>'+escape(fixture['id'])+'</h2><p>'
            +escape(fixture['reference_kind'])+'</p><details><summary>Reference and source</summary><p>'
            +escape(fixture['reference'])+'</p><p>'+escape(fixture['attribution'])+'</p><p>'
            +escape('; '.join(fixture['limitations']))+'</p></details><div class="pair">'+''.join(cells)+'</div></section>')
    aggregates = []
    for provider in ('soniox','xai'):
        for group in ('child-reading','adult-reading','adult-meeting'):
            selected = [r for r in records if r['provider']==provider and r['status']=='COMPLETE' and
                ('adult-meeting' if r['dataset']=='AMI' else
                 'child-reading' if r['age']<18 else 'adult-reading')==group]
            count = sum(r['reference_words'] for r in selected)
            errors = sum(r['errors'] for r in selected)
            normalized_count = sum(r['comparable_text_errors']['reference_words'] for r in selected)
            normalized_errors = sum(r['comparable_text_errors']['errors'] for r in selected)
            aggregates.append(dict(provider=provider,group=group,streams=len(selected),
                reference_words=count,errors=errors,reference_error_rate=errors/count if count else None,
                comparable_reference_words=normalized_count,comparable_errors=normalized_errors,
                comparable_reference_error_rate=normalized_errors/normalized_count if normalized_count else None,
                independently_verified_child_wer=False))
    budget=json.loads((REPORT/'budget.json').read_text())
    actual_seconds=sum(r['audio_seconds'] for r in budget['attempts'])
    estimate=sum(r['audio_seconds']/3600*(.12 if r['provider']=='soniox' else .20) for r in budget['attempts'])
    summary=dict(records=records,aggregates=aggregates,audio_transmission_seconds=actual_seconds,
        billed_rate_estimate_usd=estimate,invoice_verified=False,attempts=len(budget['attempts']),
        reserved_cap_usd=budget['reserved_usd'],coaching_calls=0,private_family_audio=False,
        raw_audio_deleted=(REPORT/'audio-cleanup.json').exists(),independent_human_ratings=0,
        secondary_scoring='Post-run common normalization: exclude standalone um/uh/erm/er and equate standalone digits 0–9 with words. All native text and strict scores retained.',
        limitations=['Reading targets are not independently verified verbatim transcripts',
            'Three Mandarin-L1 children; not representative of American family conversation',
            'Speaker matching measured only on adult AMI, conditional on recognized/time-matched words; not DER',
            'One run per condition; no reliable population p95',
            'Microphone, browser transport, rendering, noise suppression and coaching not tested',
            'xAI missing retention header uses founder-confirmed key-bound account evidence for this authorized public pilot only',
            'Soniox endpoint detection off prioritizes speaker context; no endpoint configuration sweep'])
    save(REPORT/'summary.json',summary)
    page='''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Little Agora · Real speech pilot</title><style>
body{font:16px/1.6 system-ui;margin:32px auto;padding:0 24px;max-width:1100px;color:#25332e;background:#f5f3ed}
h1,h2{line-height:1.2}.pair{display:grid;grid-template-columns:1fr 1fr;gap:24px}.pair>div{background:white;padding:22px;border-radius:12px}
section{margin:32px 0;padding-top:20px;border-top:1px solid #bac5bd}summary{cursor:pointer}details{margin:14px 0}.transcript{white-space:pre-wrap}
.substitution{background:#fff0b8}.deletion{background:#ffe1de}.insertion{background:#ddedff}
@media(max-width:700px){.pair{grid-template-columns:1fr}}</style>
<h1>Real speech pilot · November 12, 2026</h1><p>Actual Soniox v6 and xAI streaming responses. Identical PCM, normal speaking speed, separate serial runs. No microphone or coaching.</p>
<p><b>Reading-reference differences are not independently verified child WER.</b> The child recordings are Mandarin-L1 readers aged 7, 9 and 11. The meeting is adult speech. No claim of perfect transcription, family speaker accuracy or educational benefit.</p>
<p>Yellow: substitution; red brackets: omitted reference words; blue: extra output words. Reference spelling/reading mistakes can also cause differences.</p>
<p>Common-normalized scoring excludes standalone um/uh/erm/er and equates digits 0–9 with their word forms, equally for both providers. This is an additional offline analysis, not a change to the recordings or native transcripts.</p>'''
    (REPORT/'review.html').write_text(page+''.join(sections)+'</html>',encoding='utf-8')
    print(json.dumps(dict(attempts=summary['attempts'],aggregates=aggregates,estimated_usd=estimate)))


if __name__ == '__main__': main()
