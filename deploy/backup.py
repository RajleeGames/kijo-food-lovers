"""Online SQLite backup plus current branding photo archive. No automatic deletion."""
import os
import sqlite3
import tarfile
from datetime import datetime, timezone
from pathlib import Path

db = Path(os.environ['KIJO_DB_PATH'])
media = Path(os.environ['KIJO_MEDIA_ROOT'])
dest = Path('/var/backups/kijo-food-lovers')
stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
tmp = dest / (stamp + '.sqlite3.tmp')
with sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True) as source:
    with sqlite3.connect(tmp) as target:
        source.backup(target)
        if target.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise RuntimeError('Backup integrity check failed')
tmp.chmod(0o600)
tmp.rename(dest / (stamp + '.sqlite3'))
archive = dest / (stamp + '-media.tar.gz.tmp')
with tarfile.open(archive, 'w:gz') as tar:
    if media.exists():
        tar.add(media, arcname='media')
archive.chmod(0o600)
archive.rename(dest / (stamp + '-media.tar.gz'))
print('KIJO backup completed:', stamp)
