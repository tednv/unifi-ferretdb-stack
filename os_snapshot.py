#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Quiesced OS snapshots and rollback into new volumes, retaining failed-update data."""
import argparse,copy,hashlib,json,os,pathlib,re,subprocess,tarfile,time,urllib.parse,uuid
from gateway_update import inspect,identity
from stack_sync import atomic_write
DESTINATIONS={'/data','/persistent','/var/log','/srv','/var/lib/unifi','/var/lib/mongodb','/etc/rabbitmq/ssl'}
def run(args,data=None,timeout=600):
 r=subprocess.run(args,input=data,capture_output=True,timeout=timeout)
 if r.returncode:raise RuntimeError('OS snapshot operation failed; protected deployment state retained')
 return r.stdout
def stop(name):
 if inspect(name)['State']['Running']:
  run(['docker','kill','--signal=SIGRTMIN+3',name]);deadline=time.monotonic()+90
  while inspect(name)['State']['Running'] and time.monotonic()<deadline:time.sleep(1)
  if inspect(name)['State']['Running']:run(['docker','stop','--time','10',name])
def hash_file(p):
 with pathlib.Path(p).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()
def mongo_config(config,stage):
 uri=pathlib.Path(config['mongoUriFile']).read_text().strip();parsed=urllib.parse.urlsplit(uri);main=parsed.path.strip('/')
 if not re.fullmatch('[A-Za-z0-9_-]+',main) or main in ['admin','local','config']:raise RuntimeError('Unsafe Network namespace')
 expected=[main,main+'_stat',main+'_audit']
 if config['mongoDatabases']!=expected:raise RuntimeError('Namespace scope mismatch')
 value={'uri':urllib.parse.urlunsplit(('mongodb',urllib.parse.quote(urllib.parse.unquote(parsed.username),safe='')+'@127.0.0.1:27017','/',parsed.query,'')),'password':urllib.parse.unquote(parsed.password)}
 atomic_write(stage/'mongo-private.json',json.dumps(value).encode());return value

def prepare(config,stage):
 stage=pathlib.Path(stage);stage.mkdir(mode=0o700,parents=True,exist_ok=False)
 container=inspect(config['controller'])
 if container['Config'].get('Labels',{}).get('io.ferretdb.deployment')!=config['ownerLabel']:raise RuntimeError('OS snapshot owner mismatch')
 mounts=[m for m in container['Mounts'] if m['Destination'] in DESTINATIONS]
 if {m['Destination'] for m in mounts}!=DESTINATIONS or any(m['Type']!='volume' for m in mounts):raise RuntimeError('Expected dedicated OS named volumes')
 files={str(pathlib.Path(p)):json.loads(pathlib.Path(p).read_text()) for p in config['composeFiles']}
 before={n:identity(inspect(n)) for n in config['backendContainers']};manifest={'config':config,'container':container,'compose':files,'volumes':[],'backends':before,'archives':{}}
 try:
  run(['docker','exec',config['controller'],'systemctl','stop','unifi']);mongo_config(config,stage)
  for name in config['mongoDatabases']:
   archive=stage/(name+'.archive.gz')
   run(['docker','run','--rm','--network','container:'+config['gateway'],'--memory','512m','--cpus','1','-v',str(stage)+':/work','--entrypoint','mongodump',config['mongoToolsImage'],'--config=/work/mongo-private.json','--db='+name,'--gzip','--archive=/work/'+archive.name])
   archive.chmod(0o600);manifest['archives'][archive.name]=hash_file(archive)
  stop(config['controller'])
  for i,m in enumerate(mounts):
   source=pathlib.Path(m['Source']);actual=json.loads(run(['docker','volume','inspect',m['Name']]))[0]
   if source.resolve()!=pathlib.Path(actual['Mountpoint']).resolve() or not source.is_dir():raise RuntimeError('OS volume source changed')
   archive=stage/('volume-'+str(i)+'.tar')
   with archive.open('xb') as stream:
    os.chmod(archive,0o600)
    with tarfile.open(fileobj=stream,mode='w') as tar:tar.add(source,arcname='.')
   manifest['volumes'].append({'name':m['Name'],'source':str(source),'destination':m['Destination'],'archive':archive.name,'sha256':hash_file(archive)})
  if {n:identity(inspect(n)) for n in config['backendContainers']}!=before:raise RuntimeError('External database changed during snapshot')
  atomic_write(stage/'manifest-private.json',json.dumps(manifest,indent=2).encode());return stage/'manifest-private.json'
 except Exception:
  if not inspect(config['controller'])['State']['Running']:run(['docker','start',config['controller']])
  else:run(['docker','exec',config['controller'],'systemctl','start','unifi'])
  raise

