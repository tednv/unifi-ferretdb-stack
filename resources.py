#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Create or verify only the external resources in a generated deployment manifest."""
import argparse,json,pathlib,subprocess


def run(*args,check=True):
    result=subprocess.run(args,capture_output=True)
    if check and result.returncode:
        raise RuntimeError('Resource command failed; output suppressed')
    return result


def create(directory):
    directory=pathlib.Path(directory).resolve()
    if (directory/'.owner').read_text()!='ferretdb-deployment-kit-v1':
        raise RuntimeError('Unknown deployment directory')
    resources=json.loads((directory/'resources-private.json').read_text())
    network=resources['network'];project=network.removesuffix('-database')
    objects=[('network',network)]+[('volume',name) for name in resources['volumes']]
    # Verify all collisions before creating anything.
    missing=[]
    for kind,name in objects:
        result=run('docker',kind,'inspect',name,check=False)
        if result.returncode:
            missing.append((kind,name));continue
        existing=json.loads(result.stdout)[0]
        if (existing.get('Labels') or {}).get('io.ferretdb.deployment')!=project:
            raise RuntimeError('Resource name belongs to another deployment')
    for kind,name in missing:
        args=['docker',kind,'create','--label','io.ferretdb.deployment='+project]
        if kind=='network':args+=['--internal']
        run(*args,name)
    return {'resourcesReady':True,'created':len(missing),'removed':0}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--state',required=True)
    print(json.dumps(create(parser.parse_args().state)))
