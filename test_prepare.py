# SPDX-License-Identifier: GPL-3.0-or-later
"""Validate generated Portainer structure without building or deploying containers."""
import argparse,json,pathlib,tempfile,unittest,uuid
from unittest.mock import patch
import prepare


class PrepareTests(unittest.TestCase):
    def test_os_bootstrap_generates_both_stacks_without_manual_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);args=self.arguments(root/'output','os');args.os_image=None
            candidate={'image':'localhost/synthetic:prepared','osRelease':{'version':'5.1.42'}}
            with patch.object(prepare,'source_checkout',return_value=(root,{'commit':'a'*40})),patch.object(prepare,'run',return_value=b''),patch('os_candidate.bootstrap',return_value=candidate) as bootstrap:
                result=prepare.prepare(args)
            self.assertTrue(result['prepared']);self.assertFalse(result['deployed']);bootstrap.assert_called_once()
            app=json.loads((root/'output/application.compose.json').read_text())
            self.assertEqual(app['services']['controller']['image'],candidate['image'])
            self.assertEqual(app['services']['controller']['environment']['APP_VERSION'],'5.1.42')
            self.assertTrue((root/'output/database.compose.json').exists())
            self.assertEqual((root/'output/secrets/postgres_password').stat().st_mode & 0o777,0o600)

    def test_partial_manual_inputs_are_rejected_without_creating_output(self):
        with tempfile.TemporaryDirectory() as directory:
            output=pathlib.Path(directory)/'output';args=self.arguments(output,'os')
            with self.assertRaisesRegex(ValueError,'all three'):prepare.prepare(args)
            self.assertFalse(output.exists())

    def test_bootstrap_failure_does_not_emit_deployable_stacks(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);args=self.arguments(root/'output','os');args.os_image=None
            with patch.object(prepare,'source_checkout',return_value=(root,{'commit':'a'*40})),patch('os_candidate.bootstrap',side_effect=RuntimeError('Unsupported build')),patch.object(prepare,'run') as run:
                with self.assertRaisesRegex(RuntimeError,'Unsupported'):prepare.prepare(args)
            run.assert_not_called();self.assertFalse((root/'output/application.compose.json').exists())

    def arguments(self,output,mode):
        return argparse.Namespace(output=str(output),mode=mode,project='synthetic-test',
            repository='tednv/FerretDB',ref='main',os_image='local/os:synthetic',
            os_version='5.1.42',network_package=None,bridge_directory=None,
            network_image='local/network:synthetic',ui_port=18445)

    def build(self,root,mode):
        output=root/'output';source=root/'source';source.mkdir()
        args=self.arguments(output,mode)
        if mode=='os':
            bridge=root/'bridge';bridge.mkdir()
            for name in ['native-statistics-bridge.jar','postgresql-42.7.10.jar']:(bridge/name).write_bytes(b'synthetic')
            package=root/'network.deb';package.write_bytes(b'synthetic')
            args.bridge_directory=str(bridge);args.network_package=str(package)
        def run(*command):
            if command[:2]==('docker','build') and str(source/'compat/pg_cron')==command[-1]:
                self.assertIn('-f',command)
                self.assertEqual(command[command.index('-f')+1],str(source/'compat/pg_cron/Containerfile'))
            if command[:3]==('docker','image','inspect'):
                return b'[{"Id":"sha256:synthetic","RepoDigests":["local/network@sha256:synthetic"]}]'
            return b''
        with patch.object(prepare,'source_checkout',return_value=(source,{'commit':'a'*40})),patch.object(prepare,'run',side_effect=run):
            prepare.prepare(args)
        return json.loads((output/'database.compose.json').read_text()),json.loads((output/'application.compose.json').read_text())

    def test_standalone_has_no_database_dependency(self):
        with tempfile.TemporaryDirectory() as directory:
            backend,app=self.build(pathlib.Path(directory),'standalone')
            self.assertEqual(set(backend['services']),{'postgres','gateway'})
            self.assertEqual(set(app['services']),{'controller'})
            self.assertNotIn('depends_on',app['services']['controller'])
            self.assertTrue(app['networks']['database']['external'])
            self.assertTrue(all(value['external'] for value in backend['volumes'].values()))
            self.assertNotIn('ports',backend['services']['postgres'])

    def test_os_persists_database_and_uses_version_five_uuid(self):
        with tempfile.TemporaryDirectory() as directory:
            backend,app=self.build(pathlib.Path(directory),'os');controller=app['services']['controller']
            self.assertEqual(uuid.UUID(controller['environment']['UOS_UUID']).version,5)
            self.assertIn('data:/data',controller['volumes'])
            self.assertTrue(all(value['external'] for value in app['volumes'].values()))
            self.assertTrue(any('/run/secrets/network_mongo_uri:ro' in value for value in controller['volumes']))
            self.assertNotIn('secrets',app)


if __name__=='__main__':unittest.main()