def restore(manifest_path):
 manifest_path=pathlib.Path(manifest_path).resolve();stage=manifest_path.parent;m=json.loads(manifest_path.read_text());config=m['config']
 for entry in m['volumes']:
  if hash_file(stage/entry['archive'])!=entry['sha256']:raise RuntimeError('OS rollback snapshot checksum mismatch')
 for name,digest in m['archives'].items():
  if hash_file(stage/name)!=digest:raise RuntimeError('Mongo rollback snapshot checksum mismatch')
 if {n:identity(inspect(n)) for n in config['backendContainers']}!=m['backends']:raise RuntimeError('External database changed; automatic restore refused')
 stop(config['controller']);restored={};new_sources={}
 for i,entry in enumerate(m['volumes']):
  name='ferretdb-os-restore-'+uuid.uuid4().hex[:12]+'-'+str(i)
  run(['docker','volume','create','--label','io.ferretdb.deployment=os-update-rollback',name]);target=pathlib.Path(json.loads(run(['docker','volume','inspect',name]))[0]['Mountpoint'])
  if any(target.iterdir()):raise RuntimeError('Rollback volume is not empty')
  with tarfile.open(stage/entry['archive'],'r:') as tar:
   members=tar.getmembers()
   for member in members:
    path=pathlib.PurePosixPath(member.name)
    if path.is_absolute() or '..' in path.parts or member.isdev():raise RuntimeError('Unsafe rollback archive member')
    if member.islnk() and (pathlib.PurePosixPath(member.linkname).is_absolute() or '..' in pathlib.PurePosixPath(member.linkname).parts):raise RuntimeError('Unsafe rollback hard link')
   # Self-created, checksum-verified snapshots preserve runtime symlinks and owners.
   tar.extractall(target,members=members)
  restored[entry['name']]=name;new_sources[entry['source']]=str(target)
 value=mongo_config(config,stage)
 # Drop only the three scoped application namespaces, including any collections
 # introduced by the failed candidate, then restore their consistent exports.
 # Avoid URI parsing ambiguity: supply separate username and authenticated URI.
 parsed=urllib.parse.urlsplit(value['uri']);auth_uri=urllib.parse.urlunsplit(('mongodb',parsed.netloc.split('@')[0]+':'+urllib.parse.quote(value['password'],safe='')+'@'+parsed.netloc.split('@')[1],'/',parsed.query,''))
 atomic_write(stage/'restore-auth-private.json',json.dumps({'uri':auth_uri}).encode())
 script="const fs=require('fs');const c=JSON.parse(fs.readFileSync('/work/restore-auth-private.json'));const n=new Mongo(c.uri);for(const d of "+json.dumps(config['mongoDatabases'])+"){if(n.getDB(d).runCommand({dropDatabase:1}).ok!==1)quit(3)}"
 atomic_write(stage/'restore-private.js',script.encode())
 try:
  run(['docker','run','--rm','--network','container:'+config['gateway'],'--memory','512m','-v',str(stage)+':/work:ro','--entrypoint','mongosh',config['mongoToolsImage'],'--quiet','--nodb','--file','/work/restore-private.js'])
 finally:
  (stage/'restore-auth-private.json').unlink(missing_ok=True);(stage/'restore-private.js').unlink(missing_ok=True)
 for name in config['mongoDatabases']:
  run(['docker','run','--rm','--network','container:'+config['gateway'],'--memory','512m','-v',str(stage)+':/work:ro','--entrypoint','mongorestore',config['mongoToolsImage'],'--config=/work/mongo-private.json','--gzip','--stopOnError','--archive=/work/'+name+'.archive.gz'])
 for filename,original in m['compose'].items():
  document=copy.deepcopy(original)
  project=document.get('name') or m['container']['Config']['Labels']['com.docker.compose.project']
  for key,volume in list(document.get('volumes',{}).items()):
   actual=(volume or {}).get('name') or project+'_'+key
   if actual in restored:document['volumes'][key]={'name':restored[actual],'external':True}
  atomic_write(pathlib.Path(filename),json.dumps(document,indent=2).encode())
 health_path=pathlib.Path(config['healthConfig']);health=json.loads(health_path.read_text());updated={}
 for path,expected in health.get('requiredFiles',{}).items():
  for old,new in new_sources.items():
   if path==old or path.startswith(old+'/'):path=new+path[len(old):];break
  updated[path]=expected
 health['requiredFiles']=updated;atomic_write(health_path,json.dumps(health,indent=2).encode())
 run(['docker','compose','-f',config['composeFiles'][0],'up','-d','--no-deps','--pull','never',config['service']])
 if {n:identity(inspect(n)) for n in config['backendContainers']}!=m['backends']:raise RuntimeError('External database changed during rollback')
 atomic_write(stage/'restored-volumes-private.json',json.dumps({'volumes':restored,'failedVolumesRetained':True,'externalDatabasesUnrestarted':True},indent=2).encode())
 return {'restored':True,'failedVolumesRetained':True,'externalDatabasesUnrestarted':True}
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('action',choices=['restore']);p.add_argument('--manifest',required=True);a=p.parse_args();print(json.dumps(restore(a.manifest)))
