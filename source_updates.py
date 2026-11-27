#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build repository changes and require installation-specific qualification before activation."""
import argparse,fcntl,json,os,pathlib,shutil,subprocess,urllib.request,uuid
from prepare import source_checkout
from controller_updates import write_private

BUILDER='docker.io/library/golang@sha256:406139dc5f8e5d79c709b8e637a0c1fc5907ed1521964b3ae419d4ecb002560e'
LOG_DIRECTORY=None


def run(args,env=None,timeout=1200):
    result=subprocess.run(args,capture_output=True,env=env,timeout=timeout)
    if LOG_DIRECTORY is not None:
        path=LOG_DIRECTORY/('failed-command-private.log' if result.returncode else 'latest-command-private.log')
        path.write_bytes((result.stdout+result.stderr)[-2*1024**2:]);path.chmod(0o600)
    if result.returncode:raise RuntimeError('Source update command failed; private output suppressed')
    return result.stdout


def update(config,apply=False):
    global LOG_DIRECTORY
    os.umask(0o077)
    root=pathlib.Path(config['stateDirectory']).resolve();root.mkdir(parents=True,mode=0o700,exist_ok=True)
    LOG_DIRECTORY=root/'logs';LOG_DIRECTORY.mkdir(mode=0o700,exist_ok=True)
    with (root/'source-update.lock').open('w') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        repository=config.get('repository','tednv/FerretDB');ref=config.get('ref','main')
        request=urllib.request.Request('https://api.github.com/repos/'+repository+'/commits/'+ref,
            headers={'User-Agent':'ferretdb-fork-update-check'})
        commit=json.load(urllib.request.urlopen(request,timeout=60))['sha']
        receipt=root/'active-source.json'
        if receipt.exists() and json.loads(receipt.read_text()).get('commit')==commit:
            if apply:
                command=config.get('healthCommand')
                if not isinstance(command,list) or not command:raise RuntimeError('Configure healthCommand before source updates')
                run(command,timeout=config.get('hookTimeoutSeconds',1200))
            result={'status':'current','databaseUnchanged':True};write_private(root/'latest-result.json',result);return result
        if shutil.disk_usage(root).free<config.get('minimumFreeMiB',8192)*1024**2:
            raise RuntimeError('Insufficient free space for source build and rollback')
        workspace=root/('candidate-'+commit[:12]+'-'+uuid.uuid4().hex[:8]);workspace.mkdir(mode=0o700)
        source,provenance=source_checkout(repository,commit,workspace)
        # These are database-independent regression checks. The installation's
        # qualification hook then exercises a synthetic application stack.
        run(['docker','run','--rm','--memory','2g','--cpus','2','-v',str(source)+':/src:ro',
            '-w','/src',BUILDER,'sh','-c',
            "go test ./internal/clientconn ./internal/handler ./internal/documentdb/cursor ./internal/mongoerrors -count=1 && go test ./internal/documentdb -run '^TestUniFi' -count=1"])
        image=config.get('imagePrefix','localhost/ferretdb-fork')+':'+commit[:12]
        run(['docker','build','--memory=2g','--cpu-quota=200000','-f',str(source/'compat/deployment/Containerfile'),'-t',image,str(source)])
        environment=dict(os.environ,FERRETDB_CANDIDATE_IMAGE=image,FERRETDB_CANDIDATE_COMMIT=commit)
        for field in ['qualificationCommand']+(['backupCommand','activationCommand','healthCommand'] if apply else []):
            command=config.get(field)
            if not isinstance(command,list) or not command:raise RuntimeError('Configure '+field+' before source updates')
            run(command,env=environment,timeout=config.get('hookTimeoutSeconds',1200))
        if apply:write_private(receipt,dict(provenance,image=image))
        result={'status':'updated' if apply else 'qualified','sourceCommit':commit,'databaseEngineUnchanged':True}
        write_private(root/'latest-result.json',result);return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--config',required=True);parser.add_argument('--apply',action='store_true')
    args=parser.parse_args();config=json.loads(pathlib.Path(args.config).read_text())
    try:print(json.dumps(update(config,args.apply)))
    except Exception as error:
        root=pathlib.Path(config['stateDirectory']).resolve()
        if root.is_dir():write_private(root/'latest-result.json',{'status':'failed','reason':type(error).__name__})
        raise
