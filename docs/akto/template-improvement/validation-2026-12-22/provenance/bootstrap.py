import json,hashlib,sys
from pathlib import Path
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT/'outputs/issue335-full-20261217'))
import run_full_akto as old
ROLE='RERUN383_20261222'
PREFIX='R383_'
STOCK=list(old.STOCK)
VARIANTS=['APEYE383_'+s for s in ['MID_NO_PRIVATE_GATE','OWNER_REQ','OWNER_RESP','OWNER_RESP2','OWNER_RESP_POLICY','OWNER_RESP2_POLICY']]

def main():
    private=HERE/'private';private.mkdir(exist_ok=True)
    roles=old.api_request('/api/fetchTestRoles',{})
    (private/'roles-before.json').write_text(json.dumps(roles),encoding='utf8')
    role=next((r for r in roles.get('testRoles',[]) if r.get('name')==ROLE),None)
    if role is None:role=old.api_request('/api/addTestRoles',{'roleName':ROLE,'orConditions':None,'andConditions':None})['selectedRole']
    (private/'role.json').write_text(json.dumps(role),encoding='utf8')
    print(json.dumps({'role_fields':list(role),'role_id':role.get('id'),'roles_fields':list(roles)}),flush=True)
    def content(t):
        r=old.api_request('/api/fetchTestContent',{'originalTestId':t})
        return r if isinstance(r,str) else r['content']
    original={t:content(t) for t in STOCK}
    (private/'stock-original.json').write_text(json.dumps(original),encoding='utf8')
    expected=json.loads((HERE/'templates/sha256.json').read_text())
    assert hashlib.sha256((original['REPLACE_AUTH_TOKEN'].rstrip('\n')+'\n').encode()).hexdigest()==expected['stock_REPLACE_AUTH_TOKEN_sha256']
    mapping={}
    for t in STOCK+VARIANTS:
        text=original[t] if t in STOCK else (HERE/'templates'/f'{t}.yaml').read_text(encoding='utf8')
        if t in VARIANTS:assert hashlib.sha256(text.encode()).hexdigest()==expected[t]
        new=PREFIX+t
        text=text.replace('id: '+t,'id: '+new).replace('subCategory: '+t,'subCategory: '+new).replace('roles_access_context.ATTACKER_TOKEN_ALL','roles_access_context.'+ROLE)
        assert text.splitlines()[0]=='id: '+new
        (private/f'{new}.yaml').write_text(text,encoding='utf8',newline='\n')
        old.api_request('/api/saveTestEditorFile',{'content':text})
        fetched=content(new)
        (private/f'{new}.loaded.yaml').write_text(fetched,encoding='utf8')
        import yaml
        a,b=yaml.safe_load(fetched),yaml.safe_load(text)
        assert {k:v for k,v in a.items() if k!='info'}=={k:v for k,v in b.items() if k!='info'}
        mapping[t]={'run_id':new,'source_sha256':hashlib.sha256((original[t] if t in STOCK else (HERE/'templates'/f'{t}.yaml').read_text(encoding='utf8')).encode()).hexdigest(),'loaded_sha256':hashlib.sha256(fetched.encode()).hexdigest()}
    (HERE/'template-lock.json').write_text(json.dumps(mapping,indent=2),encoding='utf8')
    print(json.dumps({'templates_loaded':len(mapping),'stock_unchanged':True}),flush=True)

if __name__=='__main__':main()
