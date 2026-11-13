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
with patch('socket.socket',side_effect=AssertionError('offline compatibility check')):
 fixtures_checked=[]
 for source in params['fixtures']:
  fixture=json.loads(pathlib.Path(source).read_text(encoding='utf8'))
  actual=assess_reuse(fixture['scan'],**fixture['requirements'])
  assert actual==fixture['expected'], (source,actual)
  verified={**fixture['requirements'],'require_verified_identity':True}
  assert not assess_reuse(fixture['scan'],**verified)['compatible']
  current={**fixture['requirements'],'temporal_scope':'current'}
  assert not assess_reuse(fixture['scan'],**current)['compatible']
  fixtures_checked.append({'file':source,'evidence_version':fixture['scan']['execution']['evidence_version'],
    'runtime_version':fixture['scan']['execution']['runtime_version'],'expected_matched':True})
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
 print(json.dumps({'fixture_matches':True,'fixtures':fixtures_checked,'unverified_identity_held':True,'current_state_held':True,
   'recorded_runs_replayed':rows_checked,'legacy_evidence_rows_read':legacy_rows,
   'v1_missing_visibility_and_time_remain_unknown':True,'verdict_mismatches':mismatches,'sources':sources,
   'new_model_or_target_calls':0,'note':'offline replay and synthetic versioned fixtures; not a v2/v3 Worker live run'}))
 assert not mismatches
'''


def check(product_ref, output, measurements, *, merge_tree=False):
    root = Path(__file__).resolve().parents[2]
    if output.exists():
        raise ValueError("Use a new output directory")
    ref = subprocess.check_output(["git", "rev-parse", "--verify", product_ref + "^{commit}"], cwd=root, text=True).strip()
    consumer = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    work = root / "src/.runtime" / ("compat155-" + secrets.token_hex(5))
    work.mkdir(parents=True)
    fixture_paths = ["docs/research/2026-11-13-policy-contract/runs/product-v2/fixture-v2.json"]
    if merge_tree:
        for path in ("docs/research/2026-11-13-policy-contract/runs/product-v3/fixture-v3.json",
                     "docs/research/2026-11-13-policy-contract/runs/review-final/fixture-v3.json",
                     "docs/research/2026-11-13-policy-contract/runs/merge-audit/fixture-v3.json",
                     "docs/research/2026-11-13-policy-contract/runs/review-final/query-fixture.json"):
            exists = subprocess.run(["git", "cat-file", "-e", ref + ":" + path], cwd=root,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if not exists.returncode:
                fixture_paths.append(path)
    dataset = "docs/akto/baseline/runs/20261021-memos090-har/provenance/cases.jsonl"
    baseline = "docs/target-connection/2026-11-02-memos-issue103/report.json"
    tree = ref
    if merge_tree:
        # Computes objects only. It never changes a ref, index, worktree or live lab.
        merged = subprocess.run(["git", "merge-tree", "--write-tree", consumer, ref], cwd=root,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if merged.returncode:
            raise ValueError("Resolve consumer/product merge conflicts before compatibility testing: " + merged.stdout)
        tree = merged.stdout.splitlines()[0].strip()
    archive = subprocess.check_output(["git", "archive", tree, "src", *fixture_paths, dataset, baseline], cwd=root)
    with tarfile.open(fileobj=io.BytesIO(archive)) as package:
        package.extractall(work, filter="data")
    hashes = {"consumer": {}, "product": {}}
    for file in sorted((work / "src/ap_eye").rglob("*.py")):
        hashes["product"][file.relative_to(work).as_posix()] = hashlib.sha256(file.read_bytes()).hexdigest()
    files = [] if merge_tree else list((root / "src/scopeweaver_lab").glob("*.py")) + list((root / "src/scopeweaver_lab").glob("*.lock.json"))
    if not merge_tree:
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
    if merge_tree:
        hashes["merged"] = {p.relative_to(work).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                            for p in sorted((work / "src").rglob("*.py"))}
        tests += [name for name in ("test_evidence_v3", "test_query_evidence", "test_scopeweaver_isolation",
                                   "test_route_product_compat", "test_route_wger")
                  if (work / "src/ap_eye/tests" / (name + ".py")).exists()]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
    tested = subprocess.run([sys.executable, "-B", "-m", "unittest", *["ap_eye.tests." + t for t in tests], "-v"],
                             cwd=work / "src", env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    (output / "tests.txt").write_bytes(tested.stdout)
    params = {"fixtures": [str(work / p) for p in fixture_paths], "measurements": [str(Path(p).resolve()) for p in measurements]}
    replay = subprocess.run([sys.executable, "-B", "-c", VERIFY], cwd=work / "src", env=env,
                            input=json.dumps(params).encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    (output / "replay.json").write_bytes(replay.stdout)
    if replay.returncode:
        (output / "replay-error.txt").write_bytes(replay.stderr)
    node_results = {}
    if merge_tree:
        for script in ("src/platform_demo/test_scan_provenance.mjs", "src/platform_demo/test_ops_scan.mjs"):
            if (work / script).exists():
                result = subprocess.run(["node", script], cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                node_results[script] = result.returncode
                (output / (Path(script).stem + ".txt")).write_bytes(result.stdout)
    summary = {"product_ref": ref, "consumer_head": consumer, "merged_tree": tree if merge_tree else None,
               "source_sha256": hashes, "node_exit_codes": node_results,
               "tests_exit_code": tested.returncode, "replay_exit_code": replay.returncode,
               "scope": "isolated automatic merge tree" if merge_tree else "isolated source overlay",
               "network_scope": "local HTTP unit tests and offline evidence replay; no live Worker/model/Akto",
               "fixture_sha256": {p: hashlib.sha256((work / p).read_bytes()).hexdigest() for p in fixture_paths}}
    save(output / "compatibility.json", summary)
    print(json.dumps({k: summary[k] for k in ("product_ref", "consumer_head", "tests_exit_code", "replay_exit_code")}))
    if tested.returncode or replay.returncode or any(node_results.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--product-ref", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--measurements", type=Path, nargs="+", required=True)
    parser.add_argument("--merge-tree", action="store_true", help="Test the automatic combined Git tree without changing either branch")
    args = parser.parse_args()
    check(args.product_ref, args.output, args.measurements, merge_tree=args.merge_tree)
