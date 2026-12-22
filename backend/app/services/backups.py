"""Encrypted logical backups. Restore selected application tables transactionally."""
import base64
import hashlib
import json
import os
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from app.services.crypto import NODE_SECRET_PREFIX, decrypt_node_secret, encrypt_node_secret, portable_node_secret

MAGIC = b'MDNEXT1\n'
TABLES = ('nodes', 'clients', 'client_profiles', 'routing_rules', 'settings')
BACKUP_DIR = Path(os.getenv('MD_BACKUP_DIR', 'backups'))
MAX_BYTES = 20 * 1024 * 1024
ENCRYPTED_NODE_REVISIONS = {'0020_encrypt_node_secrets', '0021_bind_node_secrets', '0022_persist_host_identity', '0023_node_transport', '0024_node_reality_domain', '0025_node_hosting_url', '0026_client_traffic_history'}
NODE_CONTROL_DEFAULTS = {
    'transport': 'xray', 'control_token_hash': None, 'control_seen_at': None,
    'control_agent_version': None, 'control_uptime_ms': None, 'control_command_id': None,
    'control_command_deadline': None, 'control_command_result': None, 'control_command_finished_at': None,
}


def instance_id():
    return hashlib.sha256(os.environ['JWT_SECRET_KEY'].encode()).hexdigest()


def cipher(password, salt):
    if len(password) < 12 or len(password) > 256:
        raise ValueError('Пароль копии должен содержать от 12 до 256 символов')
    key = Scrypt(salt=salt, length=32, n=2**14, r=8, p=1).derive(password.encode())
    return Fernet(base64.urlsafe_b64encode(key))


def export_data():
    source = sqlite3.connect('md_next.db')
    snapshot = sqlite3.connect(':memory:')
    try:
        source.backup(snapshot)
        snapshot.row_factory = sqlite3.Row
        revision = snapshot.execute('SELECT version_num FROM alembic_version').fetchone()[0]
        data = {table:[dict(row) for row in snapshot.execute(f'SELECT * FROM {table}')] for table in TABLES}
        for row in data["nodes"]:
            row["secret"] = portable_node_secret(row["secret"])
        # Binding/notification keys must not be revived after restoring an old snapshot.
        data['settings'] = [r for r in data['settings'] if not r['key'].startswith(('notify.', 'telegram.invite.', 'ops.runtime.', 'ops.backup.'))]
        return {'format':1,'revision':revision,'instance':instance_id(), 'created_at':datetime.now(timezone.utc).isoformat(), 'tables':data}
    finally:
        source.close(); snapshot.close()


class BackupTooLarge(ValueError):
    pass


def create_backup(password):
    data = export_data()
    salt = secrets.token_bytes(16)
    blob = MAGIC + salt + cipher(password,salt).encrypt(json.dumps(data,ensure_ascii=False).encode())
    if len(blob)>MAX_BYTES:
        raise BackupTooLarge("Зашифрованная копия превышает 20 МиБ. Используйте полный комплект переноса.")
    BACKUP_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    name = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + secrets.token_hex(4) + '.mdbackup'
    path = BACKUP_DIR/name
    fd = os.open(path, os.O_WRONLY|os.O_CREAT|os.O_EXCL, 0o600)
    with os.fdopen(fd,'wb') as f: f.write(blob)
    meta = {'name':name, 'created_at':data['created_at'], 'size':len(blob), 'counts':{t:len(v) for t,v in data['tables'].items()}}
    path.with_suffix('.json').write_text(json.dumps(meta),encoding='utf-8')
    return meta


