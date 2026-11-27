# SPDX-License-Identifier: GPL-3.0-or-later
"""Check cold OS preparation without an existing runtime image."""
import pathlib,tempfile,unittest,zipfile
from unittest.mock import patch,Mock
import os_candidate as candidate

class BootstrapTests(unittest.TestCase):
    def test_packaged_bridge_preserves_asm_notice_and_source_notices(self):
        with tempfile.TemporaryDirectory() as directory:
            work=pathlib.Path(directory);source=work/'source';source.mkdir()
            (source/'LICENSE').write_text('synthetic-source-license');(source/'NOTICE').write_text('synthetic-source-notice')
            classes=work/'classes';classes.mkdir();(classes/'Agent.class').write_bytes(b'synthetic-agent')
            with zipfile.ZipFile(work/'asm.jar','w') as asm:asm.writestr('org/objectweb/asm/ClassReader.class',b'synthetic-asm')
            notice=pathlib.Path(__file__).parent/'LICENSES/ASM-BSD-3-Clause.txt'
            candidate.package_bridge(work,source,'a'*64,notice)
            with zipfile.ZipFile(work/'native-statistics-bridge.jar') as bridge:
                self.assertEqual(bridge.read('META-INF/LICENSE-ASM.txt'),notice.read_bytes())
                self.assertEqual(bridge.read('META-INF/LICENSE-FerretDB'),b'synthetic-source-license')
                self.assertEqual(bridge.read('META-INF/NOTICE-FerretDB'),b'synthetic-source-notice')
                self.assertEqual(bridge.read('org/objectweb/asm/ClassReader.class'),b'synthetic-asm')
                self.assertIn(b'Premain-Class:',bridge.read('META-INF/MANIFEST.MF'))

    def test_changed_notice_prevents_bridge_output(self):
        with tempfile.TemporaryDirectory() as directory:
            work=pathlib.Path(directory);notice=work/'license.txt';notice.write_text('incomplete notice')
            with self.assertRaisesRegex(RuntimeError,'ASM license'):candidate.package_bridge(work,work,'a'*64,notice)
            self.assertFalse((work/'native-statistics-bridge.jar').exists())

    def test_notice_change_invalidates_cached_os_qualification(self):
        from os_updates import fingerprint
        with tempfile.TemporaryDirectory() as directory:
            kit=pathlib.Path(directory);(kit/'LICENSES').mkdir()
            for name in ['Containerfile.unifi-os','os-entrypoint.sh','os_candidate.py','LICENSES/ASM-BSD-3-Clause.txt']:(kit/name).write_text('synthetic')
            before=fingerprint({'sha256':'a'},{'sha256':'b'},'c',kit)
            (kit/'LICENSES/ASM-BSD-3-Clause.txt').write_text('changed-notice')
            self.assertNotEqual(before,fingerprint({'sha256':'a'},{'sha256':'b'},'c',kit))

    def test_cold_base_uses_bundled_runtime_without_a_template_image(self):
        with tempfile.TemporaryDirectory() as directory:
            work=pathlib.Path(directory);kit=work/'kit';kit.mkdir()
            (kit/'os-runtime-entrypoint.sh').write_text('synthetic-runtime')
            release={'version':'5.1.42','sha256':'a'*64}
            with patch.object(candidate,'download'),patch.object(candidate,'extract_oci'),patch.object(candidate,'docker_archive'),patch.object(candidate,'run') as run,patch.object(candidate,'image_file') as image_file:
                image=candidate.base_image({'kitDirectory':str(kit)},release,work)
            self.assertEqual((work/'base-context/uos-entrypoint.sh').read_text(),'synthetic-runtime')
            self.assertIn('STOPSIGNAL SIGRTMIN+3',(work/'base-context/Dockerfile').read_text())
            self.assertTrue(image.startswith('localhost/unifi-os-base:'))
            image_file.assert_not_called()
            self.assertEqual(run.call_args_list[0].args[0][:2],['docker','load'])

    def test_bootstrap_selects_network_platform_from_imported_os(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);release={'version':'5.1.42','sha256':'a'*64};network={'version':'10.6.109'}
            with patch.object(candidate,'latest',side_effect=[release,network]) as latest,patch.object(candidate,'base_image',return_value='local/base'),patch.object(candidate,'image_file',return_value=b'VERSION_ID="11"\n'),patch.object(candidate,'build',return_value={'image':'local/controller'}) as build,patch.object(candidate.shutil,'disk_usage',return_value=Mock(free=32*1024**3)):
                result=candidate.bootstrap(root,root/'work',root)
            self.assertEqual(latest.call_args_list[1].args,('unifi','uos-deb11-amd64'))
            self.assertEqual(result['osRelease'],release)
            self.assertNotIn('runtimeTemplateImage',build.call_args.args[0])
            self.assertEqual(build.call_args.args[0]['baseImages']['5.1.42']['image'],'local/base')

if __name__=='__main__':unittest.main()
