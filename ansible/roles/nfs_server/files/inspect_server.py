"""Check storage and configuration before installing or starting the NFS server."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys


def check_paths(root, config, exports, active):
    share = root / 'srv/kubedev-nfs'
    server_conf = root / 'etc/nfs.conf.d/kubedev.conf'
    export_conf = root / 'etc/exports.d/kubedev.exports'
    for path in (share, server_conf, export_conf, root / 'etc/exports'):
        if path.resolve() != path:
            raise ValueError('Unsafe NFS path')
        if path.parent.exists():
            directory = path.parent.stat()
            if not path.parent.is_dir() or directory.st_uid != root.stat().st_uid or directory.st_mode & 0o022:
                raise ValueError('Untrusted parent directory')

    # Other exports would be affected by changing protocol settings or starting nfsd.
    tables = [root / 'etc/exports']
    if export_conf.parent.exists():
        tables.extend(p for p in export_conf.parent.iterdir() if p != export_conf and p.suffix == '.exports')
    for table in tables:
        if table.is_symlink() or (table.exists() and not table.is_file()):
            raise ValueError('Unsafe export table')
        if table.exists() and any(line.partition('#')[0].strip() for line in table.read_text().splitlines()):
            raise ValueError('Other NFS exports exist')

    for path, expected in ((server_conf, config), (export_conf, exports)):
        if not path.exists():
            continue
        info = path.stat()
        if not path.is_file() or info.st_nlink != 1 or info.st_uid != root.stat().st_uid or info.st_mode & 0o022:
            raise ValueError('Untrusted NFS configuration')
        if path.read_text() != expected:
            raise ValueError('NFS configuration conflict')

    managed = server_conf.exists() and export_conf.exists()
    if share.exists() and (not managed or not share.is_dir()):
        raise ValueError('Existing data directory')
    if active and not (managed and share.exists()):
        raise ValueError('Unmanaged active server')


if __name__ == '__main__':
    settings = json.load(sys.stdin)
    device = Path('/').stat().st_dev
    disk = Path(f'/sys/dev/block/{os.major(device)}:{os.minor(device)}').resolve().name
    if not re.fullmatch(r'nvme\d+n\d+(p\d+)?', disk):
        sys.exit('Expected an NVMe root device')
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        mount = line.split()[4]
        if mount in ('/srv', '/srv/kubedev-nfs') or mount.startswith('/srv/kubedev-nfs/'):
            sys.exit('Unexpected mount under the export')
    service = subprocess.run(['systemctl', 'is-active', 'nfs-server.service'], capture_output=True, text=True)
    if service.returncode not in (0, 3, 4):
        sys.exit('Could not inspect nfs-server.service')
    check_paths(Path('/'), settings['config'], settings['exports'], service.returncode == 0)
