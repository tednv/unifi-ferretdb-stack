#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Discover, build, qualify and activate supported official OS/Network releases."""
import argparse,copy,hashlib,json,os,pathlib,shutil,subprocess,time,urllib.request,uuid
from vendor_release import latest
from os_candidate import build,bridge_contract,QualificationRequired
from prepare import source_checkout
from controller_updates import update as activate,write_private,bridge_pin
from qualification_stack import Stack
from os_snapshot import prepare as snapshot,restore

def command(args,log,timeout=1800):
 r=subprocess.run(args,capture_output=True,timeout=timeout);pathlib.Path(log).write_bytes((r.stdout+r.stderr)[-2*1024**2:]);pathlib.Path(log).chmod(0o600)
 if r.returncode:raise RuntimeError('OS update hook failed; inspect protected command log')
 return r.stdout

def fingerprint(os_release,network_release,bridge_hash,kit):
 return hashlib.sha256(json.dumps({'os':os_release['sha256'],'network':network_release['sha256'],'bridge':bridge_hash,'recipe':[(kit/n).read_text() for n in ['Containerfile.unifi-os','os-entrypoint.sh','os_candidate.py','LICENSES/ASM-BSD-3-Clause.txt']]},sort_keys=True).encode()).hexdigest()
def source(config,root):
 request=urllib.request.Request('https://api.github.com/repos/'+config['repository']+'/commits/'+config.get('ref','main'),headers={'User-Agent':'ferretdb-os-updates'})
 with urllib.request.urlopen(request,timeout=30) as r:commit=json.load(r)['sha']
 if len(commit)!=40 or any(c not in '0123456789abcdef' for c in commit):raise RuntimeError('Unexpected repository revision')
 dest=root/'sources'/commit;marker=dest/'source-private.json'
 if marker.exists():return pathlib.Path(json.loads(marker.read_text())['path']),commit
 dest.mkdir(mode=0o700,parents=True,exist_ok=True);path,provenance=source_checkout(config['repository'],commit,dest);write_private(marker,dict(provenance,path=str(path)));return path,commit

def qualify(config,candidate,root,os_version):
 lifecycle=json.loads(pathlib.Path(config['labLifecycleConfig']).read_text());canonical=json.loads(pathlib.Path(config['labControllerConfig']).read_text());snapconfig=json.loads(pathlib.Path(config['labSnapshotConfig']).read_text())
 with Stack(lifecycle):
  command(canonical['backupCommand'],root/'lab-backup-private.log',900)
  manifest=snapshot(snapconfig,root/('lab-snapshot-'+uuid.uuid4().hex[:12]))
  settings=copy.deepcopy(canonical);settings.update(candidateImage=candidate['image'],pullCandidate=False,bridgePath=candidate['bridgePath'],candidateEnvironment={'APP_VERSION':os_version},backupCommand=['/bin/true'],preflightCommand=['/bin/true'],rollbackCommand=['/usr/bin/python3',str(pathlib.Path(__file__).with_name('os_snapshot.py')),'restore','--manifest',str(manifest)])
  try:
   # A repeated qualification may resolve to the same deterministic image.
   from gateway_update import inspect
   target=json.loads(subprocess.check_output(['docker','image','inspect',candidate['image']]))[0]['Id']
   if inspect(settings['controller'])['Image']==target:
    subprocess.run(['docker','start',settings['controller']],check=True,capture_output=True);command(settings['healthCommand'],root/'lab-acceptance-private.log',900)
   else:
    activated=activate(settings,True)
    if activated['status'] not in ['updated','current']:raise QualificationRequired('Candidate application did not pass bridge qualification')
   raw=subprocess.check_output(['docker','exec',settings['controller'],'runuser','-u','postgres','--','psql','-XqAt','-d','unifi-network','-c','SHOW server_version_num;'],text=True).strip()
   if int(raw)//10000!=candidate['nativePostgresMajor']:raise QualificationRequired('Native statistics PostgreSQL major changed during qualification')
  except Exception:
   # activate() invokes the snapshot rollback hook on activation failure. If
   # qualification of an unchanged image failed, restore its baseline here.
   if not (manifest.parent/'restored-volumes-private.json').exists():restore(manifest)
   raise
 return {'qualified':True,'syntheticOnly':True,'databaseLifecycleUnchanged':True}

