"""Evaluation-only, before-response preparation; no provider or product changes."""
from copy import deepcopy
from hashlib import sha256

from src.ede.contracts import reliable_turn
from src.session_preparation import (
    PREPARATION_PROMPT, LIMITS, INVESTIGATION_SCHEMA, PREPARATION_SCHEMA, material_from_output,
)
from .voice_model_probe import SOURCE_CONTEXT


def normalized_common_snapshot(base):
    """Give both arms the educator's actual setup, before any learner answer.

    This repairs an evaluation-only beach/lesson mismatch. It changes the
    common starting brief and title, never the recorded interaction evidence.
    """
    setup = next((turn for turn in base['session_evidence']
                  if turn['speaker'] == 'PARENT'
                  and 'case for living in florida' in turn['text'].casefold()
                  and reliable_turn(turn, soniox_trial=base['controls'].get(
                      'soniox_native_confidence_trial', False))), None)
    if setup is None:
        raise ValueError('An eligible recorded educator opening is required')
    later = [turn for turn in base['session_evidence'] if turn['speaker'] == 'CHILD'
             and turn['start_ms'] >= setup['end_ms']]
    if not later:
        raise ValueError('The setup must precede a recorded learner response')
    first_response = min(later, key=lambda turn: turn['start_ms'])
    title = 'Making a case for living in Florida'
    opening = setup['text']
    digest = sha256(opening.encode('utf-8')).hexdigest()
    brief = dict(schema_version='session.brief.v3', starter_id='SI_'+digest[:24],
                 content_revision=digest[:16], parent_request=opening, title=title,
                 opening=opening, parent_brief=None, origin='EVALUATION_AUTHENTIC_SETUP',
                 evidence_status='SETUP_NOT_CONVERSATION_EVIDENCE',
                 use='The recorded educator opening supplies the session setup. '
                     'It does not describe a learner answer or a required outcome. '
                     'Follow the actual interaction; optional preparation is not evidence.')
    normalized = deepcopy(base)
    normalized.update(session_brief=brief, active_topic=title)
    provenance = dict(old_brief=deepcopy(base.get('session_brief')), new_brief=deepcopy(brief),
                      old_active_topic=base['active_topic'], new_active_topic=title,
                      changed_fields=['session_brief', 'active_topic'],
                      source_turn_id=setup['turn_id'], opening_quote=opening,
                      preparation_cutoff_ms=setup['end_ms'],
                      first_later_learner_start_ms=first_response['start_ms'],
                      setup_not_new_conversation_evidence=True)
    return normalized, provenance


def build_preparation_input(normalized):
    """Whitelist setup and the same past records; never include current turns."""
    brief = normalized.get('session_brief') or {}
    if brief.get('origin') != 'EVALUATION_AUTHENTIC_SETUP':
        raise ValueError('Normalize the common educator setup first')
    keys = ('schema_version', 'parent_request', 'title', 'opening', 'parent_brief',
            'origin', 'evidence_status', 'use')
    return dict(state_version=0,
                session_brief={key: deepcopy(brief[key]) for key in keys},
                historical_evidence=deepcopy(normalized['historical_evidence']),
                family_context=deepcopy(normalized['family_context']),
                evaluation_context=SOURCE_CONTEXT)


