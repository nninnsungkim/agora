"""One session-local speculative request. A draft has no authority to issue guidance."""
from hashlib import sha256
from concurrent.futures import CancelledError
import json
from threading import Lock
from .usage_cost import measure_session

_NOT_SENT = object()


def request_key(packet, options):
    # Interim word events increment this counter even if all model-visible words agree.
    material = [{k: v for k, v in packet.items()
                 if k not in ('state_version', 'provisional_draft_only_turn_id')}, options]
    return sha256(json.dumps(material, sort_keys=True, ensure_ascii=False).encode()).digest()


class PartialDraft:
    def __init__(self):
        self.lock = Lock()
        self.entry = None
        self.last_turn = None
        self.busy = False
        self.started = self.reused = self.mismatched = 0

    def stage(self, turn, pool, provider, packet, *, still_allowed, billing_session=None, **options):
        def run():
            if not still_allowed():
                return _NOT_SENT
            with measure_session(billing_session):
                return provider.request(packet, **options)

        def finished(_future):
            with self.lock:
                self.busy = False

        with self.lock:
            if self.last_turn == turn or self.busy:
                return False
            self.last_turn = turn
            future = pool.submit(run)
            word_hash = sha256(packet['session_evidence'][-1]['text'].encode()).digest()
            self.entry = (turn, request_key(packet, options), future, word_hash)
            self.busy = True
            self.started += 1
        future.add_done_callback(finished)
        return True

    def matches_final_words(self, turn):
        if turn['transcript_status'] != 'FINAL':
            return False
        with self.lock:
            return bool(self.entry and self.entry[0] == (turn['turn_id'], turn['speaker_id'])
                        and self.entry[3] == sha256(turn['text'].encode()).digest())

    def for_final(self, turn, provider, still_allowed):
        def request(packet, **options):
            with self.lock:
                entry = self.entry
                if entry and entry[0] == turn:
                    self.entry = None
                    matches = entry[1] == request_key(packet, options)
                    if not matches:
                        self.mismatched += 1
                else:
                    entry = None
            if entry and matches:
                try:
                    reply = entry[2].result()
                except CancelledError:
                    reply = _NOT_SENT
                if reply is not _NOT_SENT:
                    with self.lock:
                        self.reused += 1
                    return reply
            if not still_allowed():
                return {'card': None}
            return provider.request(packet, **options)
        return request

    def discard(self, turn_id=None):
        future = None
        with self.lock:
            if self.entry and (turn_id is None or self.entry[0][0] == turn_id):
                future = self.entry[2]
                self.entry = None
        if future:
            future.cancel()
