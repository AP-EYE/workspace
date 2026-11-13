"""Check #138 consumers against an immutable #155 tree without changing either branch."""

import argparse
import hashlib
import io
import json
import os
import secrets
import subprocess
import sys
import tarfile
from pathlib import Path

from .lab import save

VERIFY = r'''
import copy,json,pathlib,socket,sys
from unittest.mock import patch
from ap_eye.evidence import read_evidence
from ap_eye.evidence_reuse import assess_reuse
from ap_eye.verdict import judge_read
from scopeweaver_lab.routes_cases import configuration
from scopeweaver_lab.routes_config import experiment_config
params=json.load(sys.stdin)
fixture=json.loads(pathlib.Path(params['fixture']).read_text(encoding='utf8'))
with patch('socket.socket',side_effect=AssertionError('offline compatibility check')):
 actual=assess_reuse(fixture['scan'],**fixture['requirements'])
 assert actual==fixture['expected']
 verified={**fixture['requirements'],'require_verified_identity':True}
 assert not assess_reuse(fixture['scan'],**verified)['compatible']
 current={**fixture['requirements'],'temporal_scope':'current'}
 assert not assess_reuse(fixture['scan'],**current)['compatible']
 rows_checked=0;legacy_rows=0;mismatches=[];sources=[]
 for source in params['measurements']:
  folder=pathlib.Path(source);manifest=json.loads((folder/'manifest.json').read_text(encoding='utf8'))
  cases={c['case_id']:c for c in manifest['cases']}
  used=0
  for file in sorted((folder/'runs').glob('*.json')):
   row=json.loads(file.read_text(encoding='utf8'))
   if folder.name=='2026-11-05-isolated' and row['mode']!='executor':continue
   case=cases[row['case_id']]
   config=experiment_config(configuration(case),self_account=case['owner'] if case['owner']==case['reader'] else None)
   evidence=([e for f in row['configured']['findings'] for e in f['evidence']] if row['route']=='D'
     else [e['envelope']['evidence'] for e in row['final']['events'] if e['envelope'].get('evidence') and e['target_indexes']])
   for item in evidence:
    interpreted=read_evidence(item,evidence_version=1)
    assert interpreted['visibility'] is None and interpreted['observed_at'] is None
    assert set(interpreted['extraction'].values())=={'legacy_uncollected'}
    legacy_rows+=1
   indexed={e['account']:e for e in evidence}
   owner,reader=case['owner'],case['reader']
   if owner not in indexed or reader not in indexed:
    verdict='보류'
   else:
    def internal(e):return {'account':e['account'],'status':e['status'],'error':e['error'],
      'body':{'id':e['record_id'],'owner':e['owner']} if e['record_id'] is not None else None}
    obj=config.apis[0].objects[0]
    verdict,_=judge_read(obj.object_id,internal(indexed[owner]),internal(indexed[reader]),
      obj.policy.as_dict() if obj.policy else None,owner_account=owner,other_account=reader,
      owner_principal=config.account(owner).principal,other_principal=config.account(reader).principal)
   if verdict!=row['verdict']:mismatches.append({'file':str(file),'before':row['verdict'],'after':verdict})
   rows_checked+=1;used+=1
  sources.append({'folder':folder.name,'rows':used,'measurement_commit':manifest['implementation_commit']})
 print(json.dumps({'fixture_matches':True,'unverified_identity_held':True,'current_state_held':True,
   'recorded_runs_replayed':rows_checked,'legacy_evidence_rows_read':legacy_rows,
   'v1_missing_visibility_and_time_remain_unknown':True,'verdict_mismatches':mismatches,'sources':sources,
   'new_model_or_target_calls':0,'note':'offline replay and synthetic v2 fixture; not a v2 Worker live run'}))
 assert not mismatches
'''


def check(product_ref, output, measurements):
    root = Path(__file__).resolve().parents[2]
    if output.exists():
        raise ValueError("Use a new output directory")
    ref = subprocess.check_output(["git", "rev-parse", "--verify", product_ref + "^{commit}"], cwd=root, text=True).strip()
    consumer = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    work = root / "src/.runtime" / ("compat155-" + secrets.token_hex(5))
    work.mkdir(parents=True)
    fixture_path = "docs/research/2026-11-13-policy-contract/runs/product-v2/fixture-v2.json"
    dataset = "docs/akto/baseline/runs/20261021-memos090-har/provenance/cases.jsonl"
    archive = subprocess.check_output(["git", "archive", ref, "src", fixture_path, dataset], cwd=root)
    with tarfile.open(fileobj=io.BytesIO(archive)) as package:
        package.extractall(work, filter="data")
    hashes = {"consumer": {}, "product": {}}
    for file in sorted((work / "src/ap_eye").rglob("*.py")):
        hashes["product"][file.relative_to(work).as_posix()] = hashlib.sha256(file.read_bytes()).hexdigest()
    files = list((root / "src/scopeweaver_lab").glob("*.py")) + list((root / "src/scopeweaver_lab").glob("*.lock.json"))
    files += [root / "src/route_comparison.py", root / "src/ap_eye/tests/test_model_call_budget.py",
              *list((root / "src/ap_eye/tests").glob("test_route_*.py"))]
    for file in files:
        relative = file.relative_to(root)
        target = work / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        raw = file.read_bytes(); target.write_bytes(raw)
        hashes["consumer"][relative.as_posix()] = hashlib.sha256(raw).hexdigest()
    output.mkdir(parents=True)
    tests = ["test_route_schedule", "test_route_comparison", "test_route_self_control", "test_route_accounting",
             "test_route_journal", "test_evidence_v2", "test_evidence", "test_verdict", "test_configured_scan",
             "test_model_call_budget", "test_worker_integration"]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
    tested = subprocess.run([sys.executable, "-B", "-m", "unittest", *["ap_eye.tests." + t for t in tests], "-v"],
                             cwd=work / "src", env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    (output / "tests.txt").write_bytes(tested.stdout)
    params = {"fixture": str(work / fixture_path), "measurements": [str(Path(p).resolve()) for p in measurements]}
    replay = subprocess.run([sys.executable, "-B", "-c", VERIFY], cwd=work / "src", env=env,
                            input=json.dumps(params).encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    (output / "replay.json").write_bytes(replay.stdout)
    if replay.returncode:
        (output / "replay-error.txt").write_bytes(replay.stderr)
    summary = {"product_ref": ref, "consumer_head": consumer, "source_sha256": hashes,
               "tests_exit_code": tested.returncode, "replay_exit_code": replay.returncode,
               "scope": "isolated source overlay; local HTTP unit tests and offline evidence replay; no live Worker/model/Akto",
               "fixture_sha256": hashlib.sha256((work / fixture_path).read_bytes()).hexdigest()}
    save(output / "compatibility.json", summary)
    print(json.dumps({k: summary[k] for k in ("product_ref", "consumer_head", "tests_exit_code", "replay_exit_code")}))
    if tested.returncode or replay.returncode:
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--product-ref", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--measurements", type=Path, nargs="+", required=True)
    args = parser.parse_args()
    check(args.product_ref, args.output, args.measurements)
