# Voice service

Local speech for the website. No key, no cost, no network after setup.

- Speech to text: Whisper medium (q5_0, MIT) with whisper.cpp, through `voice_learn/app/asr.py`
- Text to speech: Kokoro-82M int8 (Apache-2.0) with `sherpa-onnx`

## Set up (from the repository root)

```bash
brew install whisper-cpp    # on Linux, build ggml-org/whisper.cpp
uv venv --python 3.11 voice_service/.venv
uv pip install --python voice_service/.venv/bin/python -r voice_service/requirements.txt
```

Put the models in `voice_service/models/` (or set `VOICE_MODELS_DIR`):

- `whisper/ggml-medium-q5_0.bin` (about 514 MB) from huggingface.co/ggerganov/whisper.cpp
- `kokoro/kokoro-int8-en-v0_19/`, unpacked from `kokoro-int8-en-v0_19.tar.bz2` in the `tts-models`
  release of github.com/k2-fsa/sherpa-onnx

## Run

```bash
voice_service/.venv/bin/python voice_service/server.py
```

The website reads `BUDDY_VOICE_URL` (default `http://127.0.0.1:8300`). Without the service, chat and the
sample teach-back still work by typing.

## Open points

- English only; Hinglish needs a multilingual Whisper model.
- Not in Docker Compose yet, and not timed on Linux.
- `sherpa-onnx` 1.13.8 includes espeak-ng (GPL). The team asks for permissive licences: decide before
  submission. Version 2.x removed espeak-ng, and this Kokoro model then produces no audio.
