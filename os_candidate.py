#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build an OS candidate from official artifacts and the repo's pinned bridge sources."""
import ast,hashlib,io,json,pathlib,re,shutil,subprocess,tarfile,urllib.request,uuid,zipfile
from vendor_release import latest,download,sha,extract_oci,docker_archive
ASM_URL='https://repo.maven.apache.org/maven2/org/ow2/asm/asm/9.9/asm-9.9.jar'
ASM_LICENSE_SHA='337e92fd361effe495d03978a34a3cd44681a63b8329adfd99c8996b306b2a8c'
ASM_SHA='03d99a74ad1ee5c71334ef67437f4ef4fe3488caa7c96d8645abc73c8e2017d4'
class QualificationRequired(RuntimeError):pass

def run(args,log,timeout=1800):
 r=subprocess.run(args,capture_output=True,timeout=timeout)
 pathlib.Path(log).write_bytes((r.stdout+r.stderr)[-2*1024**2:]);pathlib.Path(log).chmod(0o600)
 if r.returncode:raise RuntimeError('Candidate build failed; inspect protected build log')
 return r.stdout

def image_file(image,name):
 probe='unifi-candidate-probe-'+uuid.uuid4().hex
 subprocess.run(['docker','create','--name',probe,'--network','none','--entrypoint','/bin/true',image],check=True,capture_output=True)
 try:
  r=subprocess.run(['docker','cp','-L',probe+':'+name,'-'],capture_output=True)
  if r.returncode:return None
  with tarfile.open(fileobj=io.BytesIO(r.stdout)) as tar:
   member=next(m for m in tar if m.isfile());return tar.extractfile(member).read()
 finally:subprocess.run(['docker','rm','-v',probe],check=True,capture_output=True)

def bridge_contract(source):
 p=source/'compat/unifi';tree=ast.parse((p/'build_bridge.py').read_text());pins=None
 for node in tree.body:
  if isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='PINS' for t in node.targets):pins=ast.literal_eval(node.value)
 if not pins or not re.fullmatch('[0-9a-f]{64}',pins.get('os','')):raise QualificationRequired('Repository OS bridge contract is missing')
 digest=hashlib.sha256()
 for name in ['NativeStatisticsBridgeAgent.java','NativeStatisticsSupport.java']:digest.update((p/name).read_bytes())
 digest.update(pins['os'].encode());return pins['os'],digest.hexdigest()

def package_bridge(work,source,pin,license_path):
 work=pathlib.Path(work);source=pathlib.Path(source);classes=work/'classes';asm=work/'asm.jar'
 notice=pathlib.Path(license_path).read_bytes()
 if hashlib.sha256(notice).hexdigest()!=ASM_LICENSE_SHA:raise RuntimeError('ASM license notice is missing or changed')
 def put(z,name,data):z.writestr(zipfile.ZipInfo(name,(1980,1,1,0,0,0)),data,compress_type=zipfile.ZIP_DEFLATED)
 with zipfile.ZipFile(work/'native-statistics-bridge.jar','w') as out:
  put(out,'META-INF/LICENSE-ASM.txt',notice)
  put(out,'META-INF/MANIFEST.MF','Manifest-Version: 1.0\nPremain-Class: compat.unifi.NativeStatisticsBridgeAgent\n\n');put(out,'native-bridge.properties','application.sha256='+pin+'\npackaging=os\n')
  for path in sorted(classes.rglob('*.class')):put(out,path.relative_to(classes).as_posix(),path.read_bytes())
  with zipfile.ZipFile(asm) as az:
   for name in az.namelist():
    if name.startswith('org/objectweb/asm/') and name.endswith('.class'):put(out,name,az.read(name))
  for name in ['LICENSE','NOTICE']:
   if (source/name).is_file():put(out,'META-INF/'+name+'-FerretDB',(source/name).read_bytes())

def base_image(config,release,work):
 known=config.get('baseImages',{}).get(release['version'])
 if known and known['installerSHA256']==release['sha256']:
  identity=json.loads(subprocess.check_output(['docker','image','inspect',known['image']]))[0]['Id']
  tag='localhost/unifi-os-base-pin:'+identity.split(':')[1][:24]
  run(['docker','tag',identity,tag],work/'base-pin-private.log')
  return tag
 installer=download(release,work/'os-installer.bin');oci=extract_oci(installer,work/'vendor-oci.tar');tag='localhost/unifi-os-vendor:'+release['version'];docker_archive(oci,work/'vendor-docker.tar',tag)
 run(['docker','load','-i',str(work/'vendor-docker.tar')],work/'base-load-private.log')
 template=config.get('runtimeTemplateImage');context=work/'base-context';context.mkdir()
 names=[]
 if template:
  for name in ['uos-entrypoint.sh','uos-logs.cjs']:
   body=image_file(template,'/root/'+name)
   if body is not None:(context/name).write_bytes(body);names.append(name)
 else:
  shutil.copyfile(pathlib.Path(config['kitDirectory'])/'os-runtime-entrypoint.sh',context/'uos-entrypoint.sh');names.append('uos-entrypoint.sh')
 if 'uos-entrypoint.sh' not in names:raise QualificationRequired('Runtime entrypoint template missing')
 text='FROM '+tag+'\n'+''.join('COPY '+n+' /root/'+n+'\n' for n in names)+'RUN chmod 755 /root/uos-entrypoint.sh\nSTOPSIGNAL SIGRTMIN+3\nENTRYPOINT ["/root/uos-entrypoint.sh"]\n'
 (context/'Dockerfile').write_text(text);image='localhost/unifi-os-base:'+release['version']+'-'+release['sha256'][:12]
 run(['docker','build','--memory=1g','--cpu-quota=100000','-t',image,str(context)],work/'base-build-private.log')
 return image

