#!/usr/bin/env bash
set -u
if [[ -z "${NS:-}" ]]; then
  echo 'ERROR: NS must be set' >&2
  exit 2
fi
python3 - <<'PY'
import base64
import json
import os
import subprocess
import sys
import time

ns = os.environ['NS']

def fail(message):
    print('FAIL: ' + message)
    sys.exit(1)

def error(message):
    print('ERROR: ' + message, file=sys.stderr)
    sys.exit(2)

def get(kind, name=None):
    cmd = ['kubectl', '-n', ns, 'get', kind]
    if name:
        cmd += [name, '--ignore-not-found']
    cmd += ['-o', 'json']
    try:
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        error('Kubernetes API request failed')
    if result.returncode:
        error('Kubernetes API request failed')
    if not result.stdout.strip():
        return None
    try:
        return json.loads(result.stdout)
    except (ValueError, UnicodeDecodeError):
        error('Kubernetes API returned invalid JSON')

def sources_ok(spec):
    volumes = {v.get('name'): v for v in spec.get('volumes', [])}
    config = volumes.get('settings', {}).get('configMap', {})
    secret = volumes.get('credentials', {}).get('secret', {})
    if config.get('name') != 'app-settings' or secret.get('secretName') != 'app-credentials':
        return False
    if config.get('optional', False) or secret.get('optional', False):
        return False
    if config.get('items') and config['items'] != [{'key': 'app.conf', 'path': 'app.conf'}]:
        return False
    if secret.get('items') and secret['items'] != [{'key': 'token', 'path': 'token'}]:
        return False
    containers = [c for c in spec.get('containers', []) if c.get('name') == 'app']
    if len(containers) != 1:
        return False
    mounts = {m.get('name'): m for m in containers[0].get('volumeMounts', [])}
    for name, path in [('settings', '/etc/mount-demo/config'), ('credentials', '/etc/mount-demo/credentials')]:
        mount = mounts.get(name, {})
        if mount.get('mountPath') != path or mount.get('subPath') or mount.get('subPathExpr'):
            return False
    return True

cm = get('configmap', 'app-settings')
secret = get('secret', 'app-credentials')
if not cm or not secret:
    fail('the required ConfigMap or Secret is missing')
if cm.get('data') != {'app.conf': 'mode=production\nfeature=enabled\n'} or cm.get('binaryData'):
    fail('ConfigMap data was changed')
try:
    encoded = secret.get('data', {})
    valid_secret = set(encoded) == {'token'} and base64.b64decode(encoded['token'], validate=True) == b'synthetic-mount-token'
except (ValueError, TypeError):
    valid_secret = False
if not valid_secret:
    fail('Secret data was changed')

deployment = get('deployment', 'mount-demo')
if not deployment:
    fail('Deployment is missing')
if not sources_ok(deployment.get('spec', {}).get('template', {}).get('spec', {})):
    fail('Deployment volume sources or mount paths are incorrect')
if deployment.get('spec', {}).get('replicas', 1) != 1:
    fail('Deployment must retain one replica')

# Once the specification is fixed, allow Kubernetes time to replace the pod.
deadline = time.monotonic() + 120
while True:
    deployment = get('deployment', 'mount-demo')
    if not deployment:
        fail('Deployment is missing')
    status = deployment.get('status', {})
    generation = deployment.get('metadata', {}).get('generation', 0)
    if (status.get('observedGeneration', 0) >= generation and
            status.get('updatedReplicas', 0) == 1 and
            status.get('replicas', 0) == 1 and
            status.get('availableReplicas', 0) == 1):
        replicasets = get('replicasets')
        pods = get('pods')
        uid = deployment.get('metadata', {}).get('uid')
        rs_uids = {r.get('metadata', {}).get('uid') for r in replicasets.get('items', [])
                   if any(o.get('uid') == uid and o.get('controller') for o in r.get('metadata', {}).get('ownerReferences', []))}
        candidates = [p for p in pods.get('items', [])
                      if not p.get('metadata', {}).get('deletionTimestamp')
                      and any(o.get('uid') in rs_uids and o.get('controller') for o in p.get('metadata', {}).get('ownerReferences', []))
                      and any(c.get('type') == 'Ready' and c.get('status') == 'True' for c in p.get('status', {}).get('conditions', []))
                      and sources_ok(p.get('spec', {}))]
        if len(candidates) == 1:
            pod = candidates[0]['metadata']['name']
            break
    if time.monotonic() >= deadline:
        fail('Deployment did not become ready with the requested mounts')
    time.sleep(2)

# The command emits only a status marker, never either file's contents.
check = "if printf 'mode=production\\nfeature=enabled\\n' | cmp -s - /etc/mount-demo/config/app.conf && printf '%s' 'synthetic-mount-token' | cmp -s - /etc/mount-demo/credentials/token; then printf OK; else printf MISMATCH; fi"
try:
    result = subprocess.run(['kubectl', '-n', ns, 'exec', pod, '-c', 'app', '--', 'sh', '-c', check],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=20)
except (OSError, subprocess.TimeoutExpired):
    error('could not inspect mounted files')
if result.returncode:
    error('could not inspect mounted files')
if result.stdout != b'OK':
    fail('mounted file contents are incorrect')
print('PASS')
PY
