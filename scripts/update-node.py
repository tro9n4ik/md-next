"""Обновление компонентов на отдельной ноде MD-Next."""
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

BIN = Path('/usr/local/bin/xray')
CONFIG = Path('/usr/local/etc/xray/config.json')
EXTRA = {'md-next-hy2': Path('/etc/md-next-hy2/config.json'),
         'md-next-warp-ipv4': Path('/etc/md-next-warp/ipv4.json')}


def run(*args, timeout=30):
    return subprocess.check_output(args, timeout=timeout, stderr=subprocess.DEVNULL, text=True)


def version(binary):
    match = re.match(r'Xray (\d+\.\d+\.\d+) ', run(binary, 'version'))
    if not match:
        raise ValueError()
    return tuple(map(int, match[1].split('.')))


def owns(config, expected):
    for entry in json.loads(config.read_bytes())['inbounds']:
        values = [entry.get('streamSettings', {}).get('hysteriaSettings', {}).get('auth')]
        for user in entry.get('settings', {}).get('clients', []):
            values.extend([user.get('id'), user.get('password')])
        if any(isinstance(v, str) and v and hashlib.sha256(v.encode()).hexdigest() == expected for v in values):
            return True
    return False


def fetch(tmp, current, check=False):
    name = {'x86_64': '64', 'aarch64': 'arm64-v8a'}[platform.machine()]
    with urllib.request.urlopen('https://api.github.com/repos/XTLS/Xray-core/releases/latest', timeout=20) as response:
        release = json.load(response)
    tag = release['tag_name']
    if release['draft'] or release['prerelease'] or not re.fullmatch(r'v\d+\.\d+\.\d+', tag):
        raise ValueError()
    target = tuple(map(int, tag[1:].split('.')))
    report("xray", "current" if target <= current else "available", ".".join(map(str, current)), tag[1:])
    if check or target <= current:
        return None
    asset = 'Xray-linux-' + name + '.zip'
    digest = next(a['digest'] for a in release['assets'] if a['name'] == asset)
    archive = tmp / asset
    url = f'https://github.com/XTLS/Xray-core/releases/download/{tag}/{asset}'
    with urllib.request.urlopen(url, timeout=60) as source, archive.open('wb') as output:
        shutil.copyfileobj(source, output)
    if 'sha256:' + hashlib.sha256(archive.read_bytes()).hexdigest() != digest:
        raise ValueError()
    candidate = tmp / 'xray'
    with zipfile.ZipFile(archive) as data, data.open('xray') as source, candidate.open('wb') as output:
        shutil.copyfileobj(source, output)
    candidate.chmod(0o755)
    if version(candidate) != target:
        raise ValueError()
    return candidate


def restart(services):
    run('systemctl', 'restart', *services, timeout=120)
    time.sleep(3)
    for service in services:
        run('systemctl', 'is-active', '--quiet', service)
        pid = int(run('systemctl', 'show', '-p', 'MainPID', '--value', service))
        if not BIN.samefile(f'/proc/{pid}/exe'):
            raise RuntimeError()


def update(expected, check=False):
    if Path('/opt/md-next').exists() or BIN.is_symlink() or not owns(CONFIG, expected):
        return 21
    services = {'xray': CONFIG}
    for service, config in EXTRA.items():
        if subprocess.call(['systemctl', 'is-active', '--quiet', service]) == 0:
            services[service] = config
    run('systemctl', 'is-active', '--quiet', 'xray')
    with tempfile.TemporaryDirectory(dir=BIN.parent) as directory:
        tmp = Path(directory)
        try:
            candidate = fetch(tmp, version(BIN), check)
        except Exception:
            return 22
        if not candidate:
            return 20
        try:
            for config in services.values():
                run(candidate, 'run', '-test', '-config', config)
        except Exception:
            return 23
        report('xray', 'applying')
        old = tmp / 'previous'
        os.link(BIN, old)
        os.replace(candidate, BIN)
        try:
            report('xray', 'verifying')
            restart(services)
        except Exception:
            report('xray', 'restoring')
            os.replace(old, BIN)
            try:
                restart(services)
            except Exception:
                return 25
            return 24
    return 0


CONTROL = Path('/usr/local/lib/md-next-warp-control.py')
PACKAGES = {'warp': ('cloudflare-warp',), 'speed': ('iperf3', 'libiperf0')}
UNITS = {'warp': 'warp-svc', 'speed': 'md-next-speed', 'control': 'md-next-warp-control'}
CONTROL_SOURCE = '__MD_CONTROL__'


def report(component, state, old='', new=''):
    try:
        print('MDNODE ' + json.dumps([component, state, old, new]), flush=True)
    except BrokenPipeError:
        sys.stdout = open(os.devnull, 'w')


def healthy(component):
    run('systemctl', 'is-active', '--quiet', UNITS[component])
    if component == 'warp':
        for _ in range(8):
            try:
                trace = run('curl', '-fsS', '--max-time', '5', '--socks5-hostname',
                            '127.0.0.1:40000', 'https://www.cloudflare.com/cdn-cgi/trace')
                if any(line in ('warp=on', 'warp=plus') for line in trace.splitlines()):
                    return
            except subprocess.SubprocessError:
                pass
            time.sleep(2)
        raise RuntimeError()
    import socket
    with socket.create_connection(('127.0.0.1', 40002 if component == 'control' else 40003), timeout=3):
        pass


def restart_component(component):
    report(component, 'verifying')
    run('systemctl', 'restart', UNITS[component], timeout=90)
    time.sleep(2)
    healthy(component)


