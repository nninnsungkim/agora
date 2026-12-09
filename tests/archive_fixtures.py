"""Guards for archived research inputs omitted from source-only distributions."""
from pathlib import Path
from unittest import skipUnless


ROOT = Path(__file__).resolve().parents[1]


def requires_archive(*paths):
    missing = []
    for path in paths:
        try:
            (ROOT / path).lstat()
        except FileNotFoundError:
            missing.append(str(path))
    return skipUnless(not missing, 'Optional archived fixture missing: ' + ', '.join(missing))
