# SPDX-License-Identifier: GPL-3.0-or-later
import gzip,hashlib,io,json,pathlib,tarfile,tempfile,unittest,zipfile
from unittest.mock import patch
import vendor_release as v
class VendorArtifactTests(unittest.TestCase):
 def fixture(self,wrong=False):
  layer=io.BytesIO()
  with tarfile.open(fileobj=layer,mode='w') as tar:
   item=tarfile.TarInfo('.wh.removed');item.size=0;tar.addfile(item)
  raw=layer.getvalue();compressed=gzip.compress(raw);ld=hashlib.sha256(compressed).hexdigest()
  config=json.dumps({'architecture':'amd64','os':'linux','rootfs':{'type':'layers','diff_ids':['sha256:'+('0'*64 if wrong else hashlib.sha256(raw).hexdigest())]}}).encode();cd=hashlib.sha256(config).hexdigest()
  manifest=json.dumps({'config':{'digest':'sha256:'+cd},'layers':[{'digest':'sha256:'+ld}]}).encode();md=hashlib.sha256(manifest).hexdigest();output=io.BytesIO()
  with tarfile.open(fileobj=output,mode='w') as tar:
   for name,data in [('oci-layout',b'{"imageLayoutVersion":"1.0.0"}'),('index.json',json.dumps({'manifests':[{'digest':'sha256:'+md}]}).encode()),('blobs/sha256/'+md,manifest),('blobs/sha256/'+cd,config),('blobs/sha256/'+ld,compressed)]:
    member=tarfile.TarInfo(name);member.size=len(data);tar.addfile(member,io.BytesIO(data))
  return output.getvalue(),raw
 def test_conversion_preserves_layer_and_whiteout(self):
  with tempfile.TemporaryDirectory() as d:
   root=pathlib.Path(d);data,raw=self.fixture();(root/'oci.tar').write_bytes(data);v.docker_archive(root/'oci.tar',root/'docker.tar','localhost/test:current')
   with tarfile.open(root/'docker.tar') as tar:
    m=json.load(tar.extractfile('manifest.json'))[0];self.assertEqual(m['RepoTags'],['localhost/test:current']);self.assertEqual(tar.extractfile(m['Layers'][0]).read(),raw)
 def test_tampered_layer_identity_is_rejected(self):
  with tempfile.TemporaryDirectory() as d:
   root=pathlib.Path(d);data,_=self.fixture(True);(root/'oci.tar').write_bytes(data)
   with self.assertRaisesRegex(RuntimeError,'layer checksum'):v.docker_archive(root/'oci.tar',root/'docker.tar','localhost/test:bad')
 def test_embedded_image_extracted_without_executing_installer(self):
  with tempfile.TemporaryDirectory() as d:
   root=pathlib.Path(d);data,_=self.fixture();outer=io.BytesIO()
   with tarfile.open(fileobj=outer,mode='w') as tar:
    m=tarfile.TarInfo('payload/image.tar');m.size=len(data);tar.addfile(m,io.BytesIO(data))
   (root/'installer').write_bytes(b'\x7fELF synthetic prefix'+gzip.compress(outer.getvalue()));v.extract_oci(root/'installer',root/'extracted');self.assertEqual((root/'extracted').read_bytes(),data)
 def test_self_extracting_zip_is_read_without_running_it(self):
  with tempfile.TemporaryDirectory() as d:
   root=pathlib.Path(d);data,_=self.fixture();p=root/'installer';p.write_bytes(b'\x7fELF synthetic installer')
   with zipfile.ZipFile(p,'a',compression=zipfile.ZIP_DEFLATED) as archive:archive.writestr('image.tar',data)
   v.extract_oci(p,root/'image.tar');self.assertEqual((root/'image.tar').read_bytes(),data)
 def test_unknown_installer_layout_is_rejected(self):
  with tempfile.TemporaryDirectory() as d:
   root=pathlib.Path(d);(root/'installer').write_bytes(b'not an archive')
   with self.assertRaisesRegex(RuntimeError,'Unsupported installer'):v.extract_oci(root/'installer',root/'output')
 def test_failed_download_checksum_leaves_no_candidate(self):
  class Response(io.BytesIO):
   def geturl(self):return 'https://fw-download.ubnt.com/example'
  with tempfile.TemporaryDirectory() as d,patch.object(v.urllib.request,'urlopen',return_value=Response(b'bad')):
   p=pathlib.Path(d)/'artifact'
   with self.assertRaisesRegex(RuntimeError,'checksum mismatch'):v.download({'url':'https://fw-download.ubnt.com/example','sha256':'0'*64,'bytes':3},p)
   self.assertFalse(p.exists());self.assertFalse(p.with_suffix('.download').exists())
if __name__=='__main__':unittest.main()
