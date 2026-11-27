#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Qualify controller image updates independently of database lifecycle."""
import argparse,contextlib,datetime,fcntl,hashlib,io,json,os,pathlib,subprocess,tarfile,time,uuid,zipfile


def command(*args, timeout=300):
    result = subprocess.run(args, capture_output=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError('Command failed; details suppressed to protect deployment credentials')
    return result.stdout


def inspect(name):
    return json.loads(command('docker', 'inspect', name))[0]


def application_hash(archive, packaging):
    if packaging == 'os':
        with zipfile.ZipFile(io.BytesIO(archive)) as source:
            archive = source.read('BOOT-INF/lib/internal-dependencies.jar')
    return hashlib.sha256(archive).hexdigest()


def bridge_pin(path):
    with zipfile.ZipFile(path) as source:
        properties = source.read('native-bridge.properties').decode()
    return dict(line.split('=', 1) for line in properties.splitlines() if '=' in line)


def candidate_hash(image, packaging):
    name = 'ferretdb-upgrade-probe-' + uuid.uuid4().hex
    created = False
    try:
        command('docker', 'create', '--name', name, '--network', 'none',
                '--label', 'io.ferretdb.deployment=upgrade-probe',
                '--entrypoint', '/bin/true', image)
        created = True
        path = ('/usr/lib/unifi/lib/ace.jar' if packaging == 'os' else
                '/usr/lib/unifi/lib/internal/internal-dependencies.jar')
        raw = command('docker', 'cp', name + ':' + path, '-')
        with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
            files = [member for member in archive if member.isfile()]
            if len(files) != 1:
                raise RuntimeError('Unexpected candidate application archive')
            return application_hash(archive.extractfile(files[0]).read(), packaging)
    finally:
        if created:
            command('docker', 'rm', '-v', name)


def write_private(path, value):
    temporary = path.with_suffix('.tmp')
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, 'w') as stream:
        json.dump(value, stream, indent=2)
        stream.write('\n')
    temporary.replace(path)


def backend_identity(names):
    result={}
    for name in names:
        container=inspect(name)
        result[name]={'Id':container['Id'],'Image':container['Image'],
                      'Mounts':sorted(container['Mounts'],key=lambda mount:mount['Destination']),
                      'startedAt':container['State']['StartedAt']}
    return result


def hook(config, name):
    args = config.get(name)
    if not isinstance(args, list) or not args or not all(isinstance(x, str) for x in args):
        raise RuntimeError('Configure an argv array for ' + name)
    result = subprocess.run(args, capture_output=True, timeout=config.get('hookTimeoutSeconds', 600))
    log = pathlib.Path(config['stateDirectory']) / (name + '-private.log')
    descriptor = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, 'wb') as stream:
        stream.write((result.stdout + result.stderr)[-2 * 1024 ** 2:])
    if result.returncode:
        failed = log.with_name(name + '-failed-private.log')
        failed.write_bytes(log.read_bytes())
        failed.chmod(0o600)
        raise RuntimeError('Hook failed; inspect protected ' + name + ' log')


def update(config, apply=False):
    if config.get('retired'):
        raise RuntimeError('Retired update configuration; use the production OS update service')
    state = pathlib.Path(config['stateDirectory']).resolve()
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    if state.is_symlink() or state.stat().st_mode & 0o077:
        raise RuntimeError('State directory requires private permissions')
    with (state / 'update.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        current = inspect(config['controller'])
        backends = backend_identity(config['backendContainers'])
        # Pulling an image does not update or stop the running controller.
        if config.get('pullCandidate', True):
            command('docker', 'pull', config['candidateImage'])
        candidate = json.loads(command('docker', 'image', 'inspect', config['candidateImage']))[0]
        environment=dict(value.split('=',1) for value in current.get('Config',{}).get('Env',[]) if '=' in value)
        environment_matches=all(environment.get(key)==value for key,value in config.get('candidateEnvironment',{}).items())
        if candidate['Id'] == current['Image'] and environment_matches and current.get('State',{}).get('Running',True):
            result = {'status': 'current', 'databaseUnchanged': True}
            write_private(state / 'latest-result.json', result)
            return result
        pin = bridge_pin(config['bridgePath'])
        packaging = config.get('packaging', 'standalone')
        if pin.get('packaging') != packaging:
            raise RuntimeError('Bridge packaging does not match the controller')
        actual = candidate_hash(candidate['Id'], packaging)
        if actual != pin['application.sha256']:
            result = {'status': 'qualification-required', 'databaseUnchanged': True,
                      'reason': 'Candidate application build requires bridge and migration qualification'}
            write_private(state / 'latest-result.json', result)
            return result
        if not apply:
            return {'status': 'qualified-image-update', 'databaseUnchanged': True}
        # These hooks are supplied by the installation, use private config and
        # include native statistics. No database service is part of compose up.
        hook(config, 'backupCommand')
        hook(config, 'preflightCommand')
        files = [pathlib.Path(name).resolve() for name in config['composeFiles']]
        original = [json.loads(path.read_text()) for path in files]
        if not all(config['service'] in value['services'] for value in original):
            raise RuntimeError('Controller service missing from saved stack')
        rollback = state / ('before-' + uuid.uuid4().hex + '.json')
        write_private(rollback, {'compose': original, 'controller': current})
        try:
            for path, value in zip(files, original):
                edited = json.loads(json.dumps(value))
                edited['services'][config['service']]['image'] = candidate['Id']
                if config.get('candidateEnvironment'):
                    edited['services'][config['service']].setdefault('environment',{}).update(config['candidateEnvironment'])
                write_private(path, edited)
            command('docker', 'compose', '-f', str(files[0]), 'up', '-d', '--no-deps',
                    '--pull', 'never', config['service'])
            hook(config, 'healthCommand')
            if backend_identity(config['backendContainers']) != backends:
                raise RuntimeError('Database container identity changed during update')
        except Exception:
            for path, value in zip(files, original):
                value['services'][config['service']]['image'] = current['Image']
                write_private(path, value)
            if config.get('rollbackCommand'):
                hook(config,'rollbackCommand')
            else:
                command('docker', 'compose', '-f', str(files[0]), 'up', '-d', '--no-deps',
                        '--pull', 'never', config['service'])
            hook(config, 'rollbackHealthCommand' if config.get('rollbackHealthCommand') else 'healthCommand')
            result = {'status': 'rolled-back', 'databaseUnchanged': backend_identity(config['backendContainers']) == backends}
            write_private(state / 'latest-result.json', result)
            raise RuntimeError('Controller image update failed; previous image restored') from None
        result = {'status': 'updated', 'databaseUnchanged': True}
        write_private(state / 'latest-result.json', result)
        return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True)
    parser.add_argument('--apply', action='store_true')
    arguments = parser.parse_args()
    try:
        print(json.dumps(update(json.loads(pathlib.Path(arguments.config).read_text()), arguments.apply)))
    except Exception as error:
        print(json.dumps({'status': 'failed', 'reason': str(error)}))
        raise SystemExit(1)
