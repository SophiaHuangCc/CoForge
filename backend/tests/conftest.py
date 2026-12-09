import pytest


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch):
    # A developer's real provider keys or hosting settings must never leak into tests.
    for name in ('ANTHROPIC_API_KEY', 'OPENAI_API_KEY', 'COTASTE_MODEL', 'COTASTE_MODEL_PROVIDER', 'COTASTE_MODE',
                 'COTASTE_PUBLIC_URL', 'COTASTE_SIGNUP', 'COTASTE_DEMO'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('COTASTE_SUMMARY_INTERVAL', '3600')
