"""Explicit download of the English MIT model and speaker assets; never opens a microphone."""
from hashlib import sha256
import json
from pathlib import Path
from moonshine_voice import ModelArch
from moonshine_voice.download import download_model_from_info, find_model_info, get_diarization_model

root = Path(__file__).resolve().parents[1] / '.local' / 'moonshine-models'
root.mkdir(parents=True, exist_ok=True)
model, arch = download_model_from_info(find_model_info('en', ModelArch.MEDIUM_STREAMING),
                                     cache_root=root, include_word_timestamps=True)
speakers = get_diarization_model(cache_root=root)
files = {}
for directory in (Path(model), Path(speakers)):
    for path in directory.iterdir():
        if path.is_file() and not path.name.endswith('.lock'):
            files[str(path.relative_to(root))] = sha256(path.read_bytes()).hexdigest()
manifest = dict(package='moonshine-voice', version='0.1.6', language='en',
                architecture=int(arch), model_path=str(model), speaker_path=str(speakers), sha256=files)
(root / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
print('Moonshine Medium Streaming and speaker assets ready. No audio captured.')
