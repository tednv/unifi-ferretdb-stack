#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Run a candidate gateway through a labelled synthetic OS backup/restore workload."""
import argparse,json,pathlib,subprocess
from gateway_update import inspect,replace


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--config',required=True)
    args=parser.parse_args();config=json.loads(pathlib.Path(args.config).read_text())
    controller=inspect(config['controller'])
    if controller['Config']['Labels'].get('io.ferretdb.deployment')!=config['requiredSyntheticOwnerLabel']:
        raise RuntimeError('Qualification controller is not the selected synthetic stack')
    result=replace(config)
    # Also exercise unchanged images; documentation-only source changes can
    # produce the same application binary and image layers.
    if result['status'] in ['current','synchronized']:
        completed=subprocess.run(config['healthCommand'],capture_output=True,timeout=config.get('healthTimeoutSeconds',900))
        if completed.returncode:raise RuntimeError('Synthetic application acceptance failed')
    print(json.dumps({'qualified':True,'syntheticOnly':True}))
