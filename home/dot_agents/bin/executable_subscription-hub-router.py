#!/usr/bin/env python3
"""Install a verified per-user router binary or check its registration and local API."""

import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import plistlib
import re
import socket
import subprocess
import sys
import tempfile
import time


NAME = 'subscription-hub-router'
UNIT = NAME + '.service'
LABEL = 'local.royalaid.' + NAME
ADDRESS = ('127.0.0.1', 18317)
UNIT_DATA = b"""[Unit]
Description=Subscription hub router

[Service]
ExecStart=%h/.local/share/subscription-hub-router/router
Restart=always
RestartSec=2
NoNewPrivileges=yes
LimitCORE=0

[Install]
WantedBy=default.target
"""


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def atomic(path, data, mode):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(not path.is_symlink(), f'Refusing symbolic link: {path}')
    if path.exists() and path.read_bytes() == data:
        return False
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as output:
            output.write(data)
        os.chmod(temp, mode)
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)
    return True


def check_binary(data, digest):
    require(hashlib.sha256(data).hexdigest() == digest, 'Router SHA-256 mismatch')
    if sys.platform == 'win32':
        pe = int.from_bytes(data[60:64], 'little')
        require(data[:2] == b'MZ' and data[pe:pe+4] == b'PE\0\0'
                and data[pe+92:pe+94] == b'\x02\x00', 'Build with -ldflags=-H=windowsgui')


def command(*args, optional=False, **options):
    p = subprocess.run(args, capture_output=True, text=True, timeout=30, **options)
    if p.returncode and not optional:
        raise RuntimeError(p.stderr.strip() or f'{args[0]} returned {p.returncode}')
    return p.stdout.strip() if not p.returncode else ''


def register_file(path, data):
    if os.path.lexists(path):
        require(not path.is_symlink() and path.read_bytes() == data, f'Unmanaged registration: {path}')
    else:
        atomic(path, data, 0o600)


def linux(home, binary, install, changed):
    path = home / '.config/systemd/user' / UNIT
    if install:
        register_file(path, UNIT_DATA)
        command('systemctl', '--user', 'daemon-reload')
        command('systemctl', '--user', 'enable', UNIT)
        command('systemctl', '--user', 'restart' if changed else 'start', UNIT)
    require(command('systemctl', '--user', 'is-enabled', UNIT) == 'enabled', 'Router disabled')
    info = command('systemctl', '--user', 'show', UNIT, '-p', 'FragmentPath',
                   '-p', 'ActiveState', '-p', 'MainPID', '-p', 'ExecStart', '-p', 'DropInPaths')
    fields = dict(line.split('=', 1) for line in info.splitlines())
    require(Path(fields['FragmentPath']) == path and fields['ActiveState'] == 'active'
            and int(fields['MainPID']) > 0 and path.read_bytes() == UNIT_DATA
            and f'path={binary} ;' in fields['ExecStart']
            and not fields.get("DropInPaths"),
            'Router service is not running the expected binary')


def mac(home, binary, install, changed):
    domain = f'gui/{os.getuid()}'
    service = domain + '/' + LABEL
    path = home / 'Library/LaunchAgents' / (LABEL + '.plist')
    if install:
        register_file(path, plistlib.dumps(dict(Label=LABEL, ProgramArguments=[str(binary)],
                                               RunAtLoad=True, KeepAlive=True)))
        command('launchctl', 'enable', service)
        if not command('launchctl', 'print', service, optional=True):
            command('launchctl', 'bootstrap', domain, str(path))
        elif changed:
            command('launchctl', 'kickstart', '-k', service)
    deadline = time.monotonic() + ((30 if changed else 8) if install else 0)
    while True:
        info = command('launchctl', 'print', service)
        if path.is_file() and f'path = {path}' in info and f'program = {binary}' in info and 'state = running' in info:
            return
        require(time.monotonic() < deadline, 'LaunchAgent is not running the expected binary')
        time.sleep(0.15)


