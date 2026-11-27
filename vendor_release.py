# SPDX-License-Identifier: GPL-3.0-or-later
"""Official release discovery, verified downloads and non-executing OCI extraction."""
import gzip,hashlib,io,json,lzma,mmap,zlib,zipfile,pathlib,re,shutil,tarfile,tempfile,urllib.parse,urllib.request
API='https://fw-update.ubnt.com/api/firmware-latest'
HOSTS={'fw-download.ubnt.com','dl.ui.com','dl.ubnt.com'}
def latest(product,platform):
 query=urllib.parse.urlencode([('filter','eq~~product~~'+product),('filter','eq~~platform~~'+platform),('filter','eq~~channel~~release')])
 req=urllib.request.Request(API+'?'+query,headers={'User-Agent':'curl/8.0'})
 with urllib.request.urlopen(req,timeout=30) as r:items=json.load(r).get('_embedded',{}).get('firmware',[])
 items=[x for x in items if x.get('platform')==platform and x.get('channel')=='release']
 if len(items)!=1:raise RuntimeError('Expected one stable release for the selected platform')
 x=items[0];url=x['_links']['data']['href'];digest=x.get('sha256_checksum','').lower()
 if urllib.parse.urlsplit(url).scheme!='https' or urllib.parse.urlsplit(url).hostname not in HOSTS:raise RuntimeError('Unexpected vendor download origin')
 if not re.fullmatch('[0-9a-f]{64}',digest):raise RuntimeError('Vendor SHA-256 missing')
 return {'version':x['version'].lstrip('v'),'platform':platform,'url':url,'sha256':digest,'bytes':int(x['file_size'])}
def sha(path):
 with pathlib.Path(path).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def download(release,path):
 path=pathlib.Path(path)
 if path.exists() and path.stat().st_size==release['bytes'] and sha(path)==release['sha256']:return path
 tmp=path.with_suffix('.download');tmp.unlink(missing_ok=True)
 try:
  req=urllib.request.Request(release['url'],headers={'User-Agent':'curl/8.0'})
  with urllib.request.urlopen(req,timeout=120) as source,tmp.open('xb') as dest:
   if urllib.parse.urlsplit(source.geturl()).hostname not in HOSTS:raise RuntimeError('Unexpected download redirect')
   copied=0
   while chunk:=source.read(1048576):
    copied+=len(chunk)
    if copied>release['bytes']:raise RuntimeError('Vendor artifact exceeds advertised size')
    dest.write(chunk)
  if tmp.stat().st_size!=release['bytes'] or sha(tmp)!=release['sha256']:raise RuntimeError('Vendor checksum mismatch')
  tmp.chmod(0o600);tmp.replace(path);return path
 finally:tmp.unlink(missing_ok=True)
class ZlibReader:
 def __init__(self,raw):self.raw=raw;self.decoder=zlib.decompressobj();self.pending=b''
 def __enter__(self):return self
 def __exit__(self,*args):pass
 def read(self,size=-1):
  if size<0:size=1024*1024
  output=bytearray()
  while len(output)<size and not self.decoder.eof:
   block=self.decoder.unconsumed_tail or self.raw.read(65536)
   if not block:break
   output.extend(self.decoder.decompress(block,size-len(output)))
  return bytes(output)
