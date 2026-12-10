import os
import tempfile
import pytest

# Before the app is imported, because it works out where logs live at import time. No test may open a developer's real logs.
_HOME = tempfile.TemporaryDirectory(prefix='coforge-test-home-')
os.environ['HOME'] = _HOME.name
os.environ.pop('CODEX_HOME', None)
os.environ.pop('CLAUDE_CONFIG_DIR', None)

from app import conversation_sources as sources  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_client_state(tmp_path_factory, monkeypatch):
    # Tests must never read a developer's real connector credential or auth mode.
    monkeypatch.setenv('COFORGE_HOME', str(tmp_path_factory.mktemp('coforge-home')))
    monkeypatch.delenv('COFORGE_AUTH', raising=False)
    monkeypatch.delenv('CONTEXT_AGENT_TOKEN', raising=False)
    monkeypatch.delenv('CONTEXT_API_URL', raising=False)
    sources._CACHE.update(at=0, items=[])
