#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Run qualification with an owned synthetic stack, then leave it switched off."""
import argparse,json,pathlib,subprocess,time
from gateway_update import inspect
class Stack:
 def __init__(self,config):self.config=config
 def __enter__(self):
  for name in self.config['containers']:
   data=inspect(name)
   if data['Config'].get('Labels',{}).get('io.ferretdb.deployment')!=self.config['ownerLabel']:raise RuntimeError('Synthetic stack ownership mismatch')
   for bindings in (data['HostConfig'].get('PortBindings') or {}).values():
    if any(b.get('HostIp') not in ['127.0.0.1','::1'] for b in bindings or []):raise RuntimeError('Synthetic stack has public ports')
  try:
   for name in self.config['containers']:
    subprocess.run(['docker','update','--restart=no',name],check=True,capture_output=True)
    if not inspect(name)['State']['Running']:subprocess.run(['docker','start',name],check=True,capture_output=True)
   deadline=time.monotonic()+self.config.get('startupTimeoutSeconds',360)
   while time.monotonic()<deadline:
    if subprocess.run(self.config['readinessCommand'],capture_output=True,timeout=30).returncode==0:return self
    time.sleep(3)
   raise RuntimeError('Synthetic stack readiness failed')
  except Exception:
   self.__exit__(None,None,None);raise
 def __exit__(self,*args):
  failures=[]
  for name in reversed(self.config['containers']):
   try:
    subprocess.run(['docker','update','--restart=no',name],check=True,capture_output=True)
    if inspect(name)['State']['Running']:
     if name==self.config['controller']:
      from os_snapshot import stop
      stop(name)
     else:subprocess.run(['docker','stop','--time','60',name],check=True,capture_output=True,timeout=90)
   except Exception:failures.append(name)
  if failures:raise RuntimeError('Synthetic stack shutdown needs attention')
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--config',required=True);p.add_argument('command',nargs=argparse.REMAINDER);a=p.parse_args();command=a.command[1:] if a.command[:1]==['--'] else a.command
 if not command:p.error('A qualification command is required')
 with Stack(json.loads(pathlib.Path(a.config).read_text())):
  r=subprocess.run(command,capture_output=True,timeout=1200)
  if r.returncode:raise RuntimeError('Synthetic qualification failed; production was not activated')
  print(r.stdout.decode().strip())
