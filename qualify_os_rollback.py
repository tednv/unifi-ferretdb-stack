#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise failed controller activation and snapshot recovery in a synthetic lab."""
import argparse,copy,json,os,pathlib,subprocess,uuid
from controller_updates import update,backend_identity,write_private
from gateway_update import inspect
from os_snapshot import prepare
from qualification_stack import Stack
from synthetic_acceptance import ready,sql,TABLES

def run(args):return subprocess.run(args,check=True,capture_output=True,timeout=600)

def inject(config):
    acceptance=config['acceptance'];client=ready(acceptance);name=config['canary']
    client.api('/proxy/network/api/s/default/rest/usergroup',{'name':name,'qos_rate_max_down':1024,'qos_rate_max_up':2048})
    for table in TABLES:
        sql(acceptance,"INSERT INTO stats.%s(timestamp,finalized,name,keys,data) VALUES(now(),true,'%s',ARRAY['synthetic'],decode('a0','hex'));"%(table,name))
    run(['docker','exec',acceptance['controller'],'touch','/data/'+name])
    write_private(pathlib.Path(config['receiptFile']),{'configurationWritten':True,'nativeTablesWritten':4,'fileWritten':True})
    return 17

def test(config):
    os.umask(0o077)
    root=pathlib.Path(config['stateDirectory']);root.mkdir(mode=0o700,parents=True,exist_ok=False)
    lifecycle=json.loads(pathlib.Path(config['lifecycleConfig']).read_text())
    acceptance=json.loads(pathlib.Path(config['acceptanceConfig']).read_text())
    if acceptance.get('syntheticOnly') is not True:raise RuntimeError('Synthetic acknowledgement required')
    canonical=json.loads(pathlib.Path(config['controllerConfig']).read_text())
    snapshot=json.loads(pathlib.Path(config['snapshotConfig']).read_text())
    if canonical['controller']!=lifecycle['controller'] or snapshot['ownerLabel']!=acceptance['requiredOwnerLabel']:raise RuntimeError('Lab configuration scope mismatch')
    name='synthetic-update-rollback-'+uuid.uuid4().hex[:12]
    with Stack(lifecycle):
        client=ready(acceptance)
        if client.api('/proxy/network/api/s/default/stat/device')['data']:raise RuntimeError('Lab contains devices')
        before=inspect(canonical['controller']);backends=backend_identity(canonical['backendContainers'])
        baseline=name+'-baseline'
        for table in TABLES:
            sql(acceptance,"INSERT INTO stats.%s(timestamp,finalized,name,keys,data) VALUES(now(),true,'%s',ARRAY['synthetic',NULL],decode('a0','hex'));"%(table,baseline))
        expected=[sql(acceptance,"SELECT md5(string_agg(t::text,'' ORDER BY timestamp)) FROM stats.%s t WHERE name='%s';"%(table,baseline)) for table in TABLES]
        run(canonical['backupCommand'])
        tag='localhost/unifi-os-rollback-test:'+uuid.uuid4().hex[:12]
        base=tag+'-base';run(['docker','tag',before['Image'],base])
        (root/'Dockerfile').write_text('FROM '+base+'\nLABEL io.ferretdb.synthetic-rollback="'+name+'"\n')
        run(['docker','build','--network','none','-t',tag,str(root)])
        manifest=prepare(snapshot,root/'snapshot')
        injection=root/'injection-private.json';receipt=root/'injected-writes-private.json'
        write_private(injection,{'acceptance':acceptance,'canary':name,'receiptFile':str(receipt)})
        settings=copy.deepcopy(canonical)
        settings.update(candidateImage=tag,pullCandidate=False,backupCommand=['/bin/true'],preflightCommand=['/bin/true'],
            healthCommand=['/usr/bin/python3',str(pathlib.Path(__file__).resolve()),'--inject',str(injection)],
            rollbackCommand=['/usr/bin/python3',str(pathlib.Path(__file__).with_name('os_snapshot.py')),'restore','--manifest',str(manifest)],
            rollbackHealthCommand=['/usr/bin/python3',str(pathlib.Path(__file__).with_name('deployment_checks.py')),'health','--config',snapshot['healthConfig']])
        try:update(settings,True)
        except RuntimeError:
            result=json.loads((pathlib.Path(settings['stateDirectory'])/'latest-result.json').read_text())
            if result.get('status')!='rolled-back':raise
        else:raise RuntimeError('Failed activation was not rejected')
        assert json.loads(receipt.read_text())=={'configurationWritten':True,'nativeTablesWritten':4,'fileWritten':True}
        client=ready(acceptance)
        assert inspect(canonical['controller'])['Image']==before['Image']
        assert backend_identity(canonical['backendContainers'])==backends
        assert not any(x['name']==name for x in client.api('/proxy/network/api/s/default/rest/usergroup')['data'])
        assert subprocess.run(['docker','exec',canonical['controller'],'test','-e','/data/'+name],capture_output=True).returncode==1
        for table,digest in zip(TABLES,expected):
            assert sql(acceptance,"SELECT count(*) FROM stats.%s WHERE name='%s';"%(table,name))=='0'
            assert sql(acceptance,"SELECT md5(string_agg(t::text,'' ORDER BY timestamp)) FROM stats.%s t WHERE name='%s';"%(table,baseline))==digest
            sql(acceptance,"DELETE FROM stats.%s WHERE name='%s';"%(table,baseline))
        restored=json.loads((manifest.parent/'restored-volumes-private.json').read_text())
        assert restored['failedVolumesRetained']
        assert all(subprocess.run(['docker','volume','inspect',m['Name']],capture_output=True).returncode==0 for m in before['Mounts'] if m['Type']=='volume')
        result={'passed':True,'syntheticOnly':True,'injectedFailureAfterWrites':True,'previousImageRestored':True,
            'configurationCanaryRemoved':True,'nativeTablesRestored':4,'fileCanaryRemoved':True,'modernPreserved':True,
            'externalBackendsUnrestarted':True,'failedVolumesRetained':True}
        write_private(root/'result.json',result)
        return result

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--config');p.add_argument('--inject');a=p.parse_args()
    if a.inject:raise SystemExit(inject(json.loads(pathlib.Path(a.inject).read_text())))
    if not a.config:p.error('--config is required')
    print(json.dumps(test(json.loads(pathlib.Path(a.config).read_text()))))
