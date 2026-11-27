#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Native backup/restore acceptance for an explicitly labelled synthetic OS stack."""
import argparse,http.cookiejar,json,pathlib,secrets,ssl,subprocess,time,urllib.parse,urllib.request

TABLES=['stat_buckets_of_'+name for name in ['5_minutes','1_hour','8_hours','1_month']]
FIXTURE='ferretdbDeploymentSyntheticArchiveFixture'


class Client:
    def __init__(self,config):
        self.config=config;self.base=config['baseUrl'];self.token=None
        # The staging server uses the vendor-generated self-signed certificate.
        self.cookies=http.cookiejar.LWPCookieJar(config['cookieFile']) if config.get('cookieFile') else http.cookiejar.CookieJar()
        if config.get('cookieFile'):
            try:self.cookies.load(ignore_discard=True)
            except (OSError,http.cookiejar.LoadError):pass
        self.op=urllib.request.build_opener(urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(self.cookies),
            urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
    def api(self,path,body=None,method=None):
        headers={'Content-Type':'application/json','Origin':self.base,'Referer':self.base+'/'}
        if self.token:headers['X-CSRF-Token']=self.token
        request=urllib.request.Request(self.base+path,
            data=None if body is None else json.dumps(body).encode(),headers=headers,method=method)
        with self.op.open(request,timeout=self.config.get('timeoutSeconds',90)) as response:
            self.token=response.headers.get('X-CSRF-Token',self.token)
            raw=response.read();return json.loads(raw) if raw else None
    def login(self):
        account=json.loads(pathlib.Path(self.config['accountFile']).read_text())
        self.api('/api/auth/login',{**account,'rememberMe':False})


def sql(config,query):
    result=subprocess.run(['docker','exec','-i',config['controller'],'runuser','-u','postgres','--',
        'psql','-XqAt','-v','ON_ERROR_STOP=1','-d','unifi-network'],
        input=query.encode(),capture_output=True,timeout=90)
    if result.returncode:raise RuntimeError('Synthetic native statistics SQL check failed')
    return result.stdout.decode().strip()


def rows(config):
    return [json.loads(sql(config,"SELECT coalesce(json_agg(x ORDER BY keys,timestamp),'[]') FROM "
        "(SELECT timestamp,finalized,name,keys,encode(data,'hex') AS payload FROM stats.%s WHERE name='%s') x;"%(table,FIXTURE))) for table in TABLES]


def ready(config):
    deadline=time.monotonic()+300
    client=None
    while time.monotonic()<deadline:
        try:
            service=subprocess.run(['docker','exec',config['controller'],'systemctl','is-active','--quiet','unifi'],capture_output=True,timeout=15)
            if service.returncode:
                time.sleep(3);continue
            if client is None:
                client=Client(config);client.login()
            if client.api('/proxy/network/v2/api/stats/source')=='MODERN':return client
        except urllib.error.HTTPError as error:
            if error.code in [401,403,429]:
                client=None;time.sleep(60 if error.code==429 else 15)
        except Exception:pass
        time.sleep(3)
    raise RuntimeError('Synthetic OS did not become ready with MODERN enabled')


def test(config):
    if config.get('syntheticOnly') is not True:raise RuntimeError('Synthetic stack acknowledgement required')
    inspected=json.loads(subprocess.check_output(['docker','inspect',config['controller']]))[0]
    if inspected['Config']['Labels'].get('io.ferretdb.deployment')!=config['requiredOwnerLabel']:
        raise RuntimeError('Synthetic ownership label mismatch')
    client=ready(config);checks=0
    if client.api('/proxy/network/api/s/default/stat/device').get('data'):
        raise RuntimeError('Synthetic qualification requires a controller without adopted devices')
    if config.get('managedSoftwareUpdates') and client.api('/api/firmware/schedule') is not None:
        raise RuntimeError('Built-in software updates are not managed by this deployment')
    for path in ['/proxy/network/status','/proxy/network/api/self',
        '/proxy/network/api/s/default/stat/health','/proxy/network/api/s/default/stat/sysinfo',
        '/proxy/network/api/s/default/rest/setting','/proxy/network/api/s/default/rest/networkconf',
        '/proxy/network/v2/api/stats/schemas']:
        result=client.api(path)
        if isinstance(result,dict) and result.get('meta',{}).get('rc')=='error':
            raise RuntimeError('Synthetic application feature check failed')
        checks+=1
    if any(rows(config)):raise RuntimeError('Retained synthetic fixture requires inspection')
    for table in TABLES:
        sql(config,"INSERT INTO stats.%s(timestamp,finalized,name,keys,data) VALUES "
            "(date_trunc('hour',now())-interval '1 hour'+interval '0.123456 seconds',true,'%s',"
            "ARRAY['synthetic-native',NULL,'synthetic-λ'],decode('a0','hex'));"%(table,FIXTURE))
    expected=rows(config)
    result=client.api('/proxy/network/api/s/default/cmd/backup',{'cmd':'backup','days':7})
    path=result['data'][0]['url'];parsed=urllib.parse.urlsplit(path)
    if parsed.scheme or parsed.netloc or not parsed.path.startswith('/dl/backup/') or '..' in parsed.path:
        raise RuntimeError('Unexpected backup download path')
    with client.op.open(client.base+'/proxy/network'+path,timeout=120) as response:
        archive=response.read(64*1024*1024+1)
    if not 0<len(archive)<=64*1024*1024:raise RuntimeError('Unexpected archive size')
    groups=client.api('/proxy/network/api/s/default/rest/usergroup')['data']
    canary=client.api('/proxy/network/api/s/default/rest/usergroup',
        {'name':'synthetic-deployment-restore-canary','qos_rate_max_down':1024,'qos_rate_max_up':2048})['data'][0]['_id']
    for table in TABLES:sql(config,"UPDATE stats.%s SET finalized=false WHERE name='%s';"%(table,FIXTURE))
    sql(config,"DELETE FROM stats.%s WHERE name='%s';"%(TABLES[0],FIXTURE))
    client.api('/proxy/network/v2/api/stats/source','LEGACY','PUT')
    boundary='synthetic-'+secrets.token_hex(16)
    body=(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="synthetic.unf"\r\n'
          'Content-Type: application/octet-stream\r\n\r\n').encode()+archive+f'\r\n--{boundary}--\r\n'.encode()
    request=urllib.request.Request(client.base+'/proxy/network/upload/backup',data=body,
        headers={'Content-Type':'multipart/form-data; boundary='+boundary,'X-CSRF-Token':client.token})
    with client.op.open(request,timeout=120) as response:uploaded=json.load(response)
    client.api('/proxy/network/api/s/default/cmd/backup',{'cmd':'restore','backup_id':uploaded['data'][0]['backup_id']})
    time.sleep(3);client=ready(config)
    deadline=time.monotonic()+180
    while time.monotonic()<deadline:
        current=client.api('/proxy/network/api/s/default/rest/usergroup')['data']
        if rows(config)==expected and not any(group['_id']==canary for group in current):break
        time.sleep(3)
    else:raise RuntimeError('Synthetic archive did not restore native tables and configuration')
    for table in TABLES:sql(config,"DELETE FROM stats.%s WHERE name='%s';"%(table,FIXTURE))
    return {'passed':True,'syntheticOnly':True,'featureReads':checks,'nativeTablesRestored':4,
        'encryptedApplicationBackupRoundTrip':True,'configurationCanaryRemoved':True,
        'modernRestoredFromBackup':True,'nativeMicrosecondsNullUnicodeAndBytesPreserved':True,
        'syntheticFixturesRemoved':True}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--config',required=True)
    arguments=parser.parse_args();config=json.loads(pathlib.Path(arguments.config).read_text())
    result=test(config);pathlib.Path(config['resultFile']).write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result))
