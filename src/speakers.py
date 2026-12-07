"""Session-only utterance speaker clustering. Scores are not probabilities."""

from array import array
from math import isfinite, sqrt


class SessionSpeakers:
    # Development thresholds, not calibrated for children or household audio.
    min_frames = 200
    match_distance = 0.30
    new_distance = 0.55
    min_margin = 0.08
    max_profiles = 16

    def __init__(self):
        self.profiles = {}
        self.last_match = None
        self.last_speaker = None
        self.attributions = []
        self.context_attributions = []

    def identify(self, values, frames):
        result = dict(speaker_id=None, speaker="OTHER", reason="INSUFFICIENT_SPEECH",
                      cosine_distance=None, margin=None)
        self.last_match = result
        if type(frames) is not int or frames < self.min_frames:
            return self.continuity(result)
        if not isinstance(values, list) or len(values) != 128 or any(
                type(v) not in (int, float) or not isfinite(v) for v in values):
            result["reason"] = "INVALID_OR_MISSING_EMBEDDING"
            return self.continuity(result)
        norm = sqrt(sum(v * v for v in values))
        if not isfinite(norm) or norm < 1e-8:
            result["reason"] = "INVALID_OR_MISSING_EMBEDDING"
            return self.continuity(result)
        vector = array('d', (v / norm for v in values))
        try:
            matches = sorted((max(0., min(2., 1 - sum(a*b for a, b in zip(vector, p["vector"])))), sid)
                             for sid, p in self.profiles.items() if p['vector'] is not None)
            distance, sid = matches[0] if matches else (None, None)
            margin = matches[1][0] - distance if len(matches) > 1 else None
            result.update(cosine_distance=distance, margin=margin)
            unprofiled = next((k for k,p in self.profiles.items() if p['vector'] is None), None)
            if (distance is None or distance >= self.new_distance) and (unprofiled or len(self.profiles) < self.max_profiles):
                sid = unprofiled or f"speaker-{len(self.profiles) + 1}"
                self.profiles[sid] = dict(vector=vector, role=self.profiles.get(sid, {}).get('role', 'OTHER'), frames=frames)
                vector = None
                result.update(speaker_id=sid, speaker=self.profiles[sid]['role'], reason="NEW_SPEAKER")
            else:
                confident = distance <= self.match_distance and (margin is None or margin >= self.min_margin)
                result.update(speaker_id=sid, speaker=self.profiles[sid]['role'],
                              reason="MATCHED" if confident else "BEST_AVAILABLE_MATCH")
            self.last_speaker = sid
            return result.copy()
        finally:
            if vector is not None:
                for i in range(len(vector)):
                    vector[i] = 0

    def validate_assignment(self, speaker_id, role):
        if speaker_id not in self.profiles or role not in ("PARENT", "CHILD", "OTHER", "UNKNOWN"):
            raise ValueError("Choose a detected speaker and Parent, Child, or Unknown.")

    def continuity(self, result):
        if self.last_speaker is None:
            self.last_speaker = 'speaker-1'
            self.profiles[self.last_speaker] = dict(vector=None, role='OTHER', frames=0)
        result.update(speaker_id=self.last_speaker, speaker=self.profiles[self.last_speaker]['role'],
                      reason='CONTINUITY_ESTIMATE_NO_USABLE_EMBEDDING')
        return result.copy()

    def record(self, turn_id, identity):
        self.attributions.append(dict(turn_id=turn_id, **identity))
        self.attributions = self.attributions[-80:]

    def assign(self, speaker_id, role):
        self.validate_assignment(speaker_id, role)
        self.profiles[speaker_id]["role"] = role

    def public(self):
        return dict(mode="VOSK_UTTERANCE_EMBEDDINGS", profiles=[dict(speaker_id=sid, role=p["role"],
                    voiced_frames=p["frames"]) for sid, p in self.profiles.items()], last_match=self.last_match,
                    recent_attributions=self.attributions,
                    context_attributions=self.context_attributions,
                    calibration="UNVALIDATED_DEVELOPMENT_THRESHOLDS", retention="SESSION_MEMORY",
                    segmentation="ASR_ENDPOINTS_ONLY", overlap_detection="NOT_IMPLEMENTED")

    def clear(self):
        for p in self.profiles.values():
            if p['vector'] is not None:
                for i in range(len(p["vector"])):
                    p["vector"][i] = 0
        self.profiles.clear()
        self.last_match = None
        self.last_speaker = None
        self.attributions.clear()
        self.context_attributions.clear()
