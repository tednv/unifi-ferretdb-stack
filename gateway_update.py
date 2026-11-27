#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Replace a gateway and synchronize retained and Portainer stack definitions."""
import argparse,copy,fcntl,http.client,json,os,pathlib,socket,subprocess,uuid
from stack_sync import StackSync,atomic_write


class DockerConnection(http.client.HTTPConnection):
    def connect(self):
        self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        self.sock.settimeout(60);self.sock.connect('/var/run/docker.sock')


def api(method,path,body=None):
    connection=DockerConnection('localhost')
    connection.request(method,path,None if body is None else json.dumps(body),{'Content-Type':'application/json'})
    response=connection.getresponse();raw=response.read();connection.close()
    if response.status>=300:raise RuntimeError('Docker gateway operation rejected')
    return json.loads(raw) if raw else None


def run(*args):
    result=subprocess.run(args,capture_output=True,timeout=120)
    if result.returncode:raise RuntimeError('Gateway command failed; private output suppressed')
    return result.stdout


def inspect(name):return json.loads(run('docker','inspect',name))[0]


def identity(container):
    return {key:container[key] for key in ['Id','Image']} | {
        'Mounts':sorted(container['Mounts'],key=lambda mount:mount['Destination']),
        'startedAt':container['State']['StartedAt']}


def check_health(config):
    result=subprocess.run(config['healthCommand'],capture_output=True,timeout=config.get('healthTimeoutSeconds',300))
    if result.returncode:raise RuntimeError('Gateway health check failed')


def endpoints(container):
    result={}
    for network,details in container['NetworkSettings']['Networks'].items():
        endpoint={}
        if details.get('IPAMConfig'):endpoint['IPAMConfig']=details['IPAMConfig']
        aliases=[a for a in details.get('Aliases') or [] if a not in [container['Id'],container['Id'][:12]]]
        if aliases:endpoint['Aliases']=aliases
        result[network]=endpoint
    return result


def restore_gateway(config,old,rollback,renamed,created,restart_changed):
    name=config['gateway']
    if renamed:
        if created:run('docker','rm','-f',name)
        connected=inspect(rollback)['NetworkSettings']['Networks']
        for network,endpoint in endpoints(old).items():
            if network not in connected:
                api('POST','/networks/'+network+'/connect',{'Container':rollback,'EndpointConfig':endpoint})
        run('docker','rename',rollback,name)
    if restart_changed:
        policy=old['HostConfig']['RestartPolicy'];setting=policy['Name']
        if setting=='on-failure' and policy.get('MaximumRetryCount'):setting+=':'+str(policy['MaximumRetryCount'])
        run('docker','update','--restart='+setting,name)
    if old['State']['Running'] and not inspect(name)['State']['Running']:run('docker','start',name)
    if inspect(name)['Id']!=old['Id']:raise RuntimeError('Previous gateway identity was not restored')
    check_health(config)


def replace_locked(config,stage):
    candidate=os.environ.get('FERRETDB_CANDIDATE_IMAGE')
    if not candidate:raise RuntimeError('Candidate image is required')
    image=json.loads(run('docker','image','inspect',candidate))[0]['Id'];name=config['gateway']
    old=inspect(name);database=identity(inspect(config['postgres']));application=identity(inspect(config['controller']))
    if len({old['Id'],database['Id'],application['Id']})!=3:
        raise RuntimeError('Gateway, PostgreSQL and controller must be distinct containers')
    labels=old['Config'].get('Labels') or {}
    project=labels.get('com.docker.compose.project');service=labels.get('com.docker.compose.service')
    if project and service:
        peers=run('docker','ps','-aq','--no-trunc','--filter','label=com.docker.compose.project='+project,
                  '--filter','label=com.docker.compose.service='+service).decode().split()
        if set(peers)!={old['Id']}:
            raise RuntimeError('Duplicate Compose gateway containers require recovery before update or redeploy')
    sync=StackSync(config,image,stage,
        lambda path:run('docker','compose','-f',str(path),'config','--quiet','--no-interpolate'))
    # Validate all files before stopping anything. Updating the stack file does
    # not invoke Portainer's stack API or redeploy its PostgreSQL service.
    previous=stage/('gateway-before-'+uuid.uuid4().hex+'.json')
    atomic_write(previous,json.dumps(old).encode())
    sync.commit()
    if old['Image']==image:
        changed=bool(sync.written);sync.accept()
        return {'status':'synchronized' if changed else 'current','postgresUnchanged':True,
                'stackDefinitionsSynchronized':True,'gatewayRecreated':False}
    replacement=copy.deepcopy(old['Config']);replacement['Image']=image
    replacement['HostConfig']=copy.deepcopy(old['HostConfig'])
    replacement['NetworkingConfig']={'EndpointsConfig':endpoints(old)}
    rollback=name+'-previous-'+uuid.uuid4().hex[:8]
    renamed=created=restart_changed=False
    try:
        run('docker','update','--restart=no',name);restart_changed=True
        run('docker','stop','--time','30',name)
        run('docker','rename',name,rollback);renamed=True
        for network in old['NetworkSettings']['Networks']:run('docker','network','disconnect',network,rollback)
        api('POST','/containers/create?name='+name,replacement);created=True
        run('docker','start',name);check_health(config)
        if identity(inspect(config['postgres']))!=database or identity(inspect(config['controller']))!=application:
            raise RuntimeError('Application or PostgreSQL changed during gateway update')
        sync.accept()
    except Exception:
        failures=[]
        try:sync.restore(image=old['Image'],finish=False)
        except Exception:failures.append('saved definitions')
        try:restore_gateway(config,old,rollback,renamed,created,restart_changed)
        except Exception:failures.append('gateway')
        if failures:
            raise RuntimeError('Update failed; recovery needed for '+', '.join(failures)+
                               '; private stack journal and rollback copy retained') from None
        sync.journal.unlink(missing_ok=True)
        raise RuntimeError('Gateway update failed; previous gateway and saved stack image restored') from None
    # Compose discovers renamed containers through their ownership labels.
    # Keeping this duplicate lets a later Portainer redeploy select it instead
    # of the accepted gateway. Retain the image and private inspect snapshot.
    try:run('docker','rm',rollback)
    except Exception:
        atomic_write(sync.journal,json.dumps({'recovery':'remove duplicate rollback container',
                                              'container':rollback}).encode())
        raise RuntimeError('Gateway updated; duplicate rollback container cleanup required before redeploy') from None
    return {'status':'updated','postgresUnchanged':True,'controllerUnchanged':True,
            'rollbackImageAndConfigurationRetained':True,'stackDefinitionsSynchronized':True,'gatewayRecreated':True}


def replace(config):
    stage=pathlib.Path(config['stateDirectory'])
    if stage.is_symlink():raise RuntimeError('Gateway state directory cannot be a symlink')
    stage=stage.resolve();stage.mkdir(mode=0o700,parents=True,exist_ok=True)
    if stage.stat().st_mode&0o077:raise RuntimeError('Gateway state directory requires private permissions')
    with (stage/'gateway-update.lock').open('w') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        return replace_locked(config,stage)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--config',required=True)
    args=parser.parse_args();print(json.dumps(replace(json.loads(pathlib.Path(args.config).read_text()))))
