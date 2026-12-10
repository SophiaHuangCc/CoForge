"""Runtime settings, read from the environment on each call so tests can change them.

COTASTE_MODE=local  (default) loopback demo: demo identities and this-computer
                    conversation discovery stay available.
COTASTE_MODE=hosted a shared server for a team: real accounts only, devices
                    upload their own selected conversations.
"""
import os
from urllib.parse import urlparse


def mode():
    return 'hosted' if os.getenv('COTASTE_MODE', 'local').strip().lower() == 'hosted' else 'local'


def hosted():
    return mode() == 'hosted'


def demo_enabled():
    # Demo identities are never available on a hosted server.
    return not hosted() and os.getenv('COTASTE_DEMO', '1') != '0'


def public_url(request=None):
    configured = os.getenv('COTASTE_PUBLIC_URL', '').strip().rstrip('/')
    if configured:
        return configured
    if request is not None:
        return str(request.base_url).rstrip('/')
    return 'http://127.0.0.1:8010'


def allowed_hosts():
    hosts = {'127.0.0.1', 'localhost', 'testserver'}
    configured = os.getenv('COTASTE_PUBLIC_URL', '').strip()
    if configured:
        hosts.add(urlparse(configured).hostname or '')
    hosts.update(h.strip() for h in os.getenv('COTASTE_ALLOWED_HOSTS', '').split(',') if h.strip())
    return sorted(h for h in hosts if h)


def signup_open():
    return os.getenv('COTASTE_SIGNUP', 'open') != 'closed'


def google_client_id():
    """OAuth client ID for "Continue with Google"; the button is offered only when this is set."""
    return os.getenv('COTASTE_GOOGLE_CLIENT_ID', '').strip()