def bootstrap(source,work,kit):
 """Build a fresh OS controller without an existing image or bridge directory."""
 config={'kitDirectory':str(kit),'jdkImage':'eclipse-temurin@sha256:238468a6b1e411e775bf264e639189a938eb0e887f16a2dea027c854c616b4f1',
         'nativePostgresMajor':14,'minimumFreeMiB':16384,'cachedNetworkPackage':str(work/'unused-cache.deb')}
 work=pathlib.Path(work);work.mkdir(mode=0o700)
 if shutil.disk_usage(work).free<config['minimumFreeMiB']*1024**2:raise RuntimeError('At least 16 GiB free is required for OS preparation')
 os_release=latest('unifi-os-server','linux-x64');base=base_image(config,os_release,work)
 info=image_file(base,'/etc/os-release').decode();match=re.search(r'^VERSION_ID="?(\d+)',info,re.M)
 if not match:raise QualificationRequired('Unable to determine the OS package platform')
 network=latest('unifi','uos-deb'+match[1]+'-amd64')
 config['baseImages']={os_release['version']:{'image':base,'installerSHA256':os_release['sha256']}}
 candidate=build(config,os_release,network,source,work/'controller')
 return dict(candidate,osRelease=os_release,networkRelease=network)

def build(config,os_release,network_release,source,work):
 work=pathlib.Path(work);work.mkdir(mode=0o700,parents=True,exist_ok=True)
 if shutil.disk_usage(work).free<config.get('minimumFreeMiB',16384)*1024**2:raise RuntimeError('Insufficient free space for candidate and rollback')
 base=base_image(config,os_release,work)
 os_info=image_file(base,'/etc/os-release').decode();match=re.search(r'^VERSION_ID="?(\d+)',os_info,re.M)
 if not match or 'uos-deb'+match[1]+'-' not in network_release['platform']:raise QualificationRequired('OS platform changed; select and qualify its Network package')
 raw=image_file(base,'/var/lib/dpkg/status').decode(errors='replace');majors=set(re.findall(r'^Package: postgresql-(\d+)$',raw,re.M))
 if str(config.get('nativePostgresMajor',14)) not in majors:raise QualificationRequired('Native PostgreSQL major upgrade requires a migration qualification')
 package=work/'unifi-network.deb';cached=pathlib.Path(config['cachedNetworkPackage'])
 if cached.is_file() and sha(cached)==network_release['sha256']:shutil.copyfile(cached,package)
 else:download(network_release,package)
 extracted=work/'network'
 run(['docker','run','--rm','--network','none','--memory','512m','--cpus','1','--read-only','--tmpfs','/tmp:rw,size=128m','-v',str(work)+':/work',
      '--entrypoint','dpkg-deb',config['jdkImage'],'-x','/work/unifi-network.deb','/work/network'],work/'package-extract-private.log')
 ace=extracted/'usr/lib/unifi/lib/ace.jar';pin,source_hash=bridge_contract(source)
 with zipfile.ZipFile(ace) as z:
  internal=z.read('BOOT-INF/lib/internal-dependencies.jar');drivers=[n for n in z.namelist() if re.fullmatch(r'BOOT-INF/lib/postgresql-[0-9A-Za-z_.-]+\.jar',n)]
  if len(drivers)!=1:raise QualificationRequired('Unexpected PostgreSQL driver layout')
  driver_name=pathlib.PurePosixPath(drivers[0]).name;(work/driver_name).write_bytes(z.read(drivers[0]))
 if hashlib.sha256(internal).hexdigest()!=pin:raise QualificationRequired('Network application build is not supported by the repository bridge contract')
 asm=work/'asm.jar'
 with urllib.request.urlopen(ASM_URL,timeout=30) as r:asm.write_bytes(r.read(1024**2))
 if sha(asm)!=ASM_SHA:raise RuntimeError('ASM checksum mismatch')
 classes=work/'classes';classes.mkdir();src=source/'compat/unifi'
 run(['docker','run','--rm','--network','none','--memory','512m','--cpus','1','--read-only','--tmpfs','/tmp:rw,size=128m','-v',str(src)+':/src:ro','-v',str(work)+':/work',config['jdkImage'],'javac','-cp','/work/asm.jar','-d','/work/classes','/src/NativeStatisticsBridgeAgent.java','/src/NativeStatisticsSupport.java'],work/'bridge-build-private.log')
 package_bridge(work,source,pin,pathlib.Path(config['kitDirectory'])/'LICENSES/ASM-BSD-3-Clause.txt')
 kit=pathlib.Path(config['kitDirectory'])
 for name in ['Containerfile.unifi-os','os-entrypoint.sh']:shutil.copyfile(kit/name,work/name)
 (work/'.dockerignore').write_text('*\n!Containerfile.unifi-os\n!os-entrypoint.sh\n!unifi-network.deb\n!native-statistics-bridge.jar\n!'+driver_name+'\n')
 image='localhost/unifi-os-candidate:'+os_release['version']+'-'+network_release['sha256'][:12]+'-'+source_hash[:12]
 run(['docker','build','--memory=2g','--cpu-quota=200000','--build-arg','UNIFI_OS_IMAGE='+base,'--build-arg','JDBC_JAR='+driver_name,'-f',str(work/'Containerfile.unifi-os'),'-t',image,str(work)],work/'candidate-build-private.log')
 return {'image':image,'bridgePath':str(work/'native-statistics-bridge.jar'),'applicationSHA256':pin,'bridgeSourcesSHA256':source_hash,'nativePostgresMajor':config.get('nativePostgresMajor',14),'bundledPostgresMajors':sorted(map(int,majors))}
