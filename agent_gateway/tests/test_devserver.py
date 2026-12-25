"""Code run for a student can read another process's start-up environment (macOS KERN_PROCARGS2), and the sandbox
cannot block it. So the reload worker must not be started with .env's keys: it loads .env itself."""
import os

import devserver
import envfile


def test_the_reload_worker_does_not_start_with_the_env_files_values(tmp_path, monkeypatch):
    import uvicorn

    dotenv = tmp_path / ".env"
    dotenv.write_text("DEVSERVER_PROBE_KEY=from-file\n")
    monkeypatch.delenv("DEVSERVER_PROBE_KEY", raising=False)
    monkeypatch.setenv("DEVSERVER_PROBE_EXPORTED", "by-the-shell")
    monkeypatch.setattr(envfile, "_loaded", set())
    monkeypatch.setattr(envfile, "added", set())
    monkeypatch.setattr(os, "environ", os.environ.copy())  # serve() removes entries: keep that inside this test
    envfile.load(dotenv)
    assert os.environ["DEVSERVER_PROBE_KEY"] == "from-file"
    seen = {}
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: seen.update(os.environ))

    devserver.serve("x:app", "127.0.0.1", 0, reload=True)

    assert "DEVSERVER_PROBE_KEY" not in seen
    assert seen["DEVSERVER_PROBE_EXPORTED"] == "by-the-shell"  # only what .env added is removed
