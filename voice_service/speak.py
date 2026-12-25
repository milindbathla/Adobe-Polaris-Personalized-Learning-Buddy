"""Local text-to-speech with Kokoro-82M (int8), run by sherpa-onnx. No network needed.

    python speak.py "Hello there" out.wav
"""
import os
import sys
import wave
from functools import lru_cache
from pathlib import Path

import numpy as np
import sherpa_onnx

MODELS = Path(os.environ.get("VOICE_MODELS_DIR") or Path(__file__).resolve().parent / "models")
MODEL = MODELS / "kokoro" / "kokoro-int8-en-v0_19"


@lru_cache(maxsize=1)
def _tts() -> sherpa_onnx.OfflineTts:
    """Load the model once; loading is the slow part."""
    kokoro = sherpa_onnx.OfflineTtsKokoroModelConfig(
        model=str(MODEL / "model.int8.onnx"),
        voices=str(MODEL / "voices.bin"),
        tokens=str(MODEL / "tokens.txt"),
        data_dir=str(MODEL / "espeak-ng-data"),
    )
    return sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(
        model=sherpa_onnx.OfflineTtsModelConfig(kokoro=kokoro, num_threads=4)))


def speak(text: str, out_path: str | Path, voice: int = 0) -> Path:
    """Write `text` as a 16-bit mono WAV file and return its path."""
    if not text.strip():
        raise ValueError("Nothing to say")
    audio = _tts().generate(text, sid=voice, speed=1.0)
    if len(audio.samples) == 0:
        raise RuntimeError("Kokoro produced no audio")
    pcm = (np.clip(np.asarray(audio.samples), -1, 1) * 32767).astype(np.int16)
    out = Path(out_path)
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(audio.sample_rate)
        w.writeframes(pcm.tobytes())
    return out


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit('usage: speak.py "text" out.wav')
    print(speak(sys.argv[1], sys.argv[2]))
