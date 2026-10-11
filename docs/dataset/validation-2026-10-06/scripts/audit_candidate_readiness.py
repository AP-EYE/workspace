"""Freeze public artifacts and source observations; no credentials are exported."""
import hashlib,json,subprocess
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]; OUT=ROOT/'validation/evidence'
def rev(name): return subprocess.check_output(['git','-C',str(ROOT/'upstream'/name),'rev-parse','HEAD'],text=True).strip()
def check(name,path,needles,meaning):
    p=ROOT/'upstream'/name/path; text=p.read_text(encoding='utf8')
    assert all(n in text for n in needles),(name,path,needles)
    return dict(repository=name,commit=rev(name),path=path,sha256=hashlib.sha256(p.read_bytes()).hexdigest(),confirmed_strings=needles,observation=meaning,level='source inspection only; not runtime')
observations=[
check('Memos','server/memo.go',['memo.Visibility == api.Private','memo.CreatorID != userID','memoFind.VisibilityList = visibilityList'],'detail enforces private ownership; requested visibility replaces initial list authorization projection; HTTP reproduction independently saved'),
check('BolaZ','README.md',['Python3.9,JDK11','primary and foreign key','CodeQL'],'analyzer needs source/database configuration; README does not supply a frozen 8-case deployment/normal-label benchmark'),
check('BACScan','README.md',['simplified version','manually backfill'],'released crawler differs from paper; do not claim paper-wide reproduction'),
check('MusicWebsite','music-server/src/main/java/com/yin/music/controller/CollectController.java',['SessionUser.requireUserId(session)','!currentUserId.equals(userId)','/collection/detail'],'current checkout rejects nonowner collection detail; cannot use latest branch as the papers vulnerable snapshot'),
check('Mall','mall-portal/src/main/java/com/macro/mall/portal/service/impl/OmsPortalOrderServiceImpl.java',['public OmsOrderDetail detail(Long orderId)','orderMapper.selectByPrimaryKey(orderId)','不能删除他人订单'],'detail looks up order ID; other operations enforce membership. Candidate only; full auth/DB/HTTP reproduction not done'),
check('BookStore','bookstore_server/src/main/java/com/huang/store/controller/CartController.java',['/getCartList','@RequestParam("account")String account','cartService.getCartsByPage(account, page, pageSize)'],'caller-provided account reaches cart lookup; requires full deployment and policy evidence before labeling'),
check('OnlineExam','springboot/src/main/java/com/exam/controller/ScoreController.java',['/score/{studentId}','scoreService.findById(studentId)'],'lookup is tied to request studentId; no authenticated principal in this handler; whole auth boundary not runtime-verified'),
check('IceCMS','IceCMS-ment/src/main/java/com/ttice/icewkment/controller/frontend/WebUserController.java',['/getUserInfobyid/{id}','userMapper.selectById(id)'],'user lookup exists; per-field public/private policy and frontend/backend auth need independent verification'),
]
inventories={}
for name in ('BolaZ','BACScan'):
    files=subprocess.check_output(['git','-C',str(ROOT/'upstream'/name),'ls-files'],text=True).splitlines()
    inventories[name]={'commit':rev(name),'tracked_files':files,'decision':'full pool excluded from frozen v1; deploy pins + independently labeled normal/attack cases not established by the audited artifact'}
result={'observations':observations,'inventories':inventories,'decision':{'VAmPI':'accept functional regression only','wger':'accept verified paths only; mealitem diagnostic excluded','BACScan':'accept Memos tested subset only; do not count paper 20 as reproduced','BolaZ':'exclude from v1 rather than retain an indefinite required candidate; runtime not run'}}
(OUT/'candidate-audit.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
print('8 source observations validated; frozen decisions recorded')
