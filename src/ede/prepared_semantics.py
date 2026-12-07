"""Optional CPU retrieval for prepared questions. No downloads or network calls during a session."""

import os
import re
from functools import lru_cache
from itertools import product
from pathlib import Path


class Encoder:
    def __init__(self, folder):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=96)
        self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id("<pad>"), pad_token="<pad>")
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        self.session = ort.InferenceSession(
            str(folder / "model_quint8_avx2.onnx"), sess_options=options, providers=["CPUExecutionProvider"]
        )

    def encode(self, texts):
        import numpy as np

        result = []
        for i in range(0, len(texts), 24):
            encoded = self.tokenizer.encode_batch(texts[i : i + 24])
            ids = np.array([item.ids for item in encoded], dtype=np.int64)
            mask = np.array([item.attention_mask for item in encoded], dtype=np.int64)
            (states,) = self.session.run(
                None, dict(input_ids=ids, attention_mask=mask, token_type_ids=np.zeros_like(ids))
            )
            means = (states * mask[:, :, None]).sum(1) / mask.sum(1)[:, None]
            result.append(means / np.linalg.norm(means, axis=1, keepdims=True))
        return np.concatenate(result)


@lru_cache(maxsize=1)
def _load(folder):
    return Encoder(Path(folder))


def configured():
    from importlib.util import find_spec

    folder = Path(
        os.environ.get("EDE_PREPARED_ENCODER_DIR")
        or Path(__file__).resolve().parents[2] / ".local" / "prepared-meaning-encoder"
    )
    if not all(
        (folder / filename).is_file() for filename in ("tokenizer.json", "model_quint8_avx2.onnx")
    ) or any(find_spec(module) is None for module in ("numpy", "onnxruntime", "tokenizers")):
        return None
    return folder


# Semantic similarity can be high for reversed speaker roles. Allow only a
# prospective test, counterfactual, or method the parent could offer without
# attributing an unobserved action to their child.
_FUTURE = re.compile(
    r"^(?:how (?:could|would|might|can)|what (?:could you|might change|would happen)|"
    r"(?:imagine|suppose|if)\b)|^(?:만약|어떻게.{0,20}(?:확인|비교|시험|알아))",
    re.I,
)
_REPORT = re.compile(
    r"\b(?:wants? to|hopes? to|tries to|told|says?|quoted?|asked|"
    r"depends on|without|however|because)\b|(?:라고|라면서|대신|따라|지만)",
    re.I,
)


def eligible_speech(text):
    from .prepared_cards import _REVISION, _UNCERTAIN, _WITHDRAWAL

    return (
        not any(c in text for c in '?"“”？')
        and not _REPORT.search(text)
        and not any(p.search(text) for p in (_UNCERTAIN, _WITHDRAWAL, _REVISION))
    )


def possible_order_conflict(observed, premise):
    from .prepared_cards import _FILLER, _tokens

    def content(text):
        return [t for t in _tokens(text) if t not in _FILLER and len(t) > 1]

    left, right = content(observed), content(premise)
    common = set(left) & set(right)
    if len(common) < 2:
        return False
    # Same actors and same relation can score nearly identically in reverse.
    # With different syntax or additional premises, require independent evidence.
    return any(
        (left.index(a) < left.index(b)) != (right.index(a) < right.index(b))
        for a in common
        for b in common
        if a != b and left.count(a) == right.count(a) == 1 and left.count(b) == right.count(b) == 1
    )


class PreparedIndex:
    def __init__(self, encoder, options):
        self.encoder = encoder
        self.rows, self.lines = [], []
        for item in options:
            for branch in item.get("possibilities", ()):
                start = len(self.lines)
                self.lines.extend(" ".join(variant) for variant in product(*branch["units"]))
                self.rows.append((item["id"], branch, start, len(self.lines)))
        self.matrix = encoder.encode(self.lines)

    def match(self, text, available, earlier):
        import numpy as np

        from .prepared_cards import _literal_phrase, cue_words

        if not eligible_speech(text):
            return None
        candidate_ids = {o["id"]: o for o in available}
        if not candidate_ids:
            return None
        try:
            scores = self.matrix @ self.encoder.encode([text])[0]
        except Exception:
            return None
        ranked = []
        for identifier, branch, start, end in self.rows:
            if identifier in candidate_ids:
                best = start + int(np.argmax(scores[start:end]))
                ranked.append((float(scores[best]), best, identifier, branch))
        ranked.sort(key=lambda r: r[0], reverse=True)
        if not ranked:
            return None
        score, best, identifier, branch = ranked[0]
        if (
            score < 0.72
            or len(ranked) > 1
            and score - ranked[1][0] < 0.05
            or not _FUTURE.search(branch["question"])
            or possible_order_conflict(text, self.lines[best])
            or any(_literal_phrase(e, cue_words(p)) for p in branch["already"] for e in earlier)
        ):
            return None
        return {**candidate_ids[identifier], "move": branch["question"], "kind": branch.get("kind", "ELICIT")}


def prepare(folder, options):
    try:
        encoder = _load(str(folder))
        return PreparedIndex(encoder, options)
    except Exception:
        # Native runtime or model unavailable. The normal model path remains usable.
        return None
