# SPDX-License-Identifier: GPL-3.0-or-later
"""Transactional image synchronization for generated and Portainer JSON stack files."""
import json,os,pathlib,stat,tempfile,uuid


def atomic_write(path, content, mode=0o600, owner=None):
    """Replace a file on its own filesystem without exposing a partial write."""
    descriptor, temporary = tempfile.mkstemp(prefix='.gateway-sync-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
            os.fchmod(stream.fileno(), mode)
            if owner and hasattr(os, 'fchown'):
                os.fchown(stream.fileno(), *owner)
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class StackSync:
    """Change only the gateway image and preserve concurrent external edits."""
    def __init__(self, config, image, stage, validate):
        self.stage = stage
        self.service = config.get('gatewayService', 'gateway')
        self.image = image
        self.validate = validate
        self.entries = []
        self.written = []
        self.journal = stage / 'active-stack-sync.json'
        if self.journal.exists():
            raise RuntimeError('A previous stack synchronization needs recovery; inspect the private journal')
        portainer = config.get('portainerStackFiles', [])
        retained = config.get('composeFiles', [])
        if config.get('stackMode', 'portainer-file') not in ['portainer-file', 'compose-only']:
            raise RuntimeError('Only file-backed Portainer stacks and unmanaged Compose stacks are supported')
        if config.get('stackMode', 'portainer-file') == 'portainer-file' and not portainer:
            raise RuntimeError('Configure portainerStackFiles before gateway updates')
        if not retained:
            raise RuntimeError('Configure composeFiles before gateway updates')
        if not isinstance(portainer, list) or not isinstance(retained, list):
            raise RuntimeError('Stack file settings must be lists of absolute paths')
        for name in dict.fromkeys(retained + portainer):
            path = pathlib.Path(name)
            if not path.is_absolute() or path.is_symlink():
                raise RuntimeError('Stack paths must be absolute regular files, not symlinks')
            info = path.stat()
            if not stat.S_ISREG(info.st_mode):
                raise RuntimeError('Stack paths must identify regular files')
            before = path.read_bytes()
            try:
                document = json.loads(before)
                gateway = document['services'][self.service]
                if not isinstance(gateway, dict) or not isinstance(gateway['image'], str):
                    raise ValueError()
                if gateway.get('container_name', config['gateway']) != config['gateway']:
                    raise ValueError()
            except (ValueError, KeyError, TypeError):
                raise RuntimeError('Expected a generated JSON stack containing the configured gateway service') from None
            updated = json.loads(json.dumps(document))
            updated['services'][self.service]['image'] = image
            after = (json.dumps(updated, indent=2) + '\n').encode()
            # Avoid formatting-only changes when the saved image already matches.
            if gateway['image'] == image:
                after = before
            entry = {'path': path, 'before': before, 'after': after,
                     'mode': stat.S_IMODE(info.st_mode), 'owner': (info.st_uid, info.st_gid)}
            self.entries.append(entry)
            self._validate(entry, after)
        backup = stage / ('stack-before-' + uuid.uuid4().hex + '.json')
        atomic_write(backup, json.dumps({str(e['path']): e['before'].decode() for e in self.entries}, indent=2).encode())
        self.backup = backup

    def _validate(self, entry, content):
        descriptor, name = tempfile.mkstemp(prefix='.gateway-validate-', suffix='.json', dir=entry['path'].parent)
        try:
            with os.fdopen(descriptor, 'wb') as stream:
                stream.write(content)
            self.validate(pathlib.Path(name))
        finally:
            os.unlink(name)

    def commit(self):
        atomic_write(self.journal, json.dumps({'phase': 'synchronizing', 'backup': str(self.backup),
                     'image': self.image, 'files': [str(e['path']) for e in self.entries]}, indent=2).encode())
        try:
            for entry in self.entries:
                if entry['path'].is_symlink() or entry['path'].read_bytes() != entry['before']:
                    raise RuntimeError('Stack definition changed concurrently; update refused')
                if entry['before'] != entry['after']:
                    atomic_write(entry['path'], entry['after'], entry['mode'], entry['owner'])
                    self.written.append(entry)
            self.verify()
        except Exception:
            self.restore()
            raise

    def verify(self):
        for entry in self.entries:
            if entry['path'].is_symlink() or entry['path'].read_bytes() != entry['after']:
                raise RuntimeError('Saved stack verification failed; update not accepted')

    def restore(self, image=None, finish=True):
        failed = False
        for entry in reversed(self.entries if image else self.written):
            # Do not overwrite a user's edit made during the update.
            if entry['path'].is_symlink() or entry['path'].read_bytes() != entry['after']:
                failed = True
                continue
            content = entry['before']
            if image:
                original = json.loads(content)
                original['services'][self.service]['image'] = image
                content = (json.dumps(original, indent=2) + '\n').encode()
            atomic_write(entry['path'], content, entry['mode'], entry['owner'])
        if failed:
            raise RuntimeError('Concurrent stack edit preserved; saved-stack recovery requires the private backup')
        if finish:
            self.journal.unlink(missing_ok=True)

    def accept(self):
        self.verify()
        self.journal.unlink()
