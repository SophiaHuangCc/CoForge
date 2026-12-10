"""Start one private login service for a paired project and assistant."""
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys


def system_argument(value):
    if any(ord(c) < 32 for c in value):
        raise ValueError('The service path contains a control character.')
    return '"' + value.replace('\\', '\\\\').replace('"', '\\"').replace('%', '%%').replace('$', '$$') + '"'


def install(scope, worker, config, write_file, safe_dir):
    home = Path.home()
    command = [sys.executable, '-I', str(worker), str(config)]

    def run(*args, check=True):
        result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
        if check and result.returncode:
            raise ValueError('Could not start the CoForge background helper. Run the same setup prompt from a signed-in desktop session.')
        return result.returncode

    if sys.platform == 'darwin':
        label = 'com.coforge.sharing.' + scope
        domain = 'gui/' + str(os.getuid())
        parent = home / 'Library'
        safe_dir(parent)
        parent = parent / 'LaunchAgents'
        safe_dir(parent)
        target = parent / (label + '.plist')
        program = shutil.which('launchctl', path='/bin:/usr/bin') or '/bin/launchctl'
        spec = plistlib.dumps({'Label': label, 'ProgramArguments': command, 'RunAtLoad': True,
                               'KeepAlive': {'SuccessfulExit': False}, 'ThrottleInterval': 15,
                               'EnvironmentVariables': {'HOME': str(home)}, 'ProcessType': 'Background'})
        service = domain + '/' + label
        loaded = run(program, 'print', service, check=False) == 0
        changed = not target.is_file() or target.read_bytes() != spec
        write_file(target, spec)
        if loaded and changed:
            run(program, 'bootout', service)
            loaded = False
        if loaded:
            run(program, 'kickstart', '-k', service)
        else:
            run(program, 'bootstrap', domain, str(target))
        run(program, 'print', service)
    else:
        program = shutil.which('systemctl', path='/usr/bin:/bin')
        if sys.platform != 'linux' or not program:
            raise ValueError('Background sharing requires macOS or a signed-in Linux account with systemd.')
        parent = home
        for part in ('.config', 'systemd', 'user'):
            parent = parent / part
            safe_dir(parent)
        unit = 'coforge-sharing-' + scope + '.service'
        spec = ('[Unit]\nDescription=CoForge project chat sharing\n\n[Service]\n'
                + 'ExecStart=' + ' '.join(map(system_argument, command)) + '\n'
                + 'Restart=on-failure\nRestartSec=15\nUMask=0077\n\n[Install]\nWantedBy=default.target\n')
        write_file(parent / unit, spec.encode())
        run(program, '--user', 'daemon-reload')
        run(program, '--user', 'enable', unit)
        run(program, '--user', 'restart', unit)
        run(program, '--user', 'is-active', '--quiet', unit)