def update(config,apply=False,force=False,seed=False):
 os.umask(0o077);root=pathlib.Path(config['stateDirectory']).resolve();root.mkdir(mode=0o700,parents=True,exist_ok=True)
 if root.stat().st_mode&0o077:raise RuntimeError('Private update directory required')
 def result(value):write_private(root/'latest-result.json',value);return value
 os_release=latest('unifi-os-server','linux-x64');network=latest('unifi',config['networkPlatform']);src,commit=source(config,root);pin,source_hash=bridge_contract(src);kit=pathlib.Path(config['builder']['kitDirectory']);signature=fingerprint(os_release,network,source_hash,kit);active_path=root/'active-release-private.json';active=json.loads(active_path.read_text()) if active_path.exists() else None
 if seed:
  from os_candidate import sha
  installed=json.loads(pathlib.Path(config['controllerConfig']).read_text());current=bridge_pin(installed['bridgePath'])
  if current['application.sha256']!=pin or sha(config['builder']['cachedNetworkPackage'])!=network['sha256']:raise RuntimeError('Existing deployment does not match the release contract')
  raw=subprocess.check_output(['docker','exec',installed['controller'],'dpkg-query','-W','-f=${Version}','unifi'],text=True).strip()
  from gateway_update import inspect
  env=dict(v.split('=',1) for v in inspect(installed['controller'])['Config']['Env'] if '=' in v)
  if raw!=network['version'] or env.get('APP_VERSION')!=os_release['version']:raise RuntimeError('Existing version mismatch')
  write_private(active_path,{'fingerprint':signature,'osVersion':os_release['version'],'networkVersion':network['version'],'sourceCommit':commit,'existingDeploymentVerified':True});return result({'status':'seeded-current','osVersion':os_release['version'],'networkVersion':network['version']})
 if active and active['fingerprint']==signature and not force:
  installed=json.loads(pathlib.Path(config['controllerConfig']).read_text());command(installed['healthCommand'],root/'current-health-private.log',300)
  return result({'status':'current','osVersion':os_release['version'],'networkVersion':network['version'],'sourceCommit':commit,'healthPassed':True})
 failed=root/'held-release-private.json'
 if failed.exists() and json.loads(failed.read_text()).get('fingerprint')==signature and not force:return result({'status':'held','reason':json.loads(failed.read_text())['reason'],'osVersion':os_release['version'],'networkVersion':network['version']})
 if shutil.disk_usage(root).free<config.get('minimumFreeMiB',16384)*1024**2:raise RuntimeError('Insufficient free space for build and rollback')
 work=root/('candidate-'+signature[:12]+'-'+uuid.uuid4().hex[:8]);work.mkdir(mode=0o700)
 try:
  qualified_path=root/'qualified-release-private.json';cached=json.loads(qualified_path.read_text()) if qualified_path.exists() else None;candidate=None
  if cached and cached['fingerprint']==signature and not force:
   from os_candidate import sha
   previous=cached['candidate']
   image=subprocess.run(['docker','image','inspect',previous['image']],capture_output=True)
   if image.returncode==0 and json.loads(image.stdout)[0]['Id']==cached['imageId'] and pathlib.Path(previous['bridgePath']).is_file() and sha(previous['bridgePath'])==cached['bridgeSHA256']:candidate=previous
  if candidate is None:
   candidate=build(config['builder'],os_release,network,src,work);write_private(work/'candidate-private.json',candidate);qualify(config,candidate,work,os_release['version'])
   from os_candidate import sha
   image_id=json.loads(subprocess.check_output(['docker','image','inspect',candidate['image']]))[0]['Id']
   write_private(qualified_path,{'fingerprint':signature,'candidate':candidate,'imageId':image_id,'bridgeSHA256':sha(candidate['bridgePath'])})
  if not apply or active and active['fingerprint']==signature:
   failed.unlink(missing_ok=True)
   return result({'status':'qualified-current' if active and active['fingerprint']==signature else 'qualified','osVersion':os_release['version'],'networkVersion':network['version'],'productionUnrestarted':True,'syntheticQualificationPassed':True})
  canonical=json.loads(pathlib.Path(config['controllerConfig']).read_text());command(canonical['backupCommand'],work/'production-backup-private.log',1200)
  # Record currently online adoption identities before stopping the writer.
  from synthetic_acceptance import Client
  from gateway_update import inspect
  api_config=json.loads(pathlib.Path(config['productionApiConfig']).read_text());container=inspect(canonical['controller']);address=container['NetworkSettings']['Networks'][api_config['network']]['IPAddress'];client=Client({'baseUrl':'https://'+address,'accountFile':api_config['accountFile']});client.login();expected=[]
  for site in client.api('/proxy/network/api/self/sites')['data']:
   expected += [d['mac'] for d in client.api('/proxy/network/api/s/'+site['name']+'/stat/device')['data'] if d.get('adopted') is True and d.get('state')==1]
  api_config['expectedOnlineMacs']=expected;api_path=work/'production-api-health-private.json';write_private(api_path,api_config)
  health=json.loads(pathlib.Path(config['productionHealthConfig']).read_text());health['requiredFiles']={};health['readinessCommand']=['/usr/bin/python3',str(kit/'os_readiness.py'),'--config',str(api_path)];health_path=work/'production-health-private.json';write_private(health_path,health)
  manifest=snapshot(json.loads(pathlib.Path(config['snapshotConfig']).read_text()),work/'production-snapshot')
  settings=copy.deepcopy(canonical);settings.update(candidateImage=candidate['image'],pullCandidate=False,bridgePath=candidate['bridgePath'],candidateEnvironment={'APP_VERSION':os_release['version']},backupCommand=['/bin/true'],preflightCommand=['/bin/true'],rollbackCommand=['/usr/bin/python3',str(pathlib.Path(__file__).with_name('os_snapshot.py')),'restore','--manifest',str(manifest)])
  settings['healthCommand']=['/usr/bin/python3',str(kit/'deployment_checks.py'),'health','--config',str(health_path)]
  activated=activate(settings,True)
  # Keep the operator's manual activation configuration pointed at the newly
  # qualified artifact, without persisting temporary snapshot hook overrides.
  canonical.update(candidateImage=candidate['image'],pullCandidate=False,bridgePath=candidate['bridgePath'],candidateEnvironment={'APP_VERSION':os_release['version']});write_private(pathlib.Path(config['controllerConfig']),canonical)
  write_private(active_path,{'fingerprint':signature,'osVersion':os_release['version'],'networkVersion':network['version'],'sourceCommit':commit,'image':candidate['image']});failed.unlink(missing_ok=True)
  return result({'status':activated['status'],'osVersion':os_release['version'],'networkVersion':network['version'],'syntheticQualificationPassed':True,'backupVerified':True,'databaseUnchanged':activated['databaseUnchanged']})
 except QualificationRequired as e:
  write_private(failed,{'fingerprint':signature,'reason':str(e)});return result({'status':'qualification-required','reason':str(e),'productionUnchanged':True,'osVersion':os_release['version'],'networkVersion':network['version']})
 except Exception as e:
  write_private(failed,{'fingerprint':signature,'reason':type(e).__name__});result({'status':'failed','reason':type(e).__name__,'protectedLogs':str(work)});raise
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--config',required=True);p.add_argument('--apply',action='store_true');p.add_argument('--force-qualification',action='store_true');p.add_argument('--seed-current',action='store_true');a=p.parse_args()
 print(json.dumps(update(json.loads(pathlib.Path(a.config).read_text()),a.apply,a.force_qualification,a.seed_current)))
