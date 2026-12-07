"""Identity and reliability of source evidence used across family sessions."""
from ..ede.contracts import reliable_turn

NATIVE_POLICY = 'SONIOX_NATIVE_WORD_SCORES_V1'


def distinct_source_refs(references):
    """Keep the first position and latest metadata for each source revision."""
    return list({(ref['source_id'], ref['revision']): ref for ref in references}.values())


def reliable_source(source):
    data = source.get('data', {})
    if data.get('asr_quality') == 'UNMEASURED':
        return False
    if source['kind'] != 'TRANSCRIPT':
        return True
    # This marker is written by ContextRehearsal, never accepted from an event.
    # Re-run the existing word coverage/score/role checks against the saved words.
    return reliable_turn(dict(data,text=source['text']), soniox_trial=data.get('evidence_policy') == NATIVE_POLICY)
