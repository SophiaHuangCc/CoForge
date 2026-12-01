"""Runtime settings, read from the environment on each call so tests can change them.

COFORGE_MODE=local  (default) loopback demo: demo identities and this-computer
                    conversation discovery stay available.
COFORGE_MODE=hosted a shared server for a team: real accounts only, devices
                    upload their own selected conversations.
"""
import os
from urllib.parse import urlparse


def mode():
    return 'hosted' if os.getenv('COFORGE_MODE', 'local').strip().lower() == 'hosted' else 'local'


def hosted():
    return mode() == 'hosted'


def demo_enabled():
    # Demo identities are never available on a hosted server.
    return not hosted() and os.getenv('COFORGE_DEMO', '1') != '0'


def public_url(request=None):
    configured = os.getenv('COFORGE_PUBLIC_URL', '').strip().rstrip('/')
    if configured:
        return configured
    if request is not None:
        return str(request.base_url).rstrip('/')
    return 'http://127.0.0.1:8010'


def allowed_hosts():
    hosts = {'127.0.0.1', 'localhost', 'testserver'}
    configured = os.getenv('COFORGE_PUBLIC_URL', '').strip()
    if configured:
        hosts.add(urlparse(configured).hostname or '')
    hosts.update(h.strip() for h in os.getenv('COFORGE_ALLOWED_HOSTS', '').split(',') if h.strip())
    return sorted(h for h in hosts if h)


def signup_open():
    return os.getenv('COFORGE_SIGNUP', 'open') != 'closed'
