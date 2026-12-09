# Optional local ASR: sources and commercial-use conditions

## Current live comparison — November 11, 2026

The Windows comparison uses `moonshine-voice==0.1.6` and Moonshine Medium Streaming English (`quantized_26_11_02`). The [Moonshine project](https://github.com/moonshine-ai/moonshine) publishes its runtime and English models under MIT; preserve the corresponding notices when distributing them. The optional speaker assets are different: Moonshine's [diarization documentation](https://github.com/moonshine-ai/moonshine/blob/main/docs/diarization-models.md) identifies pyannote community-1 segmentation and embedding models. The [original model card](https://huggingface.co/pyannote/speaker-diarization-community-1) specifies **CC BY 4.0**. Credit pyannote, link its source and [license](https://creativecommons.org/licenses/by/4.0/), and identify the Moonshine-distributed conversion. Both license families permit commercial use; the speaker assets are not MIT merely because the runtime is MIT.

Assets come from the SDK's published download manifest. Its downloader checks publisher sizes/CRC32C; `.local/moonshine-models/manifest.json` pins the installed artifacts with SHA256. This detects subsequent local changes, not an independently signed supply-chain guarantee. The optional environment and model cache remain outside version control. Inference loads installed assets only; runtime microphone capture does not trigger model downloads. This is not a completed dependency vulnerability audit or an accuracy certification. See [live comparison](38_Live_Transcription_Comparison.md).

## Historical local benchmark dependencies

This is a source and attribution record, not a completed legal/security audit. Core evaluation tools do not require these optional dependencies. The isolated environment is `.local/asr-open-source`; model weights are `.local/asr-models`.

| Component | Publisher source | License / distribution action |
|---|---|---|
| faster-whisper | [SYSTRAN](https://github.com/SYSTRAN/faster-whisper) | MIT; preserve notice |
| CTranslate2 | [OpenNMT](https://github.com/OpenNMT/CTranslate2) | MIT; preserve notice |
| Whisper large-v3 weights | [Original model card](https://huggingface.co/openai/whisper-large-v3), [SYSTRAN conversion](https://huggingface.co/Systran/faster-whisper-large-v3) | Current source card lists Apache-2.0, conversion card lists MIT. Both permit commercial use; retain both source/conversion notices and recheck the exact distributed artifacts at release |
| Whisper large-v3-turbo INT8 weights | [OpenAI source](https://huggingface.co/openai/whisper-large-v3-turbo), [Zoont conversion](https://huggingface.co/Zoont/faster-whisper-large-v3-turbo-int8-ct2) | Both cards list MIT; preserve notices. This is a community conversion, not an OpenAI-hosted inference service |
| Sherpa ONNX runtime | [k2-fsa](https://github.com/k2-fsa/sherpa-onnx/blob/master/LICENSE) | Apache-2.0; preserve license/required notices |
| Parakeet TDT 0.6B v3 weights | [NVIDIA model card](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3), [maintainer's ONNX conversion](https://huggingface.co/csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8) | CC BY 4.0 permits commercial use; credit NVIDIA, link license/source, indicate int8/ONNX conversion, and avoid implying endorsement |
| Benchmark audio and transcripts | [AMI Corpus](https://groups.inf.ed.ac.uk/ami/corpus/) | AMI Consortium / University of Edinburgh, CC BY 4.0. Fixed excerpts, PCM16/WAV reconstruction; not product recordings |

Pinned conversions:

- `Systran/faster-whisper-large-v3` at `edaa852ec7e145841d8ffdb056a99866b5f0a478`.
- `Zoont/faster-whisper-large-v3-turbo-int8-ct2` at `846f74797293e5f605d509a6ab5395a1f2f2874e`.
- `csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8` at `ed5d745623472f97cfc2e6c2916ee248798fc5a8`.

`scripts/setup-open-asr.py` downloads fixed model-data filenames, checks publisher LFS SHA256 or Git blob hashes, and writes `MODEL_PROVENANCE.json`. It does not execute remote model Python or load model pickle files. The runtime loads local weights only and makes no transcription-network calls. Package wheels and transitive dependencies still require routine vulnerability/license review before distribution; open source alone does not establish security.

The full weight and data provenance is retained in actual benchmark reports. Raw public benchmark WAVs are temporary. Clearing owned buffers and unlinking temporary files is not a claim of forensic erasure of native/OS/OneDrive copies. Family/child audio remains outside this experiment.