def control(check):
    import base64
    if not CONTROL.exists():
        return 'absent'
    if CONTROL.is_symlink() or CONTROL.stat().st_uid != 0:
        raise ValueError()
    data = base64.b64decode(CONTROL_SOURCE, validate=True)
    compile(data, str(CONTROL), 'exec')
    old = CONTROL.read_bytes()
    if data == old:
        return 'current'
    if check:
        return 'available'
    healthy('control')
    with tempfile.TemporaryDirectory(dir=CONTROL.parent) as folder:
        backup = Path(folder) / 'old'
        os.link(CONTROL, backup)
        new = Path(folder) / 'new'
        new.write_bytes(data)
        new.chmod(0o700)
        report('control', 'applying')
        os.replace(new, CONTROL)
        try:
            restart_component('control')
        except Exception:
            report('control', 'restoring')
            os.replace(backup, CONTROL)
            try:
                restart_component('control')
            except Exception:
                return 'critical'
            return 'rollback'
    return 'updated'


def package_version(name):
    result = subprocess.run(['dpkg-query', '-W', '-f=${db:Status-Status} ${Version}', name],
                            capture_output=True, text=True, timeout=15)
    return result.stdout.split()[1] if result.stdout.startswith('installed ') else None


def download(folder, name, version):
    spec = name + '=' + version
    metadata = run('apt-cache', 'show', spec)
    hashes = re.findall(r'^SHA256: ([0-9a-f]{64})$', metadata, re.M)
    if not hashes:
        raise ValueError()
    dest = folder / name
    dest.mkdir()
    cache = Path('/var/cache/apt/archives')
    for cached in cache.glob(name + '_*.deb'):
        if cached.is_symlink() or cached.stat().st_uid != 0:
            continue
        if run('dpkg-deb', '-f', cached, 'Version').strip() == version:
            shutil.copyfile(cached, dest / cached.name)
            break
    else:
        subprocess.run(['apt-get', 'download', spec], cwd=dest, capture_output=True, check=True, timeout=180)
    path, = dest.glob('*.deb')
    with path.open('rb') as f:
        digest = hashlib.sha256()
        for block in iter(lambda: f.read(1024 * 1024), b''):
            digest.update(block)
    if digest.hexdigest() not in hashes:
        raise ValueError()
    return str(path)


def packages(component, check):
    names = PACKAGES[component]
    versions = {name: package_version(name) for name in names}
    if not versions[names[0]]:
        return 'absent'
    changes = {}
    for name, old in versions.items():
        if not old:
            raise ValueError()
        candidate = re.search(r'Candidate: (\S+)', run('apt-cache', 'policy', name))[1]
        if candidate == '(none)':
            raise ValueError()
        if subprocess.call(['dpkg', '--compare-versions', candidate, 'gt', old]) == 0:
            changes[name] = candidate
        if name == names[0] or name in changes:
            report(component, 'available' if name in changes else 'current', old, candidate)
    if not changes:
        return 'current'
    if check:
        return 'available'
    if set(changes).intersection(run('apt-mark', 'showhold').split()):
        return 'blocked'
    healthy(component)
    with tempfile.TemporaryDirectory() as folder:
        olddir, newdir = Path(folder)/'old', Path(folder)/'new'
        olddir.mkdir()
        newdir.mkdir()
        try:
            previous = [download(olddir, name, versions[name]) for name in changes]
        except Exception:
            return 'blocked'
        incoming = [download(newdir, name, target) for name,target in changes.items()]
        apt = ['apt-get', '-o', 'DPkg::Lock::Timeout=60', '--no-remove', '--no-install-recommends',
               '--no-download', '-y', 'install']
        plan = run(*apt, '-s', *incoming)
        if set(re.findall(r'^(?:Inst|Conf) ([^ :]+)', plan, re.M)) != set(changes):
            return 'blocked'
        try:
            report(component, 'applying')
            run('dpkg', '--force-confold', '--install', *incoming, timeout=300)
            if any(package_version(k) != v for k,v in changes.items()):
                raise RuntimeError()
            restart_component(component)
        except Exception:
            try:
                report(component, 'restoring')
                run('dpkg', '--force-confold', '--install', *previous, timeout=300)
                if any(package_version(k) != v for k,v in versions.items()):
                    raise RuntimeError()
                restart_component(component)
            except Exception:
                return 'critical'
            return 'rollback'
    return 'updated'


def main(expected, selected, check):
    os.environ.update(LC_ALL='C', DEBIAN_FRONTEND='noninteractive', NEEDRESTART_MODE='l')
    if Path('/opt/md-next').exists() or BIN.is_symlink() or not owns(CONFIG, expected):
        return 21
    failed = False
    refreshed = None
    for component in selected:
        report(component, 'checking')
        try:
            if component == 'xray':
                result = update(expected, check)
                state = {0:'updated', 20:'checked', 22:'download', 23:'incompatible',
                         24:'rollback', 25:'critical'}.get(result, 'error')
            elif component == 'control':
                state = control(check)
            elif component in PACKAGES:
                if not package_version(PACKAGES[component][0]):
                    state = 'absent'
                else:
                    if refreshed is None:
                        refreshed = False
                        run('apt-get', '-o', 'APT::Update::Error-Mode=any', '-o', 'Acquire::Retries=1',
                            'update', timeout=150)
                        refreshed = True
                    state = packages(component, check) if refreshed else 'index'
            else:
                return 26
        except Exception:
            state = 'error'
        if state != 'checked':
            report(component, state)
        if state == 'critical':
            return 25
        failed |= state not in ('current', 'available', 'checked', 'updated', 'absent')
    return 26 if failed else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1], sys.argv[2].split(','), sys.argv[3] == 'check'))
