"""Check storage and configuration before installing or starting the NFS server."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys


def check_paths(root, config, exports, active, oauth_exports, adding=''):
    share = root / 'srv/kubedev-nfs'
    oauth = root / 'srv/kubedev-oauth'
    server_conf = root / 'etc/nfs.conf.d/kubedev.conf'
    export_conf = root / 'etc/exports.d/kubedev.exports'
    oauth_conf = root / 'etc/exports.d/kubedev-oauth.exports'
    for path in (share, oauth, server_conf, export_conf, oauth_conf, root / 'etc/exports'):
        if path.resolve() != path:
            raise ValueError('Unsafe NFS path')
        if path.parent.exists():
            directory = path.parent.stat()
            if not path.parent.is_dir() or directory.st_uid != root.stat().st_uid or directory.st_mode & 0o022:
                raise ValueError('Untrusted parent directory')

    # Other exports would be affected by changing protocol settings or starting nfsd.
    tables = [root / 'etc/exports']
    if export_conf.parent.exists():
        tables.extend(p for p in export_conf.parent.iterdir()
                      if p not in (export_conf, oauth_conf) and p.suffix == '.exports')
    for table in tables:
        if table.is_symlink() or (table.exists() and not table.is_file()):
            raise ValueError('Unsafe export table')
        if table.exists() and any(line.partition('#')[0].strip() for line in table.read_text().splitlines()):
            raise ValueError('Other NFS exports exist')

    for path, expected in ((server_conf, config), (export_conf, exports), (oauth_conf, oauth_exports)):
        if not path.exists():
            continue
        info = path.stat()
        if not path.is_file() or info.st_nlink != 1 or info.st_uid != root.stat().st_uid or info.st_mode & 0o022:
            raise ValueError('Untrusted NFS configuration')
        # A retry may find one of the files already extended for this exact worker.
        allowed = {expected}
        if adding and path != server_conf:
            allowed.add(re.sub(r' ' + re.escape(adding) + r'\([^)]+\)', '', expected))
        if path.read_text() not in allowed:
            raise ValueError('NFS configuration conflict')

    managed = server_conf.exists() and export_conf.exists()
    if share.exists() and (not managed or not share.is_dir()):
        raise ValueError('Existing data directory')
    if active and not (managed and share.exists()):
        raise ValueError('Unmanaged active server')
    if oauth.exists() or oauth_conf.exists():
        if not (managed and share.exists() and oauth_conf.exists() and oauth.is_dir()):
            raise ValueError('Unmanaged OAuth path or missing export')
        info = oauth.stat()
        if (info.st_uid, info.st_gid, info.st_mode & 0o7777) != (33, 33, 0o700):
            raise ValueError('Unexpected OAuth directory ownership or permissions')
    return oauth_conf.exists()


def check_live(exports, clients, adding=''):
    """Require each managed host exactly once per share, except during an interrupted expansion."""
    shares = {'/srv/kubedev-nfs': 'rw', '/srv/kubedev-oauth': 'ro'}
    found = {share: set() for share in shares}
    for line in exports.splitlines():
        share, options = line.split()
        host, _, flags = options.partition('(')
        if share not in shares or host in found[share] or host not in clients or not flags.endswith(')'):
            raise ValueError('Unexpected NFS client or path')
        flags = set(flags[:-1].split(','))
        if (flags & {'ro', 'rw'} != {shares[share]}
                or flags & {'no_root_squash', 'all_squash', 'async', 'insecure'}
                or any(f.startswith(('anonuid=', 'anongid=')) and not f.endswith('=65534') for f in flags)
                or not {'root_squash', 'sync', 'no_subtree_check'} <= flags):
            raise ValueError('Unexpected export options')
        found[share].add(host)
    required = set(clients) - {adding}
    for path, enabled in found.items():
        if path == '/srv/kubedev-oauth' and not enabled and len(clients) == 1:
            continue
        if not required <= enabled:
            raise ValueError('Missing managed export')
    return found


if __name__ == '__main__':
    settings = json.load(sys.stdin)
    device = Path('/').stat().st_dev
    disk = Path(f'/sys/dev/block/{os.major(device)}:{os.minor(device)}').resolve().name
    if not re.fullmatch(r'nvme\d+n\d+(p\d+)?', disk):
        sys.exit('Expected an NVMe root device')
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        mount = line.split()[4]
        if mount == '/srv' or re.match(r'^/srv/kubedev-(nfs|oauth)(/|$)', mount):
            sys.exit('Unexpected mount under the export')
    service = subprocess.run(['systemctl', 'is-active', 'nfs-server.service'], capture_output=True, text=True)
    if service.returncode not in (0, 3, 4):
        sys.exit('Could not inspect nfs-server.service')
    active = service.returncode == 0
    adding = settings['adding']
    configured = check_paths(Path('/'), settings['config'], settings['exports'], active, settings['oauth'], adding)
    if len(settings['clients']) > 1 and not (configured and active):
        sys.exit('Expected both existing managed exports')
    if settings['check_live']:
        if not active:
            sys.exit('Expected a running NFS server')
        table = subprocess.check_output(['/usr/sbin/exportfs', '-s'], text=True)
        found = check_live(table, settings['clients'], adding)
        exported = bool(found['/srv/kubedev-oauth'])
        if exported and not configured:
            sys.exit('Unexpected active OAuth export')
        if settings['verify'] and configured != exported:
            sys.exit('Missing active OAuth export')
        print(json.dumps({'configured': configured, 'exported': exported,
                          'missing': [path for path, clients in found.items() if adding and adding not in clients]}))