def extract_oci(installer,destination):
 """Read compressed embedded archives without running the vendor installer."""
 if zipfile.is_zipfile(installer):
  with zipfile.ZipFile(installer) as archive:
   members=[m for m in archive.infolist() if pathlib.PurePosixPath(m.filename).name=='image.tar']
   if len(members)!=1 or members[0].file_size>8*1024**3:raise RuntimeError('Unexpected embedded OCI archive')
   with archive.open(members[0]) as stream,pathlib.Path(destination).open('wb') as out:shutil.copyfileobj(stream,out,1048576)
   return pathlib.Path(destination)
 with pathlib.Path(installer).open('rb') as raw,mmap.mmap(raw.fileno(),0,access=mmap.ACCESS_READ) as data:
  for magic,opener in [(b'\xfd7zXZ\x00',lzma.LZMAFile),(b'\x1f\x8b\x08',lambda source:gzip.GzipFile(fileobj=source))]+[(x,ZlibReader) for x in [b'\x78\x01',b'\x78\x5e',b'\x78\x9c',b'\x78\xda']]:
   offset=0;attempts=0
   while (offset:=data.find(magic,offset))>=0 and attempts<128:
    start=offset;offset+=1
    if opener is ZlibReader:
     try:probe=zlib.decompressobj().decompress(data[start:start+65536],512)
     except zlib.error:continue
     if len(probe)<512 or probe[257:262]!=b'ustar':continue
    attempts+=1
    try:
     raw.seek(start)
     with opener(raw) as decoded,tarfile.open(fileobj=decoded,mode='r|') as tar:
      oci=False
      for member in tar:
       if member.name.lstrip('./')=='oci-layout':oci=True
       if pathlib.PurePosixPath(member.name).name=='image.tar' and member.isfile():
        if member.size>8*1024**3:raise RuntimeError('OCI archive too large')
        with pathlib.Path(destination).open('wb') as out:shutil.copyfileobj(tar.extractfile(member),out,1048576)
        return pathlib.Path(destination)
      if oci:
       raw.seek(start)
       with opener(raw) as stream,pathlib.Path(destination).open('wb') as out:shutil.copyfileobj(stream,out,1048576)
       return pathlib.Path(destination)
    except (lzma.LZMAError,gzip.BadGzipFile,tarfile.TarError,EOFError,OSError,zlib.error):continue
 raise RuntimeError('Unsupported installer archive layout; installer was not executed')
def docker_archive(oci,destination,tag):
 """Convert OCI layers to Docker archive format, preserving whiteout semantics."""
 with tarfile.open(oci,'r:') as src,tarfile.open(destination,'w') as out:
  def get(name,limit=4*1024**2):
   member=src.getmember(name)
   if not member.isfile() or member.size>limit:raise RuntimeError('Unexpected OCI metadata')
   return src.extractfile(member).read()
  def blob(digest):
   if not re.fullmatch('sha256:[0-9a-f]{64}',digest):raise RuntimeError('Unsupported OCI digest')
   return 'blobs/sha256/'+digest.split(':')[1]
  def add(name,data):
   info=tarfile.TarInfo(name);info.size=len(data);out.addfile(info,io.BytesIO(data))
  index=json.loads(get('index.json'));md=index['manifests'][0]['digest'];manifest_bytes=get(blob(md))
  if hashlib.sha256(manifest_bytes).hexdigest()!=md.split(':')[1]:raise RuntimeError('OCI manifest checksum mismatch')
  manifest=json.loads(manifest_bytes);cd=manifest['config']['digest'];config=get(blob(cd))
  if hashlib.sha256(config).hexdigest()!=cd.split(':')[1]:raise RuntimeError('OCI config checksum mismatch')
  cfg=json.loads(config)
  if cfg.get('architecture')!='amd64' or cfg.get('os')!='linux':raise RuntimeError('Unexpected vendor architecture')
  add('config.json',config);layers=[];expected=cfg['rootfs']['diff_ids']
  if len(expected)!=len(manifest['layers']) or len(expected)>64:raise RuntimeError('Invalid OCI layer list')
  for i,layer in enumerate(manifest['layers']):
   with src.extractfile(blob(layer['digest'])) as compressed,tempfile.TemporaryFile() as temp:
    signature=compressed.read(2);compressed.seek(0);stream=gzip.GzipFile(fileobj=compressed) if signature==b'\x1f\x8b' else compressed
    digest=hashlib.sha256();size=0
    while chunk:=stream.read(1048576):
     size+=len(chunk)
     if size>12*1024**3:raise RuntimeError('Expanded layer too large')
     temp.write(chunk);digest.update(chunk)
    if 'sha256:'+digest.hexdigest()!=expected[i]:raise RuntimeError('OCI layer checksum mismatch')
    temp.seek(0);name=str(i)+'/layer.tar';info=tarfile.TarInfo(name);info.size=size;out.addfile(info,temp);layers.append(name)
  add('manifest.json',json.dumps([{'Config':'config.json','RepoTags':[tag],'Layers':layers}]).encode())
 return pathlib.Path(destination)
