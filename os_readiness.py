#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check OS Network readiness and statistics mode through the authenticated API."""
import argparse,fcntl,hashlib,json,os,pathlib,subprocess,time,urllib.error
from synthetic_acceptance import Client


def authenticated_client(config,container):
    networks=container['NetworkSettings']['Networks']
    network=config.get('network') or next(iter(networks))
    address=networks[network]['IPAddress']
    directory=pathlib.Path(config.get('sessionDirectory',str(pathlib.Path(config['accountFile']).parent/'.health-sessions')))
    directory.mkdir(mode=0o700,parents=True,exist_ok=True)
    if directory.is_symlink() or directory.stat().st_mode & 0o077:raise RuntimeError('Health session directory requires private permissions')
    key=hashlib.sha256((config['controller']+'\n'+config['accountFile']+'\n'+address).encode()).hexdigest()
    cookies=directory/(key+'.cookies')
    with (directory/(key+'.lock')).open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        client=Client({'baseUrl':'https://'+address,'accountFile':config['accountFile'],'timeoutSeconds':8,'cookieFile':str(cookies)})
        try:client.api('/proxy/network/api/self')
        except urllib.error.HTTPError as error:
            if error.code not in [401,403]:raise
            retry=directory/(key+'.retry')
            if retry.exists() and float(retry.read_text())>time.time():raise RuntimeError('Health authentication cooldown is active')
            try:client.login()
            except urllib.error.HTTPError as login_error:
                if login_error.code in [401,403,429]:
                    descriptor=os.open(retry,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
                    with os.fdopen(descriptor,'w') as stream:stream.write(str(time.time()+60))
                raise
            retry.unlink(missing_ok=True)
        # Save session cookies in a private file; GET probes need no stored CSRF token.
        descriptor=os.open(cookies,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600);os.close(descriptor)
        client.cookies.save(ignore_discard=True)
        cookies.chmod(0o600)
        return client


def health(config):
    result=subprocess.run(['docker','inspect',config['controller']],capture_output=True,timeout=15)
    if result.returncode:raise RuntimeError('OS container inspection failed')
    container=json.loads(result.stdout)[0]
    if not container['State']['Running']:raise RuntimeError('OS container is stopped')
    service=subprocess.run(['docker','exec',config['controller'],'systemctl','is-active','--quiet','unifi'],capture_output=True,timeout=15)
    if service.returncode:raise RuntimeError('Network service is not active')
    status=subprocess.run(['docker','exec',config['controller'],'curl','-s','--max-time','5','http://127.0.0.1:8080/status'],capture_output=True,timeout=10)
    if status.returncode or json.loads(status.stdout).get('meta',{}).get('rc') != 'ok':
        raise RuntimeError('Network is still starting')
    client=authenticated_client(config,container)
    if client.api('/proxy/network/status').get('meta',{}).get('rc')!='ok':
        raise RuntimeError('Network API is not ready')
    if client.api('/proxy/network/v2/api/stats/source')!=config.get('readSource','MODERN'):
        raise RuntimeError('Unexpected statistics read source')
    if config.get('managedSoftwareUpdates') and client.api('/api/firmware/schedule') is not None:
        raise RuntimeError('Built-in software scheduler bypasses qualified updates')
    if config.get('expectedOnlineMacs'):
        online=set()
        for site in client.api('/proxy/network/api/self/sites')['data']:
            for device in client.api('/proxy/network/api/s/'+site['name']+'/stat/device')['data']:
                if device.get('adopted') is True and device.get('state')==1:online.add(device['mac'])
        if not set(config['expectedOnlineMacs'])<=online:
            raise RuntimeError('Previously online devices have not reconnected')
    return {'healthy':True}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',required=True)
    args=parser.parse_args()
    try:print(json.dumps(health(json.loads(pathlib.Path(args.config).read_text()))))
    except Exception:
        print(json.dumps({'healthy':False}))
        raise SystemExit(1)
