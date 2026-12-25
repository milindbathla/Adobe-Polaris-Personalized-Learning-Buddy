"""All runtime configuration comes from environment variables, documented in the repository's root .env.example.

Inside the repository the settings come from its one root .env (envfile.py, D53). Run on its own (its Docker
image, no repository around it), voice_learn reads a .env and then a .env.local next to itself. A variable
already in the environment always wins. No model names, keys or endpoints are hard-coded here.
"""
import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_env_files() -> None:
    """The repository's root .env when voice_learn runs inside the repository, else .env then .env.local here."""
    repo_env = ROOT.parent / "envfile.py"
    if repo_env.is_file():
        import sys
        if str(ROOT.parent) not in sys.path:
            sys.path.append(str(ROOT.parent))
        import envfile
        envfile.load()
        return
    for name in (".env", ".env.local"):
        f = ROOT / name
        if not f.exists():
            continue
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v
    os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")  # no outbound call from LiteLLM itself
    os.environ.setdefault("LITELLM_TELEMETRY", "False")


_load_env_files()


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _repo_path(value: str) -> str:
    if not value or os.path.isabs(value):
        return value
    return str((ROOT.parent / value).resolve())


@dataclass(frozen=True)
class Settings:
    # LiteLLM (competition-mandated variables)
    llm_model: str = field(default_factory=lambda: _env("LLM_MODEL"))
    llm_api_key: str = field(default_factory=lambda: _env("LLM_API_KEY"))
    llm_api_base: str = field(default_factory=lambda: _env("LLM_API_BASE"))
    embedding_model: str = field(default_factory=lambda: _env("EMBEDDING_MODEL"))
    # Optional: separate base URL when the embedding model is served by its own local server.
    embedding_api_base: str = field(default_factory=lambda: _env("EMBEDDING_API_BASE") or _env("LLM_API_BASE"))
    # Optional: separate key for the embedding provider. A local OpenAI-compatible server needs
    # no key, but LiteLLM requires a non-empty value, so a placeholder is used in that case.
    embedding_api_key: str = field(default_factory=lambda: _env("EMBEDDING_API_KEY"))
    # Optional task prefix some embedding models expect (e.g. nomic: "classification: ").
    embedding_prefix: str = field(default_factory=lambda: os.environ.get("EMBEDDING_PREFIX", ""))
    llm_timeout_s: float = field(default_factory=lambda: float(_env("LLM_TIMEOUT_S", "90")))

    # ASR backend: "openrouter" sends the audio to a cheap audio-input model through LiteLLM;
    # "whisper" runs whisper.cpp locally (no network).
    asr_backend: str = field(default_factory=lambda: _env("ASR_BACKEND", "openrouter").lower())
    asr_model: str = field(default_factory=lambda: _env("ASR_MODEL", "openrouter/google/gemini-2.5-flash-lite"))
    asr_api_key: str = field(default_factory=lambda: _env("ASR_API_KEY") or _env("OPENROUTER_API_KEY"))
    # ASR (whisper.cpp, runs in-process via its CLI; not an LLM/embedding call)
    whisper_bin: str = field(default_factory=lambda: _env("WHISPER_BIN", "whisper-cli"))
    # A relative path is taken from the repository root, so the gateway and voice_service load the same file.
    whisper_model_path: str = field(default_factory=lambda: _repo_path(_env("WHISPER_MODEL_PATH")))
    whisper_language: str = field(default_factory=lambda: _env("WHISPER_LANGUAGE", "en"))
    whisper_threads: int = field(default_factory=lambda: int(_env("WHISPER_THREADS", "4")))

    # Storage
    data_dir: Path = field(default_factory=lambda: Path(_env("DATA_DIR", str(ROOT / "data"))))
    db_path: Path = field(default_factory=lambda: Path(_env("DB_PATH", str(ROOT / "data" / "runtime" / "buddy.db"))))

    @property
    def seed_dir(self) -> Path:
        return self.data_dir / "seed"


settings = Settings()
