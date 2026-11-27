# SPDX-License-Identifier: GPL-3.0-or-later
"""Check update rejection and rollback without touching a real Docker daemon."""
import io,json,pathlib,tempfile,unittest,zipfile
from unittest.mock import patch
import controller_updates as updates


class ControllerUpdateTests(unittest.TestCase):
    def test_backend_mount_order_is_stable_and_restart_is_detected(self):
        first={'Id':'database','Image':'image','Mounts':[{'Destination':'/state'},{'Destination':'/config'}],
               'State':{'StartedAt':'before'}}
        reordered={**first,'Mounts':list(reversed(first['Mounts']))}
        restarted={**reordered,'State':{'StartedAt':'after'}}
        with patch.object(updates,'inspect',side_effect=[first,reordered,restarted]):
            baseline=updates.backend_identity(['database'])
            self.assertEqual(baseline,updates.backend_identity(['database']))
            self.assertNotEqual(baseline,updates.backend_identity(['database']))
    def test_local_qualified_image_does_not_pull(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);root.chmod(0o700)
            config={'stateDirectory':str(root),'controller':'controller','backendContainers':[],
                    'candidateImage':'localhost/qualified:current','pullCandidate':False}
            with patch.object(updates,'inspect',return_value={'Image':'current'}), \
                 patch.object(updates,'command',return_value=b'[{"Id":"current"}]') as command:
                self.assertEqual(updates.update(config,True)['status'],'current')
            command.assert_called_once_with('docker','image','inspect','localhost/qualified:current')
    def test_state_restore_hook_runs_only_after_failed_activation(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);root.chmod(0o700);compose=root/'compose.json'
            compose.write_text(json.dumps({'services':{'controller':{'image':'old','environment':{'APP_VERSION':'old'}}}}))
            config={'stateDirectory':str(root),'controller':'controller','backendContainers':[],
                    'candidateImage':'candidate','bridgePath':'unused','composeFiles':[str(compose)],'service':'controller',
                    'candidateEnvironment':{'APP_VERSION':'new'},'rollbackCommand':['restore-snapshot']}
            calls=[]
            def command(*args,**kwargs):
                if args[:2]==('docker','compose'):
                    self.assertEqual(json.loads(compose.read_text())['services']['controller']['environment']['APP_VERSION'],'new');calls.append('activate')
                return b'[{"Id":"new"}]' if args[:3]==('docker','image','inspect') else b''
            def hook(settings,name):
                service=json.loads(compose.read_text())['services']['controller']
                if name=='rollbackCommand':
                    self.assertEqual(calls,['activate']);self.assertEqual(service['image'],'old');self.assertEqual(service['environment']['APP_VERSION'],'old');calls.append('restore')
                if name=='healthCommand' and service['image']=='new':raise RuntimeError('Synthetic failed readiness')
            with patch.object(updates,'inspect',return_value={'Image':'old'}),patch.object(updates,'command',side_effect=command), \
                 patch.object(updates,'bridge_pin',return_value={'packaging':'standalone','application.sha256':'expected'}), \
                 patch.object(updates,'candidate_hash',return_value='expected'),patch.object(updates,'hook',side_effect=hook):
                with self.assertRaisesRegex(RuntimeError,'previous image restored'):updates.update(config,True)
            self.assertEqual(calls,['activate','restore'])

    def test_same_image_is_started_after_quiesced_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);root.chmod(0o700);compose=root/'compose.json'
            compose.write_text('{"services":{"controller":{"image":"current"}}}')
            config={'stateDirectory':str(root),'controller':'controller','backendContainers':[],
                    'candidateImage':'local','pullCandidate':False,'bridgePath':'unused','composeFiles':[str(compose)],'service':'controller'}
            calls=[]
            def command(*args,**kwargs):
                calls.append(args);return b'[{"Id":"current"}]' if args[:3]==('docker','image','inspect') else b''
            with patch.object(updates,'inspect',return_value={'Image':'current','State':{'Running':False}}), \
                 patch.object(updates,'command',side_effect=command),patch.object(updates,'hook'), \
                 patch.object(updates,'bridge_pin',return_value={'packaging':'standalone','application.sha256':'expected'}), \
                 patch.object(updates,'candidate_hash',return_value='expected'):
                self.assertEqual(updates.update(config,True)['status'],'updated')
            self.assertTrue(any(args[:2]==('docker','compose') for args in calls))

    def test_hash_for_native_packaging(self):
        output=io.BytesIO()
        with zipfile.ZipFile(output,'w') as archive:
            archive.writestr('BOOT-INF/lib/internal-dependencies.jar',b'application')
        self.assertEqual(updates.application_hash(output.getvalue(),'os'),
                         updates.application_hash(b'application','standalone'))

    def test_unqualified_build_does_not_run_hooks_or_rewrite_stack(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);root.chmod(0o700)
            compose=root/'compose.json';compose.write_text('{"services":{"controller":{"image":"old"}}}')
            config={'stateDirectory':str(root),'controller':'controller','backendContainers':['database'],
                    'candidateImage':'candidate','bridgePath':'unused','composeFiles':[str(compose)],'service':'controller'}
            original=compose.read_bytes()
            with patch.object(updates,'inspect',return_value={'Id':'container','Image':'old','Mounts':[],'State':{'StartedAt':'baseline'}}), \
                 patch.object(updates,'command',side_effect=[b'',b'[{"Id":"new"}]']), \
                 patch.object(updates,'bridge_pin',return_value={'packaging':'standalone','application.sha256':'expected'}), \
                 patch.object(updates,'candidate_hash',return_value='different'), \
                 patch.object(updates,'hook') as hook:
                result=updates.update(config,True)
            self.assertEqual(result['status'],'qualification-required')
            hook.assert_not_called()
            self.assertEqual(original,compose.read_bytes())

    def test_failed_health_restores_previous_image(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);root.chmod(0o700);compose=root/'compose.json'
            compose.write_text('{"services":{"controller":{"image":"old"}}}')
            config={'stateDirectory':str(root),'controller':'controller','backendContainers':['database'],
                    'candidateImage':'candidate','bridgePath':'unused','composeFiles':[str(compose)],'service':'controller'}
            calls=[]
            def command(*args,**kwargs):
                calls.append(args)
                return b'[{"Id":"new"}]' if args[:3]==('docker','image','inspect') else b''
            def hook(config,name):
                if name=='healthCommand' and json.loads(compose.read_text())['services']['controller']['image']=='new':
                    raise RuntimeError('Synthetic candidate health failure')
            with patch.object(updates,'inspect',return_value={'Id':'container','Image':'old','Mounts':[],'State':{'StartedAt':'baseline'}}), \
                 patch.object(updates,'command',side_effect=command), \
                 patch.object(updates,'bridge_pin',return_value={'packaging':'standalone','application.sha256':'expected'}), \
                 patch.object(updates,'candidate_hash',return_value='expected'),patch.object(updates,'hook',side_effect=hook):
                with self.assertRaisesRegex(RuntimeError,'previous image restored'):
                    updates.update(config,True)
            self.assertEqual(json.loads(compose.read_text())['services']['controller']['image'],'old')
            deploys=[args for args in calls if args[:2]==('docker','compose')]
            self.assertEqual(len(deploys),2)
            self.assertTrue(all('--no-deps' in args and args[-1]=='controller' for args in deploys))
            self.assertEqual(json.loads((root/'latest-result.json').read_text())['status'],'rolled-back')


if __name__=='__main__':
    unittest.main()
