#!/usr/bin/python3
"""Install the fixed root helper and move the API to md-next. Run as root."""
import os
from pathlib import Path
import pwd
import shutil
import sqlite3
import subprocess
import time
import sys
import urllib.request
import tempfile

ROOT = Path('/opt/md-next')
LIB = Path('/usr/local/lib/md-next')
STATE = Path('/var/lib/md-next')
UNIT = Path('/etc/systemd/system/md-next-backend.service')


def command(*args):
    subprocess.run(args, check=True, stdout=subprocess.DEVNULL)


def initial_config(original, destination, *, staging):
    if destination.is_symlink():raise RuntimeError('Unexpected staging file symlink')
    if destination.exists():return
    if original.is_file():
        shutil.copy2(original,destination)
    elif original.name=='awg0.conf' and staging:
        # Never apply this empty draft; restore/verify replaces it first.
        descriptor=os.open(destination,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        os.close(descriptor)
    else:raise RuntimeError('Missing required runtime configuration: '+original.name)


def owned_data(path, uid, gid, *, public=False):
    if path.is_symlink(): raise RuntimeError('Unexpected data directory symlink')
    path.mkdir(parents=True, exist_ok=True)
    for directory, folders, files in os.walk(path, followlinks=False):
        for item in [Path(directory), *[Path(directory)/name for name in folders+files]]:
            if item.is_symlink(): raise RuntimeError('Unexpected data symlink')
            os.chown(item, uid, gid)
            os.chmod(item, (0o755 if public else 0o750) if item.is_dir() else (0o644 if public else 0o640))


def protect_code():
    """Archive permissions must never make application code writable by the API."""
    writable = {ROOT/'backend/app/static/fake', ROOT/'backend/backups', ROOT/'backend/migrations', ROOT/'data/placeholder'}
    runtimes = {ROOT/'backend/venv', ROOT/'venv-releases', ROOT/'frontend/node_modules'}
    for directory, folders, files in os.walk(ROOT, followlinks=False):
        parent = Path(directory)
        os.chown(parent, 0, 0);parent.chmod(parent.stat().st_mode & 0o777 & ~0o022)
        for name in list(folders):
            child = parent/name
            if child in writable or child in runtimes:
                folders.remove(name)
                if child in runtimes:
                    if child.is_symlink():
                        if child != ROOT/'backend/venv' or not child.resolve().is_relative_to(ROOT/'venv-releases'):
                            raise RuntimeError('Unexpected runtime symlink')
                    else:
                        os.chown(child, 0, 0);child.chmod(child.stat().st_mode & 0o777 & ~0o022)
            elif child.is_symlink(): raise RuntimeError('Unexpected code directory symlink')
        for name in files:
            child = parent/name
            if child.is_symlink():
                if child == ROOT/'backend/md_next.db' and child.resolve() == STATE/'data/md_next.db': continue
                if child == ROOT/'backend/venv' and child.resolve().is_relative_to(ROOT/'venv-releases'): continue
                raise RuntimeError('Unexpected code file symlink')
            os.chown(child, 0, 0);child.chmod(child.stat().st_mode & 0o777 & ~0o022)


def helper_sources():
    return {'boot-services.py': ROOT/'scripts/boot-services.py', 'migration-session.py': ROOT/'scripts/migration-session.py', 'migration-components.py': ROOT/'scripts/migration-components.py', 'migration-postflight.py': ROOT/'scripts/migration-postflight.py', 'migration-dns.py': ROOT/'scripts/migration-dns.py', 'migration-events.py': ROOT/'scripts/migration-events.py', 'migration-target.py': ROOT/'scripts/migration-target.py', 'migration-ssh.py': ROOT/'scripts/migration-ssh.py', 'migration-control.py': ROOT/'scripts/migration-control.py', 'prepare-migration-target.sh': ROOT/'scripts/prepare-migration-target.sh', 'migrate-panel.py': ROOT/'scripts/migrate-panel.py', 'migration-bundle.py': ROOT/'backend/app/services/migration_bundle.py', 'mtproto-runtime.py': ROOT/'scripts/mtproto-runtime.py', 'privileged-helper.py': ROOT/'scripts/privileged-helper.py', 'update-panel.py': ROOT/'scripts/update-panel.py',
              'awg-routing.py': ROOT/'scripts/awg-routing.py', 'network-latch.py': ROOT/'scripts/network-latch.py', 'controller-probe.py': ROOT/'scripts/controller-probe.py', 'network-mtu.py': ROOT/'scripts/network-mtu.py', 'network-policy.py': ROOT/'backend/app/services/network_policy.py', 'node-crypto.py': ROOT/'backend/app/services/crypto.py', 'host_identity.py': ROOT/'backend/app/services/host_identity.py', 'warp_registration.py': ROOT/'backend/app/services/warp_registration.py',
              'warp-uplink-runtime.py': ROOT/'scripts/warp-uplink-runtime.py',
              'private-network-setup.py': ROOT/'scripts/private-network-setup.py',
              'private-certificate-renew.py': ROOT/'scripts/private-certificate-renew.py',
              'private-network-schema.py': ROOT/'backend/app/services/private_access/setup.py',
              'disk-maintenance.py': ROOT/'scripts/disk-maintenance.py',
              'npm-install.py': ROOT/'scripts/npm-install.py',
              'update-errors.py': ROOT/'backend/app/services/update_errors.py',
              'nginx.py': ROOT/'backend/app/services/nginx.py', 'app/services/shell.py': ROOT/'backend/app/services/shell.py',
              'app/services/privileges.py': ROOT/'backend/app/services/privileges.py'}

def verify_copies():
    for name, source in helper_sources().items():
        target = LIB/name
        if target.is_symlink() or target.read_bytes() != source.read_bytes():
            raise RuntimeError('Helper copy differs from release: '+name)
        metadata = target.stat()
        if metadata.st_uid != 0 or metadata.st_mode & 0o022:
            raise RuntimeError('Unsafe helper ownership or permissions: '+name)


def ensure_speed_client():
    # При обновлении install.sh не выполняется. Не задерживаем запуск панели из-за apt.
    script = ROOT / 'scripts/node-speed.sh'
    if shutil.which('iperf3'):
        return
    if not script.is_file() or script.is_symlink():
        print('Нет штатного скрипта установки iperf3.')
        return
    try:
        command('systemd-run', '--no-block', '--collect', '--unit=md-next-speed-client',
                '--property=RuntimeMaxSec=600', '--setenv=NEEDRESTART_MODE=l',
                '/bin/bash', str(script), 'panel')
    except (OSError, subprocess.CalledProcessError):
        print('Не удалось запустить установку iperf3. Выполните bash scripts/node-speed.sh panel.')


def main():
    if os.geteuid() != 0: raise RuntimeError('Root required')
    for binary in ('sudo', 'visudo'):
        if shutil.which(binary) is None: raise RuntimeError('Install sudo before migration')
    try: user = pwd.getpwnam('md-next')
    except KeyError:
        command('useradd', '--system', '--user-group', '--home-dir', '/nonexistent', '--shell', '/usr/sbin/nologin', 'md-next')
        user = pwd.getpwnam('md-next')
    uid, gid = user.pw_uid, user.pw_gid
    backup = Path(tempfile.mkdtemp(prefix='md-next-privileges-',dir='/root'))
    env_metadata = (ROOT/'backend/.env').stat()
    for name, path in [('backend.service', UNIT), ('environment', ROOT/'backend/.env')]:
        shutil.copy2(path, backup/name);(backup/name).chmod(0o600)
    protect_code()
    LIB.mkdir(mode=0o755, parents=True, exist_ok=True)
    os.chown(LIB, 0, 0);LIB.chmod(0o755)
    for relative in ('app', 'app/services'):
        (LIB/relative).mkdir(mode=0o755, exist_ok=True)
        os.chown(LIB/relative, 0, 0);(LIB/relative).chmod(0o755)
    copies = helper_sources()
    for name, source in copies.items():
        target = LIB/name
        if target.is_symlink(): raise RuntimeError('Unsafe helper destination')
        shutil.copy2(source, target);os.chown(target, 0, 0);target.chmod(0o755 if name == 'privileged-helper.py' else 0o644)
    verify_copies()
    command('/usr/bin/python3',str(LIB/'boot-services.py'))
    command('/usr/bin/python3', str(LIB/'mtproto-runtime.py'), '--prepare-only')
    sudoers = Path('/etc/sudoers.d/md-next')
    sudoers.write_text('md-next ALL=(root) NOPASSWD: /usr/local/lib/md-next/privileged-helper.py ""\n')
    sudoers.chmod(0o440);command('visudo', '-cf', str(sudoers))
    STATE.mkdir(mode=0o755, exist_ok=True)
    if STATE.is_symlink(): raise RuntimeError('Unexpected state directory symlink')
    os.chown(STATE,0,0);STATE.chmod(0o755)
    subprocess.run([str(ROOT/'backend/venv/bin/python'),'-c','from app.services.crypto import machine_id; machine_id()'],cwd=ROOT/'backend',check=True)
    identity = os.open(STATE/'host.key',os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fchown(identity,uid,gid);os.fchmod(identity,0o600)
    finally: os.close(identity)
    data, stage = STATE/'data', STATE/'app-config'
    for path in (data, stage):
        if path.is_symlink(): raise RuntimeError('Unexpected state directory symlink')
        path.mkdir(mode=0o700, exist_ok=True);os.chown(path, uid, gid)
    # API may create journals, but cannot replace the root-owned database with a symlink.
    # SQLite создаёт WAL и SHM рядом с базой. Наследуем группу каталога.
    os.chown(data, 0, gid);data.chmod(0o3770)
    if (data/'md_next.db').is_symlink(): raise RuntimeError('Unexpected data file symlink')
    for original, name in [(Path('/usr/local/etc/xray/config.json'), 'xray.json'), (Path('/etc/amnezia/amneziawg/awg0.conf'), 'awg0.conf')]:
        initial_config(original,stage/name,staging='MDNEXT_MIGRATION_STAGING=1' in (ROOT/'backend/.env').read_text().splitlines())
        descriptor = os.open(stage/name, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            os.fchown(descriptor, uid, gid);os.fchmod(descriptor, 0o600)
        finally:
            os.close(descriptor)
    fake, placeholder = ROOT/'backend/app/static/fake', ROOT/'data/placeholder'
    owned_data(fake, uid, gid, public=True);owned_data(placeholder, uid, gid)
    old_backups = ROOT/'backend/backups'
    owned_data(old_backups, uid, gid)
    owned_data(ROOT/'backend/migrations', uid, gid)
    command('systemctl', 'stop', 'md-next-backend')
    database = ROOT/'backend/md_next.db'
    try:
        if not database.is_symlink():
            with sqlite3.connect(database) as source, sqlite3.connect(data/'md_next.db') as target: source.backup(target)
            os.chown(data/'md_next.db', 0, gid);(data/'md_next.db').chmod(0o660)
            database.rename(backup/'original.db')
            for suffix in ('-wal', '-shm'): Path(str(database)+suffix).unlink(missing_ok=True)
            database.symlink_to(data/'md_next.db')
        elif database.resolve() != data/'md_next.db': raise RuntimeError('Unexpected database symlink')
        os.chown(data/'md_next.db', 0, gid);(data/'md_next.db').chmod(0o660)
        command('/usr/bin/python3',str(LIB/'private-network-setup.py'),'repair-permissions')
        env = ROOT/'backend/.env'
        values = {'MDNEXT_PRIVILEGED_HELPER': '1', 'XRAY_CONFIG_PATH': str(stage/'xray.json'), 'AWG_CONFIG_PATH': str(stage/'awg0.conf')}
        lines = [line for line in env.read_text().splitlines() if line.split('=', 1)[0] not in values]
        env.write_text('\n'.join(lines+[key+'='+value for key, value in values.items()])+'\n')
        os.chown(env, 0, gid);env.chmod(0o640)
        unit = (backup/'backend.service').read_text().replace('User=root', 'User=md-next\nGroup=md-next\nUMask=0077\nEnvironment=PYTHONDONTWRITEBYTECODE=1\nPrivateTmp=true\nProtectHome=true')
        unit = unit.replace(
            'ExecStart=/opt/md-next/backend/venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000\n',
            'ExecStart=/opt/md-next/backend/venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers\n',
        )
        UNIT.write_text(unit)
        route_unit = Path('/etc/systemd/system/xray.service.d/30-md-next-awg-routing.conf')
        route_unit.write_text('[Service]\nExecStartPost=-+/usr/bin/python3 /usr/local/lib/md-next/awg-routing.py --config /usr/local/etc/xray/config.json\n')
        command('systemctl', 'daemon-reload')
        if '--configure-only' not in sys.argv:
            command('systemctl', 'start', 'md-next-backend')
            for attempt in range(60):
                try:
                    with urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2) as response:
                        if response.status == 200: break
                except Exception:
                    pass
                time.sleep(1)
            else:
                raise RuntimeError('Backend did not become ready after privilege migration')
        # These processes import backend code too; reload only owned services.
        command('/usr/bin/python3',str(LIB/'private-network-setup.py'),'refresh-services','--maintenance-held')
        if '--configure-only' in sys.argv:
            ensure_speed_client()
        print('BACKEND_MOVED_TO_MD_NEXT', backup)
    except Exception:
        command('systemctl', 'stop', 'md-next-backend')
        if database.is_symlink() and (backup/'original.db').exists():
            database.unlink();shutil.copy2(backup/'original.db', database)
        shutil.copy2(backup/'environment', ROOT/'backend/.env');shutil.copy2(backup/'backend.service', UNIT)
        os.chown(ROOT/'backend/.env', env_metadata.st_uid, env_metadata.st_gid)
        (ROOT/'backend/.env').chmod(env_metadata.st_mode & 0o777)
        command('systemctl', 'daemon-reload');command('systemctl', 'start', 'md-next-backend')
        raise


if __name__ == '__main__':
    if '--verify-copies' in sys.argv:
        verify_copies()
        print('Helper copies match release')
    else:
        main()
