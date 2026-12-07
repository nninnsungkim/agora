"""Isolated fictional history for the Windows companion pilot."""
import json
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

from sqlalchemy import update

from .models import sessions
from .repository import ContextError, ref, stable


PILOT_FAMILY = 'fictional-companion-pilot'
PILOT_CHILD = 'fictional-maya'
FIXTURE_SOURCE = 'AUTHORED_COMPANION_PILOT'
BRIDGE_HISTORY = Path(__file__).resolve().parents[2] / 'evaluations' / 'family_context' / 'five_day_bridge.json'
MAP_EVIDENCE = 'But if they leave the hill off the map, how would I know which way to ride my bike?'
MAP_OPENING = 'Two maps show the same town. One leaves out the steep hills. Which map would you give someone riding a bike?'
MAP_TURNS = (
    ('PARENT', 'This map takes us past the library. Your bike route goes around the back instead.'),
    ('CHILD', 'Because the road past the library goes up forever. See, this one looks totally flat.'),
    ('PARENT', 'It has the roads right. Some maps show the hills and some just show the streets.'),
    ('CHILD', MAP_EVIDENCE),
    ('PARENT', 'Good question. Put the map in your bag. We can look again after practice.'),
)


class CompanionFixtureCompiler:
    mode = 'AUTHORED_FIXTURE_NOT_AI'

    def compile(self, packet):
        claims = []
        for source in packet['sources']:
            if source['data'].get('source') != FIXTURE_SOURCE or source['revision'] != 1:
                continue
            if source['text'] == MAP_EVIDENCE and source['data'].get('speaker') == 'CHILD':
                claims.append(self._claim(source, 'CHILD_LED_INQUIRY', MAP_OPENING, 'INFERRED'))
                claims.append(self._claim(source, 'INTEREST_TOPIC', 'Maps and planning a bike route', 'OBSERVED'))
        return dict(claims=claims, entities=[], links=[], supersedes=[])

    @staticmethod
    def _claim(source, kind, text, basis):
        return dict(subject_id=source['subject_id'], entity_id=None, kind=kind, text=text, basis=basis,
                    source_refs=[ref(source)], valid_from=source['occurred_at'], valid_to=None)


def _seed_session(repo, parent, slot, date, topic, turns, note=None):
    session_id = stable(PILOT_FAMILY, 'history', slot)
    try:
        session = repo.session(PILOT_FAMILY, session_id)
    except ContextError as error:
        if str(error) != 'SESSION_NOT_FOUND':
            raise
        repo.begin(PILOT_FAMILY, session_id, parent, PILOT_CHILD, topic)
    else:
        if session['status'] == 'ENDED':
            return False

    # Keep the historical session and its turns on the date they depict.
    started = datetime.combine(date, time(19), tzinfo=timezone.utc)
    with repo.transaction() as connection:
        connection.execute(update(sessions).where(sessions.c.family_id == PILOT_FAMILY,
            sessions.c.id == session_id).values(created_at=started.isoformat()))
    for index, (role, words) in enumerate(turns):
        turn_id = f'fixture-{index}'
        start_ms = index * 6000
        source = dict(turn_id=turn_id, transcript_status='FINAL', transcript_version=1,
                      speaker=role, speaker_id=role.lower(), role_source='MANUAL_INPUT',
                      text=words, start_ms=start_ms, end_ms=start_ms+3000,
                      input_kind='SYNTHETIC_TEXT', timing_source='SYNTHETIC', source=FIXTURE_SOURCE,
                      asr_confidence=None, speaker_confidence=None, overlap_ms=None, word_timings=[])
        repo.put_source(PILOT_FAMILY, external_key=f'{session_id}:{turn_id}', kind='TRANSCRIPT',
                        text_value=words, subject_id=PILOT_CHILD if role == 'CHILD' else parent,
                        occurred_at=(started+timedelta(milliseconds=start_ms)).isoformat(),
                        session_id=session_id, data=source)
    if note:
        repo.put_source(PILOT_FAMILY, external_key=f'companion-note:{slot}', kind='PARENT_NOTE',
                        text_value=note, subject_id=PILOT_CHILD, occurred_at=started.isoformat(),
                        data=dict(source=FIXTURE_SOURCE, basis='PARENT_REPORTED'))
    repo.checkpoint(PILOT_FAMILY, session_id, {}, status='ENDED')
    return True


def seed_companion_fixture(service):
    """Seed the reserved local demo once before serving, retaining later edits."""
    repo = service.repo
    if (service.family_id != PILOT_FAMILY or service.recording_test
            or service.vault or repo.engine.dialect.name != 'sqlite' or service.worker.thread is not None):
        raise ValueError('Fictional history requires the isolated companion pilot store.')
    status = repo.status(PILOT_FAMILY)
    if status['version'] and not status['consent']:
        return dict(child_id=None, seeded=False)
    scene = json.loads(BRIDGE_HISTORY.read_text(encoding='utf-8'))
    library = service.onboard(dict(context_consent_active=True, parent_name=scene['parent'],
                                   child_name=scene['child'], child_id=PILOT_CHILD))
    parent = stable(PILOT_FAMILY, 'owner')
    if {person['id'] for person in library['people']} != {PILOT_CHILD, parent}:
        raise ValueError('The companion pilot must use its reserved fictional family.')
    service.worker.compiler = CompanionFixtureCompiler()
    map_day = datetime.now(timezone.utc).date() - timedelta(days=1)
    bridge_start = map_day - timedelta(days=len(scene['days']))
    seeded = False
    for index, day in enumerate(scene['days']):
        date = bridge_start + timedelta(days=index)
        seeded |= _seed_session(repo, parent, f'bridge-{index}', date, scene['topic'],
                                day['turns'], note=day.get('parent_note'))
    seeded |= _seed_session(repo, parent, 'map', map_day, 'What can a bike map leave out?', MAP_TURNS)
    while service.worker.run_once():
        pass
    return dict(child_id=PILOT_CHILD, seeded=seeded)
