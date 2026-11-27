# SPDX-License-Identifier: GPL-3.0-or-later
"""Check authenticated probe session reuse without contacting a controller."""
import http.cookiejar,pathlib,tempfile,unittest,urllib.error
from unittest.mock import patch,Mock
import os_readiness as readiness

class SessionTests(unittest.TestCase):
    def test_private_session_is_reused_without_another_login(self):
        logins=[]
        class Client:
            def __init__(self,config):
                self.cookies=http.cookiejar.LWPCookieJar(config['cookieFile'])
                try:self.cookies.load(ignore_discard=True)
                except OSError:pass
            def api(self,path):
                if not list(self.cookies):raise urllib.error.HTTPError(path,401,'Unauthorized',{},None)
                return {'data':[]}
            def login(self):
                logins.append(True)
                self.cookies.set_cookie(http.cookiejar.Cookie(0,'session','synthetic',None,False,'example.invalid',False,False,'/',True,True,None,True,None,None,{}))
        with tempfile.TemporaryDirectory() as directory:
            config={'controller':'synthetic-os','accountFile':directory+'/account.json','sessionDirectory':directory+'/sessions'}
            container={'NetworkSettings':{'Networks':{'synthetic':{'IPAddress':'127.0.0.1'}}}}
            with patch.object(readiness,'Client',Client):
                readiness.authenticated_client(config,container)
                readiness.authenticated_client(config,container)
            self.assertEqual(len(logins),1)
            self.assertEqual(pathlib.Path(config['sessionDirectory']).stat().st_mode & 0o777,0o700)
            self.assertEqual(next(pathlib.Path(config['sessionDirectory']).glob('*.cookies')).stat().st_mode & 0o777,0o600)

    def test_rate_limit_does_not_trigger_another_login(self):
        with tempfile.TemporaryDirectory() as directory:
            config={'controller':'synthetic-os','accountFile':directory+'/account.json'}
            container={'NetworkSettings':{'Networks':{'synthetic':{'IPAddress':'127.0.0.1'}}}}
            client=Mock();client.api.side_effect=urllib.error.HTTPError('/self',429,'Limited',{},None)
            with patch.object(readiness,'Client',return_value=client):
                with self.assertRaises(urllib.error.HTTPError):readiness.authenticated_client(config,container)
            client.login.assert_not_called()

    def test_inactive_network_does_not_attempt_login(self):
        import json
        container={'State':{'Running':True}}
        with patch.object(readiness.subprocess,'run',side_effect=[Mock(returncode=0,stdout=json.dumps([container]).encode()),Mock(returncode=3)]),patch.object(readiness,'authenticated_client') as connect:
            with self.assertRaisesRegex(RuntimeError,'not active'):readiness.health({'controller':'synthetic-os'})
            connect.assert_not_called()

    def test_rejected_login_is_not_repeated_during_cooldown(self):
        with tempfile.TemporaryDirectory() as directory:
            config={'controller':'synthetic-os','accountFile':directory+'/account.json'}
            container={'NetworkSettings':{'Networks':{'synthetic':{'IPAddress':'127.0.0.1'}}}}
            client=Mock();client.api.side_effect=urllib.error.HTTPError('/self',401,'Unauthorized',{},None)
            client.login.side_effect=urllib.error.HTTPError('/login',429,'Limited',{},None)
            with patch.object(readiness,'Client',return_value=client):
                with self.assertRaises(urllib.error.HTTPError):readiness.authenticated_client(config,container)
                with self.assertRaisesRegex(RuntimeError,'cooldown'):readiness.authenticated_client(config,container)
            self.assertEqual(client.login.call_count,1)

if __name__=='__main__':unittest.main()
