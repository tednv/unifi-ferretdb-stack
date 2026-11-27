#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Private whole-cluster backup and health hooks for controller upgrades."""
import argparse,hashlib,io,json,os,pathlib,subprocess,tarfile,time,uuid


def run(*args, timeout=300):
    result = subprocess.run(args, capture_output=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError('Deployment check failed; command output suppressed')
    return result.stdout


def inspect(name):
    return json.loads(run('docker', 'inspect', name))[0]


def database_command(database, executable, *args):
    command=['docker','exec',database['container']]
    if database.get('runAs'):
        command+=['runuser','-u',database['runAs'],'--']
    binary=str(pathlib.PurePosixPath(database['binDirectory'])/executable) if database.get('binDirectory') else executable
    return command+[binary,*args]


def health(config):
    deadline = time.monotonic() + config.get('startupTimeoutSeconds', 240)
    while time.monotonic() < deadline:
        try:
            controller = inspect(config['controller'])
            assert controller['State']['Running'] and not controller['State'].get('OOMKilled')
            # The caller defines an application-local readiness probe without
            # embedding credentials in this public script.
            run(*config['readinessCommand'], timeout=30)
            for database in config['postgres']:
                query = "SELECT current_setting('fsync')='on' AND current_setting('full_page_writes')='on' AND current_setting('synchronous_commit')='on';"
                result = run(*database_command(database,'psql','-XqAt',
                             '-v', 'ON_ERROR_STOP=1', '-U', database.get('healthUser',database['user']), '-d', 'postgres', '-c', query))
                assert result.strip() == b't'
            for path, expected in config.get('requiredFiles', {}).items():
                assert pathlib.Path(path).read_text().strip() == expected
            return {'healthy': True}
        except (RuntimeError, AssertionError):
            time.sleep(3)
    raise RuntimeError('Controller readiness or database durability check failed')


def backup(config):
    os.umask(0o077)
    root = pathlib.Path(config['backupDirectory']).resolve()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.stat().st_mode & 0o077:
        raise RuntimeError('Backup directory requires private permissions')
    destination = root / ('before-controller-update-' + uuid.uuid4().hex)
    destination.mkdir(mode=0o700)
    controller = inspect(config['controller'])
    (destination / 'controller-private.json').write_text(json.dumps(controller, indent=2))
    # Keep backup output outside the configuration mount to avoid recursion.
    mounts = [m for m in controller['Mounts'] if m['Destination'] in config['backupMountTargets']]
    if len(mounts) != len(config['backupMountTargets']):
        raise RuntimeError('A required persistent application mount is missing')
    for index, mount in enumerate(mounts):
        source = pathlib.Path(mount['Source']).resolve()
        if destination == source or source in destination.parents:
            raise RuntimeError('Backup output cannot be inside an application mount')
        with tarfile.open(destination / ('application-' + str(index) + '.tar'), 'w') as archive:
            archive.add(source, arcname='data')
    for index, database in enumerate(config['postgres']):
        container, user = database['container'], database['user']
        temporary = '/tmp/ferretdb-upgrade-backup-' + uuid.uuid4().hex
        # This directory is unique and outside the database data directory.
        try:
            run(*database_command(database,'pg_basebackup','-U',user,'-D',temporary,
                '--wal-method=stream','--checkpoint=fast','--manifest-checksums=SHA256','--no-password'))
            run(*database_command(database,'pg_verifybackup',temporary))
            # systemd can mount /tmp inside the container's PID namespace;
            # Docker's archive API may see a different path than exec does.
            raw=run('docker','exec',container,'tar','-C',temporary,'-cf','-','.')
            target=destination/('postgres-'+str(index));target.mkdir(mode=0o700)
            with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
                members=archive.getmembers()
                if any(pathlib.PurePosixPath(member.name).is_absolute() or
                       '..' in pathlib.PurePosixPath(member.name).parts or
                       not (member.isfile() or member.isdir()) for member in members):
                    raise RuntimeError('Backup archive contains an unexpected path or file type')
                archive.extractall(target,members=members)
        finally:
            run('docker', 'exec', container, 'rm', '-rf', '--', temporary)
    hashes = {}
    for path in destination.rglob('*'):
        if path.is_file():
            digest = hashlib.sha256()
            with path.open('rb') as stream:
                for block in iter(lambda: stream.read(1048576), b''):
                    digest.update(block)
            hashes[path.relative_to(destination).as_posix()] = digest.hexdigest()
    (destination / 'hashes-private.json').write_text(json.dumps(hashes, indent=2))
    (root / 'latest-backup-private.json').write_text(json.dumps({'path': str(destination), 'verified': True}))
    return {'backupVerified': True}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['health', 'backup'])
    parser.add_argument('--config', required=True)
    arguments = parser.parse_args()
    config = json.loads(pathlib.Path(arguments.config).read_text())
    print(json.dumps({'health': health, 'backup': backup}[arguments.action](config)))
