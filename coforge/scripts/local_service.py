#!/usr/bin/env python3
"""Run the local CoForge website as a per-user macOS login service."""
import argparse
import fcntl
import http.client
import json
import os
from pathlib import Path
import plistlib
import re
import stat
import subprocess
import sys
import tempfile
import time
from xml.parsers.expat import ExpatError

from workspace import ROOT, approved_project


def launchctl(*args):
    return subprocess.run(['/bin/launchctl', *args], capture_output=True, text=True)


def ready(port):
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=1)
    try:
        connection.request('GET', '/ready')
        response = connection.getresponse()
        return response.status == 200 and json.loads(response.read(1024)).get('status') == 'ready'
    except (OSError, http.client.HTTPException, ValueError, AttributeError):
        return False
    finally:
        connection.close()


class Service:
    def __init__(self, sample, home):
        self.sample = sample
        self.port = 8032 if sample else 8020
        self.label = 'org.coforge.workspace' + ('.sample' if sample else '')
        self.domain = f'gui/{os.getuid()}'
        self.plist = home / 'Library/LaunchAgents' / (self.label + '.plist')
        self.log = home / 'Library/Logs/CoForge' / (self.label + '.log')
        self.url = f'http://127.0.0.1:{self.port}/'

    def config(self, project=None):
        args = [str(ROOT / '.venv/bin/python'), str(ROOT / 'scripts/workspace.py'),
                '--no-build', '--port', str(self.port)]
        if self.sample:
            args.append('--sample-chats')
        elif project:
            args += ['--project', str(project)]
        return {'Label': self.label, 'ProgramArguments': args, 'RunAtLoad': True,
                'KeepAlive': True, 'ThrottleInterval': 5, 'StandardErrorPath': str(self.log)}

    def installed(self):
        try:
            info = self.plist.lstat()
        except FileNotFoundError:
            return None
        if stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid():
            try:
                with self.plist.open('rb') as stream:
                    value = plistlib.load(stream)
                # Accept only configurations this checkout generates. The original
                # demo folder may have disappeared by the time a service is removed.
                args = value['ProgramArguments']
                project = args[-1] if len(args) > 1 and args[-2] == '--project' else None
                if value == self.config(project) and (project is None or Path(project).is_absolute()):
                    return value
            except (plistlib.InvalidFileException, ExpatError, ValueError, TypeError, KeyError, IndexError):
                pass
        raise SystemExit(f'Another file occupies {self.plist}. Left it in place.')

    def loaded(self):
        result = launchctl('print', f'{self.domain}/{self.label}')
        if result.returncode:
            if 'Could not find service' in result.stderr:
                return False
            raise SystemExit(f'Could not inspect the login service: {result.stderr.strip()}')
        path = re.search(r'^\s*path = (.+)$', result.stdout, flags=re.MULTILINE)
        if not path or Path(path[1]) != self.plist:
            raise SystemExit(f'Another job uses {self.label}. Left it running.')
        return True

    def checked_launchctl(self, *args):
        result = launchctl(*args)
        if result.returncode:
            raise SystemExit(f'launchctl {args[0]} failed: {result.stderr.strip()}')

    def activate(self, config, create):
        from expo import reserve_port

        if not Path(config['ProgramArguments'][0]).is_file() or not (ROOT / 'frontend/dist/index.html').is_file():
            raise SystemExit('Run scripts/setup.sh and scripts/check.sh before starting the local service.')
        with reserve_port(self.port):
            # The workspace process reserves this same loopback port before any
            # database writes and refuses to displace another listener.
            pass
        self.log.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        if self.log.parent.is_symlink():
            raise SystemExit(f'The service log directory is a symbolic link: {self.log.parent}')
        with os.fdopen(os.open(self.log, os.O_CREAT | os.O_APPEND | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                               0o600), 'ab') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
                raise SystemExit(f'Unusable service log: {self.log}')
        if create:
            with tempfile.NamedTemporaryFile(dir=self.plist.parent) as staging:
                plistlib.dump(config, staging)
                staging.flush()
                os.link(staging.name, self.plist)  # atomic, never replace a file
        self.checked_launchctl('bootstrap', self.domain, str(self.plist))

    def manage(self, action, project=None):
        installed = self.installed()
        loaded = self.loaded()
        if loaded and not installed:
            raise SystemExit(f'{self.label} is registered without its managed plist. Left it running.')
        if action == 'status':
            if not installed:
                print(f'{self.label}: not installed')
                return 1
            healthy = loaded and ready(self.port)
            state = 'ready' if healthy else ('starting or unavailable' if loaded else 'unloaded')
            print(f'{self.label}: {state}  {self.url}')
            return 0 if healthy else 1
        if action == 'remove':
            if loaded:
                self.checked_launchctl('bootout', f'{self.domain}/{self.label}')
            if installed:
                self.plist.unlink()
            print(f'{self.label}: removed' if installed else f'{self.label}: already absent')
            return 0

        if action == 'open' and not installed:
            raise SystemExit('The login service was removed. Reopen the launcher to start in the foreground.')
        config = self.config(project)
        if action == 'install' and installed and config != installed:
            raise SystemExit('The installed service has a different demo folder. Remove it before changing its grant.')
        if not loaded:
            self.activate(installed or config, create=not installed)
            print(f'Waiting for {self.url} to be ready…', flush=True)
        deadline = time.monotonic() + 45
        while not ready(self.port):
            if time.monotonic() >= deadline:
                raise SystemExit(f'{self.label} is registered but the site is not ready. See {self.log}')
            time.sleep(0.25)
        print(f'{self.label}: ready  {self.url}')
        if action == 'open':
            subprocess.run(['/usr/bin/open', self.url + '?account=weiwei'], check=True)
        return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['install', 'status', 'remove', 'open'])
    parser.add_argument('--sample-chats', action='store_true', help='Manage the synthetic rehearsal on port 8032.')
    parser.add_argument('--project', type=approved_project, help='Dedicated demo folder used on every managed start.')
    parser.add_argument('--port', type=int, help=argparse.SUPPRESS)
    parser.add_argument('--no-build', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    service = Service(args.sample_chats, Path.home())
    if args.project and (args.sample_chats or args.action not in ('open', 'install')):
        parser.error('--project is only available for the normal workspace on install or open')
    if args.action != 'open' and (args.port is not None or args.no_build):
        parser.error('Managed services use fixed ports and an existing frontend build.')
    if args.action == 'open':
        # Preserve the foreground launcher's custom ports and build options.
        managed = sys.platform == 'darwin' and (args.port is None or args.port == service.port)
        installed = service.installed() if managed else None
        if not installed:
            python = str(ROOT / '.venv/bin/python')
            forwarded = sys.argv[2:]
            if args.sample_chats and args.port is None:
                forwarded = [*forwarded, '--port', str(service.port)]
            os.execv(python, [python, str(ROOT / 'scripts/workspace.py'), *forwarded])
        if args.project and installed != service.config(args.project):
            parser.error('The installed service uses a different demo folder. Remove it before changing its grant.')
    if sys.platform != 'darwin':
        parser.error('These login services require macOS.')
    if args.action == 'install':
        service.plist.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not service.plist.parent.exists():
        print(f'{service.label}: not installed')
        return 0 if args.action == 'remove' else 1
    if service.plist.parent.is_symlink():
        parser.error(f'The LaunchAgents directory is a symbolic link: {service.plist.parent}')
    # Serialize double-clicks and installs without leaving a lock file.
    descriptor = os.open(service.plist.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        return service.manage(args.action, args.project)
    finally:
        os.close(descriptor)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except OSError as error:
        raise SystemExit(str(error)) from None
