"""Local voice service for the website: text to speech and speech to text, no network and no model fees.

    python voice_service/server.py            # http://127.0.0.1:8300

    GET  /health
    POST /speak        {"text": "..."}                 -> audio/wav
    POST /transcribe?terms=entropy,diffusion  (WAV)    -> {"text": "..."}

Speech to text is the team's voice_learn/app/asr.py (whisper.cpp); text to speech is speak.py (Kokoro).
Settings: VOICE_PORT, VOICE_MODELS_DIR, WHISPER_BIN, WHISPER_MODEL_PATH.
"""
import json
import os
import shutil
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "voice_learn"))

from speak import MODELS, speak  # noqa: E402

os.environ.setdefault("WHISPER_BIN", shutil.which("whisper-cli") or "/opt/homebrew/bin/whisper-cli")
os.environ.setdefault("WHISPER_MODEL_PATH", str(MODELS / "whisper" / "ggml-medium-q5_0.bin"))

from app.asr import ASRError, transcribe  # noqa: E402

PORT = int(os.environ.get("VOICE_PORT", "8300"))
MAX_TEXT = 1500
MAX_AUDIO = 2_500_000  # about 75 s of 16 kHz mono 16-bit WAV
# One run per model at a time, with separate locks so a recording never waits for audio being made ahead.
_hearing = threading.Lock()
_speaking = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    def _send(self, status: int, body: bytes, kind: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, value: dict) -> None:
        self._send(status, json.dumps(value).encode())

    def _local(self) -> bool:
        # Refuse other host names so a web page cannot reach this through DNS rebinding. host.docker.internal is how
        # the Dockerised website reaches this host service (docker-compose.yml); a rebinding page would send its own
        # domain, never this name.
        return self.headers.get("Host") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}", f"host.docker.internal:{PORT}")

    def _body(self, limit: int) -> bytes | None:
        size = int(self.headers.get("Content-Length") or 0)
        if not 0 < size <= limit:
            self._json(413 if size > limit else 400, {"message": "Too long" if size > limit else "Nothing sent"})
            return None
        return self.rfile.read(size)

    def do_GET(self) -> None:
        if self._local() and self.path == "/health":
            return self._json(200, {"ok": True})
        self._json(404, {"message": "Not found"})

    def do_POST(self) -> None:
        url = urlsplit(self.path)
        if not self._local():
            return self._json(403, {"message": "Local use only"})
        try:
            if url.path == "/speak":
                return self._speak()
            if url.path == "/transcribe":
                return self._transcribe(parse_qs(url.query).get("terms", [""])[0])
            self._json(404, {"message": "Not found"})
        except (ASRError, ValueError, RuntimeError) as e:
            self._json(422, {"message": str(e)[:300]})

    def _speak(self) -> None:
        # The JSON content type keeps other web pages from posting here without a preflight.
        if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            return self._json(415, {"message": "Send JSON"})
        body = self._body(MAX_TEXT * 8)
        if body is None:
            return
        data = json.loads(body)
        text = str(data.get("text", "") if isinstance(data, dict) else "").strip()[:MAX_TEXT]
        with _speaking, tempfile.TemporaryDirectory() as td:
            audio = speak(text, Path(td) / "out.wav").read_bytes()
        self._send(200, audio, "audio/wav")

    def _transcribe(self, terms: str) -> None:
        if self.headers.get("Content-Type", "").split(";")[0] != "audio/wav":
            return self._json(415, {"message": "Send WAV audio"})
        body = self._body(MAX_AUDIO)
        if body is None:
            return
        with _hearing, tempfile.TemporaryDirectory() as td:
            path = Path(td) / "in.wav"
            path.write_bytes(body)
            result = transcribe(path, [t.strip() for t in terms[:400].split(",") if t.strip()][:20])
        self._json(200, {"text": result["text"]})


if __name__ == "__main__":
    print(f"voice service on http://127.0.0.1:{PORT}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