def read_backup(blob,password):
    if len(blob)>MAX_BYTES or not blob.startswith(MAGIC):
        raise ValueError('Неверный формат или размер копии (максимум 20 МБ)')
    try:
        plain = cipher(password,blob[len(MAGIC):len(MAGIC)+16]).decrypt(blob[len(MAGIC)+16:])
        data = json.loads(plain)
    except (InvalidToken, ValueError, TypeError):
        raise ValueError('Пароль неверен или копия повреждена') from None
    if data.get('format')!=1 or data.get('instance')!=instance_id():
        raise ValueError('Копия предназначена для другой установки панели')
    if set(data.get('tables',{}))!=set(TABLES):
        raise ValueError('Неполный состав копии')
    # Validate against the current schema before any mutation.
    with sqlite3.connect('md_next.db') as db:
        revision = db.execute('SELECT version_num FROM alembic_version').fetchone()[0]
        source_revision = data.get('revision')
        # В 0027 добавлена только статистика, состав экспортируемых таблиц прежний.
        if revision == '0027_node_metrics':
            revision = '0026_client_traffic_history'
            if source_revision == '0027_node_metrics':
                source_revision = revision
        old_node_secrets = source_revision in {'0019_client_exit_node', '0020_encrypt_node_secrets', '0021_bind_node_secrets'} and revision in ENCRYPTED_NODE_REVISIONS
        old_node_control = revision in {'0023_node_transport', '0024_node_reality_domain', '0025_node_hosting_url', '0026_client_traffic_history'} and source_revision in {'0019_client_exit_node', '0020_encrypt_node_secrets', '0021_bind_node_secrets', '0022_persist_host_identity'}
        old_node_domain = revision in {'0024_node_reality_domain', '0025_node_hosting_url', '0026_client_traffic_history'} and source_revision in {'0019_client_exit_node', '0020_encrypt_node_secrets', '0021_bind_node_secrets', '0022_persist_host_identity', '0023_node_transport'}
        old_node_hosting = revision in {'0025_node_hosting_url','0026_client_traffic_history'} and source_revision in (ENCRYPTED_NODE_REVISIONS | {'0019_client_exit_node'})-{'0025_node_hosting_url','0026_client_traffic_history'}
        traffic_history_upgrade = revision == '0026_client_traffic_history' and source_revision == '0025_node_hosting_url'
        if source_revision != revision and not old_node_secrets and not old_node_control and not old_node_domain and not old_node_hosting and not traffic_history_upgrade:
            raise ValueError('Версия схемы копии не совпадает с текущей')
        for table,rows in data['tables'].items():
            columns = {r[1] for r in db.execute(f'PRAGMA table_info({table})')}
            if table == 'nodes' and old_node_control:
                columns -= NODE_CONTROL_DEFAULTS.keys()
            if table == 'nodes' and old_node_hosting:
                columns.discard('hosting_url')
            if table == 'nodes' and old_node_domain:
                columns.discard('reality_server_name')
            if not isinstance(rows,list) or any(not isinstance(r,dict) or set(r)!=columns for r in rows):
                raise ValueError('Структура копии повреждена')
    if old_node_control:
        for row in data['tables']['nodes']:
            row.update(NODE_CONTROL_DEFAULTS)
    if old_node_hosting:
        for row in data['tables']['nodes']:
            row['hosting_url'] = None
    if old_node_domain:
        for row in data['tables']['nodes']:
            row['reality_server_name'] = None
    if revision in ENCRYPTED_NODE_REVISIONS:
        for row in data['tables']['nodes']:
            stored = row['secret']
            plain = decrypt_node_secret(stored)
            if plain:
                row['secret'] = encrypt_node_secret(plain)
    if revision in {'0023_node_transport', '0024_node_reality_domain', '0025_node_hosting_url','0026_client_traffic_history'}:
        # Restoring an older snapshot must never revive a revoked agent key or
        # replay an old command. Re-pair restored agents with a fresh invitation.
        for row in data['tables']['nodes']:
            row.update({key: value for key, value in NODE_CONTROL_DEFAULTS.items() if key != 'transport'})
    return data


def list_backups():
    result=[]
    for path in BACKUP_DIR.glob('*.json'):
        try:
            meta=json.loads(path.read_text(encoding='utf-8'))
            if (BACKUP_DIR/meta['name']).is_file(): result.append(meta)
        except (ValueError,KeyError,OSError): pass
    return sorted(result,key=lambda r:r['created_at'],reverse=True)
