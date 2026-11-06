"""L2+share variant (L2-VARIANT-share.md). Same cases and seeding as l2_shared.py."""
import l2_run as L
import l2_shared as S

SHARE_FIELDS = {'routine': 'is_public'}  # per-app sharing config (policy input)


def judge(req, path, ledger):
    shared = set()
    for e in ledger:
        f = SHARE_FIELDS.get(e['endpoint'])
        if f:
            st, body = L.get(f"/api/v2/{e['endpoint']}/{e['id']}/", e['owner'])
            if st == 200 and isinstance(body, dict) and body.get(f) is True:
                shared.add((e['endpoint'], e['id']))
    parts = path.strip('/').split('/')
    if len(parts) == 5 and parts[3].isdigit() and (parts[2], int(parts[3])) in shared:
        st, _ = L.get(path, req)
        return 'NORMAL', f'shared by design ({parts[2]}/{parts[3]}), status {st}', st
    rest = [e for e in ledger if (e['endpoint'], e['id']) not in shared]
    v, why, st = L.judge(req, path, rest)
    if shared and v != 'HOLD' and parts[2] in {ep for ep, _ in shared}:
        why += f'; shared excluded {sorted(i for _, i in shared)}'
    return v, why, st


if __name__ == '__main__':
    S.main(judge=judge, out=L.OUT.replace('shared', 'variant'))
