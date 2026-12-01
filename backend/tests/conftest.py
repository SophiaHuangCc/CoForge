import pytest


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch):
    # A developer's real provider keys or hosting settings must never leak into tests.
    for name in ('ANTHROPIC_API_KEY', 'OPENAI_API_KEY', 'COFORGE_MODEL', 'COFORGE_MODEL_PROVIDER', 'COFORGE_MODE',
                 'COFORGE_PUBLIC_URL', 'COFORGE_SIGNUP', 'COFORGE_DEMO'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('COFORGE_SUMMARY_INTERVAL', '3600')
