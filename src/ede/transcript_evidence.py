"""Transcript eligibility, distinct from calibrated accuracy or speaker identity."""
from math import isfinite
import re


WORD = re.compile(r"[\w]+(?:['’][\w]+)*")


def transcript_evidence(turn, *, soniox_trial=False):
    """The native-score policy is opt-in for Soniox development sessions.

    Adult and consented family sessions use the same conservative thresholds.
    These are not calibrated WER estimates, including for children's voices.
    Missing scores never become fabricated turn/speaker confidence.
    """
    def result(eligible, reason, **details):
        return dict(eligible=eligible, reason=reason, **details)

    if not turn or turn.get('transcript_status') not in ('FINAL', 'CORRECTED'):
        return result(False, 'SEGMENT_NOT_FINAL')
    score = turn.get('asr_confidence')
    if score is not None:
        valid = type(score) in (int, float) and isfinite(score) and .45 <= score <= 1
        return result(valid, 'EXISTING_ASR_SCORE' if valid else 'UNCERTAIN_TRANSCRIPT')
    if turn.get('input_kind') != 'ADULT_AUDIO':
        return result(True, 'TEXT_INPUT')
    if turn.get('source') == 'PARENT_CORRECTED_TRANSCRIPT' and turn['transcript_status'] == 'CORRECTED':
        return result(True, 'HUMAN_CORRECTED_TEXT')
    if not soniox_trial or turn.get('source') != 'SONIOX_STT_RT_V6':
        return result(False, 'UNMEASURED_TRANSCRIPT')
    words = turn.get('word_timings') or []
    expected = WORD.findall(turn.get('text', ''))
    if not expected or [w.get('text') for w in words] != expected:
        return result(False, 'NATIVE_WORD_COVERAGE_MISSING')
    scores = [w.get('confidence') for w in words]
    if any(type(c) not in (int, float) or not isfinite(c) or not 0 <= c <= 1 for c in scores):
        return result(False, 'NATIVE_CONFIDENCE_MISSING')
    minimum, mean = min(scores), sum(scores) / len(scores)
    # Retain the engine's .45 low-evidence floor and require a stronger turn
    # average. Do not optimize these against a single founder recording.
    eligible = minimum >= .45 and mean >= .85
    return result(eligible, 'NATIVE_CONFIDENCE_TRIAL' if eligible else 'NATIVE_CONFIDENCE_BELOW_TRIAL_GATE',
                  confidence_kind='UNCALIBRATED_NATIVE_WORD_SCORES',
                  minimum=round(minimum, 4), mean=round(mean, 4))
