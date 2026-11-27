# SPDX-License-Identifier: GPL-3.0-or-later
"""Gateway/Portainer synchronization tests using private files and an in-memory engine."""
import copy,json,os,pathlib,tempfile,unittest
from unittest.mock import patch
import gateway_update as updater
import stack_sync

OLD='sha256:'+'1'*64
NEW='sha256:'+'2'*64


class Engine:
    def __init__(self,files,image=OLD):
        self.files=files;self.calls=[];self.fail_health=False;self.edit_during_health=False
        self.containers={name:self.container(name,image if name=='gateway' else OLD)
                         for name in ['gateway','postgres','controller']}
    def container(self,name,image):
        return {'Id':name+'-id','Image':image,'Config':{'Image':image,'Env':['PRESERVE=synthetic']},
                'Mounts':[{'Source':'synthetic-volume','Destination':'/state'}],
                'State':{'Running':True,'StartedAt':'baseline'},
                'HostConfig':{'RestartPolicy':{'Name':'unless-stopped'}},
                'NetworkSettings':{'Networks':{'backend':{'Aliases':['gateway'],'IPAMConfig':{'IPv4Address':'192.0.2.2'}}}}}
    def inspect(self,name):return copy.deepcopy(self.containers[name])
    def run(self,*args):
        self.calls.append(args)
        if args[:3]==('docker','image','inspect'):return json.dumps([{'Id':NEW}]).encode()
        if args[:2]==('docker','compose'):
            json.loads(pathlib.Path(args[args.index('-f')+1]).read_text());return b''
        operation=args[1]
        if operation=='update':return b''
        if operation=='stop':
            # Both the retained and Portainer sources must already select the
            # candidate before any live container is stopped.
            assert all(json.loads(p.read_text())['services']['gateway']['image']==NEW for p in self.files)
            self.containers[args[-1]]['State']['Running']=False
        elif operation=='rename':self.containers[args[-1]]=self.containers.pop(args[-2])
        elif operation=='network':self.containers[args[-1]]['NetworkSettings']['Networks'].pop(args[-2],None)
        elif operation=='start':self.containers[args[-1]]['State']['Running']=True
        elif operation=='rm':self.containers.pop(args[-1])
        else:raise AssertionError(args)
        return b''
    def api(self,method,path,body=None):
        if '/containers/create' in path:
            container=self.container('candidate',NEW);container['Config']=body.copy()
            container['State']['Running']=False;self.containers['gateway']=container
            return {'Id':container['Id']}
        if path.endswith('/connect'):
            self.containers[body['Container']]['NetworkSettings']['Networks']['backend']=body['EndpointConfig']
            return None
        raise AssertionError(path)
    def health(self,config):
        if self.containers['gateway']['Image']==NEW and self.fail_health:
            if self.edit_during_health:
                p=self.files[-1];document=json.loads(p.read_text());document['userEdit']='keep';p.write_text(json.dumps(document))
            raise RuntimeError('Synthetic candidate failure')


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=pathlib.Path(self.temp.name)
        self.files=[self.root/'database.compose.json',self.root/'portainer-compose.json']
        self.original={'name':'synthetic','services':{'gateway':{'image':OLD,'container_name':'gateway'},
                       'postgres':{'image':'postgres-pinned','volumes':['synthetic:/data'],'environment':{'KEEP':'value'}}},
                       'volumes':{'synthetic':{'external':True}}}
        for p in self.files:p.write_text(json.dumps(self.original))
        self.config={'gateway':'gateway','postgres':'postgres','controller':'controller',
                     'stateDirectory':str(self.root/'state'),'composeFiles':[str(self.files[0])],
                     'portainerStackFiles':[str(self.files[1])],'healthCommand':['synthetic-health']}
        self.engine=Engine(self.files)
    def tearDown(self):self.temp.cleanup()
    def execute(self):
        with patch.dict(os.environ,FERRETDB_CANDIDATE_IMAGE='synthetic-candidate'),\
             patch.object(updater,'run',side_effect=self.engine.run),\
             patch.object(updater,'inspect',side_effect=self.engine.inspect),\
             patch.object(updater,'api',side_effect=self.engine.api),\
             patch.object(updater,'check_health',side_effect=self.engine.health):
            return updater.replace(self.config)
    def assert_images(self,image):
        for path in self.files:
            document=json.loads(path.read_text());self.assertEqual(document['services']['gateway']['image'],image)
            document['services']['gateway']['image']=OLD;self.assertEqual(document,self.original)
    def test_update_pins_both_saved_sources_before_gateway_stop(self):
        before={n:self.engine.inspect(n) for n in ['postgres','controller']}
        result=self.execute();self.assertEqual(result['status'],'updated');self.assert_images(NEW)
        for n in before:self.assertEqual(self.engine.inspect(n),before[n])
        self.assertFalse((self.root/'state/active-stack-sync.json').exists())
        self.assertEqual(set(self.engine.containers),{'gateway','postgres','controller'})
    def test_database_alias_cannot_be_used_as_gateway(self):
        self.engine.containers['gateway']['Id']=self.engine.containers['postgres']['Id']
        with self.assertRaisesRegex(RuntimeError,'distinct containers'):self.execute()
        self.assertEqual(self.engine.calls,[('docker','image','inspect','synthetic-candidate')])
        self.assert_images(OLD)
    def test_mount_order_does_not_change_container_identity(self):
        first=self.engine.inspect('postgres')
        first['Mounts']=[{'Destination':'/state','Source':'synthetic-state'},
                         {'Destination':'/config','Source':'synthetic-config'}]
        second=copy.deepcopy(first);second['Mounts'].reverse()
        self.assertEqual(updater.identity(first),updater.identity(second))
    def test_existing_compose_duplicate_blocks_update(self):
        self.engine.containers['gateway']['Config']['Labels']={
            'com.docker.compose.project':'synthetic','com.docker.compose.service':'gateway'}
        original=self.engine.run
        def duplicates(*args):
            if args[:2]==('docker','ps'):return b'gateway-id\nprevious-gateway-id\n'
            return original(*args)
        with patch.object(self.engine,'run',side_effect=duplicates):
            with self.assertRaisesRegex(RuntimeError,'Duplicate Compose'):self.execute()
        self.assert_images(OLD)
    def test_duplicate_cleanup_failure_blocks_following_updates(self):
        original=self.engine.run
        def fail_cleanup(*args):
            if args[:2]==('docker','rm'):raise RuntimeError('Synthetic cleanup failure')
            return original(*args)
        with patch.object(self.engine,'run',side_effect=fail_cleanup):
            with self.assertRaisesRegex(RuntimeError,'cleanup required'):self.execute()
        self.assert_images(NEW)
        self.assertTrue((self.root/'state/active-stack-sync.json').exists())
        with self.assertRaisesRegex(RuntimeError,'recovery'):self.execute()
    def test_redeploy_reads_the_new_image(self):
        self.execute()
        # A future Compose/Portainer deployment resolves the image from this
        # saved definition, not the old runtime's mutable tag.
        saved=json.loads(self.files[1].read_text())
        self.assertEqual(saved['services']['gateway']['image'],self.engine.inspect('gateway')['Image'])
    def test_current_gateway_repairs_stale_portainer_source_without_restart(self):
        self.engine.containers['gateway']['Image']=NEW
        result=self.execute();self.assertEqual(result['status'],'synchronized');self.assert_images(NEW)
        self.assertFalse(any(call[:2]==('docker','stop') for call in self.engine.calls))
    def test_already_synchronized_is_a_noop(self):
        self.engine.containers['gateway']['Image']=NEW
        for p in self.files:
            d=copy.deepcopy(self.original);d['services']['gateway']['image']=NEW;p.write_text(json.dumps(d))
        before=[p.read_bytes() for p in self.files]
        self.assertEqual(self.execute()['status'],'current')
        self.assertEqual([p.read_bytes() for p in self.files],before)
    def test_missing_portainer_configuration_stops_before_docker_mutation(self):
        self.config.pop('portainerStackFiles')
        with self.assertRaisesRegex(RuntimeError,'portainerStackFiles'):self.execute()
        self.assertFalse(any(call[:2]==('docker','stop') for call in self.engine.calls));self.assert_images(OLD)
    def test_invalid_saved_json_stops_before_docker_mutation(self):
        self.files[1].write_text('services: yaml-is-not-the-generated-json')
        with self.assertRaisesRegex(RuntimeError,'generated JSON'):self.execute()
        self.assertFalse(any(call[:2]==('docker','stop') for call in self.engine.calls))
    def test_missing_saved_file_stops_before_docker_mutation(self):
        self.files[1].unlink()
        with self.assertRaises(FileNotFoundError):self.execute()
        self.assertFalse(any(call[:2]==('docker','stop') for call in self.engine.calls))
    def test_saved_file_symlink_is_rejected(self):
        target=self.root/'actual.json';self.files[1].rename(target);self.files[1].symlink_to(target)
        with self.assertRaisesRegex(RuntimeError,'not symlinks'):self.execute()
        self.assertFalse(any(call[:2]==('docker','stop') for call in self.engine.calls))
    def test_stop_failure_restores_saved_definitions_and_keeps_old_gateway(self):
        original_run=self.engine.run
        def fail_stop(*args):
            if args[:2]==('docker','stop'):raise RuntimeError('Synthetic stop failure')
            return original_run(*args)
        with patch.object(self.engine,'run',side_effect=fail_stop):
            with self.assertRaisesRegex(RuntimeError,'previous gateway and saved stack image restored'):self.execute()
        self.assert_images(OLD);self.assertEqual(self.engine.inspect('gateway')['Id'],'gateway-id')
        self.assertTrue(self.engine.inspect('gateway')['State']['Running'])
    def test_second_file_write_failure_restores_first_before_runtime_changes(self):
        original_write=stack_sync.atomic_write
        def fail_portainer(path,content,*args,**kwargs):
            if path==self.files[1] and NEW.encode() in content:raise OSError('Synthetic storage failure')
            return original_write(path,content,*args,**kwargs)
        with patch.object(stack_sync,'atomic_write',side_effect=fail_portainer):
            with self.assertRaises(OSError):self.execute()
        self.assert_images(OLD);self.assertFalse(any(call[:2]==('docker','stop') for call in self.engine.calls))
    def test_failed_candidate_restores_gateway_and_saved_image(self):
        self.engine.fail_health=True
        with self.assertRaisesRegex(RuntimeError,'previous gateway and saved stack image restored'):self.execute()
        self.assert_images(OLD);self.assertEqual(self.engine.inspect('gateway')['Id'],'gateway-id')
        self.assertTrue(self.engine.inspect('gateway')['State']['Running'])
        self.assertFalse((self.root/'state/active-stack-sync.json').exists())
    def test_concurrent_portainer_edit_is_preserved_and_blocks_next_attempt(self):
        self.engine.fail_health=True;self.engine.edit_during_health=True
        with self.assertRaisesRegex(RuntimeError,'recovery needed'):self.execute()
        self.assertEqual(json.loads(self.files[1].read_text())['userEdit'],'keep')
        self.assertEqual(self.engine.inspect('gateway')['Id'],'gateway-id')
        with self.assertRaisesRegex(RuntimeError,'previous stack synchronization needs recovery'):self.execute()
    def test_compose_only_is_explicit_and_still_updates_retained_definition(self):
        self.config['stackMode']='compose-only';self.config.pop('portainerStackFiles');self.engine.files=[self.files[0]]
        self.assertEqual(self.execute()['status'],'updated')
        self.assertEqual(json.loads(self.files[0].read_text())['services']['gateway']['image'],NEW)
        self.assertEqual(json.loads(self.files[1].read_text())['services']['gateway']['image'],OLD)


if __name__=='__main__':unittest.main()
