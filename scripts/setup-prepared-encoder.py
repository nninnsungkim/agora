"""Download the pinned CPU encoder once. A live session never fetches model files."""

from hashlib import sha256
from pathlib import Path
from shutil import copyfileobj
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

REVISION = "e8f8c211226b894fcb81acc59f3b34ba3efd5f42"
ROOT = (
    "https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2/resolve/" + REVISION
)
FILES = {
    "tokenizer.json": "2c3387be76557bd40970cec13153b3bbf80407865484b209e655e5e4729076b8",
    "onnx/model_quint8_avx2.onnx": "98a01d88b7de996cdea58c32ca71208c09968d143798814b2ea09d3439dc334f",
}


def digest(path):
    value = sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


if __name__ == "__main__":
    folder = Path(__file__).resolve().parents[1] / ".local" / "prepared-meaning-encoder"
    folder.mkdir(parents=True, exist_ok=True)
    for remote, expected in FILES.items():
        destination = folder / Path(remote).name
        if destination.is_file() and digest(destination) == expected:
            continue
        with NamedTemporaryFile(dir=folder, delete=False) as out:
            temporary = Path(out.name)
        try:
            with urlopen(ROOT + "/" + remote, timeout=60) as response, temporary.open("wb") as out:
                copyfileobj(response, out)
            if digest(temporary) != expected:
                raise ValueError("Prepared encoder download failed its checksum")
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)