TASK = r"""
$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$name = 'Subscription Hub Router ' + $identity.User.Value
$binary = $env:HUB_ROUTER_EXE
$tag = 'Per-user subscription hub router'
$task = Get-ScheduledTask -TaskName $name -TaskPath '\' -ErrorAction SilentlyContinue
if ($task -and ($task.Description -ne $tag -or $task.Actions.Count -ne 1)) {
    throw 'Unmanaged scheduled task'
}
if ($env:HUB_ROUTER_INSTALL -eq '1') {
    if (!$task -or $task.Actions[0].Execute -ne $binary -or $task.State -eq 'Disabled') {
        $action = New-ScheduledTaskAction -Execute $binary
        $trigger = New-ScheduledTaskTrigger -AtLogOn -User $identity.Name
        $principal = New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType Interactive -RunLevel Limited
        $settings = New-ScheduledTaskSettingsSet -Hidden -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -RestartCount 10 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
        if ($task -and $task.State -eq 'Running') { Stop-ScheduledTask -InputObject $task }
        $task = Register-ScheduledTask -TaskName $name -Description $tag -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force
    }
    if ($task.State -ne 'Running') { Start-ScheduledTask -InputObject $task }
}
$task = Get-ScheduledTask -TaskName $name -TaskPath '\'
if ($task.Actions[0].Execute -ne $binary -or !$task.Settings.Enabled -or !$task.Settings.Hidden) {
    throw 'Unexpected scheduled task registration'
}
$watch = [Diagnostics.Stopwatch]::StartNew()
do {
    $task = Get-ScheduledTask -TaskName $name -TaskPath '\'
    if ($task.State -eq 'Running' -and (Get-Process -Name ([IO.Path]::GetFileNameWithoutExtension($binary)) -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $binary })) { exit 0 }
    Start-Sleep -Milliseconds 150
} while ($watch.Elapsed.TotalSeconds -lt 8)
throw 'Router task is not running the expected binary'
"""


def windows(home, binary, install, changed):
    env = dict(os.environ, HUB_ROUTER_EXE=str(binary), HUB_ROUTER_INSTALL=str(int(install)))
    command('powershell.exe', '-NoLogo', '-NoProfile', '-NonInteractive', '-WindowStyle',
            'Hidden', '-Command', TASK, env=env, creationflags=subprocess.CREATE_NO_WINDOW)


def status():
    conn = http.client.HTTPConnection(*ADDRESS, timeout=2)
    try:
        conn.request('GET', '/_hub/status')
        response = conn.getresponse()
        require(response.status == 200, 'Router status request failed')
        data = json.loads(response.read(4096))
        require(isinstance(data, dict) and isinstance(data.get('primary'), bool)
                and isinstance(data.get('standby'), bool)
                and data.get('chosen') in ('m6.royal-burbot.ts.net', 'm6-2.royal-burbot.ts.net', ''),
                'Unexpected router status')
        return {k: data[k] for k in ('primary', 'standby', 'chosen')}
    finally:
        conn.close()


def manage(home, source, digest):
    root = home / '.local/share' / NAME
    receipt = root / 'sha256'
    install = source is not None
    require(not root.is_symlink() and not receipt.is_symlink(), 'Unexpected linked router installation')
    if not install:
        digest = receipt.read_text().strip()
    require(re.fullmatch('[0-9a-f]{64}', digest), 'Expected a SHA-256 hex digest')
    binary = root / (f'router-{digest}.exe' if sys.platform == 'win32' else 'router')
    require(not binary.is_symlink(), 'Unexpected binary symlink')
    data = (source if install else binary).read_bytes()
    check_binary(data, digest)
    changed = False
    if install:
        if not receipt.exists() and not binary.exists():
            with socket.socket() as sock:
                sock.bind(ADDRESS)
        if binary.exists():
            actual = hashlib.sha256(binary.read_bytes()).hexdigest()
            require(actual == digest or (receipt.exists() and actual == receipt.read_text().strip()),
                    'Refusing to replace an unmanaged executable')
        changed = atomic(binary, data, 0o700)
        atomic(receipt, (digest + '\n').encode(), 0o600)
    backend = {'linux': linux, 'darwin': mac, 'win32': windows}[sys.platform]
    backend(home, binary, install, changed)
    deadline = time.monotonic() + (10 if install else 0)
    while True:
        try:
            result = status()
            if result['chosen'] or time.monotonic() >= deadline:
                return result
        except (OSError, http.client.HTTPException):
            if time.monotonic() >= deadline:
                raise
        time.sleep(0.15)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--install', type=Path, metavar='BINARY')
    action.add_argument('--status', action='store_true')
    parser.add_argument('--sha256', type=str.lower)
    args = parser.parse_args()
    if (args.install is not None) != (args.sha256 is not None):
        parser.error('Use --install with --sha256, or --status alone')
    try:
        result = manage(Path.home(), args.install, args.sha256)
    except (RuntimeError, OSError, ValueError, http.client.HTTPException, subprocess.TimeoutExpired) as e:
        parser.exit(1, f'Router: {e}\n')
    print(json.dumps(result))
    return 0 if result['chosen'] else 2


if __name__ == '__main__':
    sys.exit(main())
