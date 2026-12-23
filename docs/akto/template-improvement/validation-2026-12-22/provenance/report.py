import json,hashlib,collections,ast
from pathlib import Path
HERE=Path(__file__).resolve().parent
def pct(n,d):return f'{100*n/d:.2f}'
def main():
    r=json.loads((HERE/'audit.json').read_text(encoding='utf8'))
    assert r['complete'] and r['source_count']==7929 and r['imported']==7528 and r['result_rows']==67752
    assert r['known_exposure_paths']==7 and r['known_exposure_source_count']==893
    g=r['groups'];b=g['baseline'];v=g['policy']
    assert not any(k for k in r['old_baseline_agreement'] if k not in ["('A', 'A')","('N', 'N')","('S', 'S')"])
    assert not any(x.get('unverified_cases',0) for x in g.values())
    delta=v['confirmed_bola_cases']-b['confirmed_bola_cases']
    improvement=100*delta/b['confirmed_bola_cases']
    labels={'baseline':'기본 3종','mid':'기본 + 중간발표 수정','owner':'기본 + 소유자 관련 2종','policy':'기본 + 소유자 관련 2종 및 정책','improved_only':'개선 2종만 단독 사용'}
    lines=['# Akto 개선 템플릿 7,929건 재실행 결과','',
      f"이 개발셋에서 확인 노출 경로 발견은 기본 {b['confirmed_paths']}/7개에서 기본·개선 조합 {v['confirmed_paths']}/7개로 바뀌었습니다. 경로 발견 비율은 {pct(b['confirmed_paths'],7)}%에서 {pct(v['confirmed_paths'],7)}%로 {100*(v['confirmed_paths']-b['confirmed_paths'])/7:.2f}%p 증가했습니다.",
      '',
      f"실제 권한 위반 경고가 연결된 원본 요청은 {b['confirmed_bola_cases']:,}건에서 {v['confirmed_bola_cases']:,}건으로 {delta:,}건 늘었습니다. 이 원본 연결 수의 상대 증가는 {improvement:.2f}%입니다. 공개 프로필 오경고가 연결된 원본은 {b.get('false_alert_cases',0):,}건과 {v.get('false_alert_cases',0):,}건으로 같습니다.",
      '',
      '원본 7,929건의 저장된 인증값과 GET 요청을 현재 앱에 다시 보내 당시 Akto 입력과 HTTP 상태 및 응답 본문이 모두 일치함을 확인했습니다. 기존 컬렉션 1,759개를 재사용했습니다. 등록된 200 응답 7,528건에 템플릿 9종을 적용한 결과 67,752행을 수집했습니다. 기존 미등록 404 응답 401건은 분모에서 별도로 표시했습니다.',
      '',
      '| 조합 | 경고한 원본 수 | 실제 권한 위반 확인 | 오경고 확인 | 검사 후 무경고 | 전부 건너뜀 | 확인 노출 경로 발견 |',
      '|---|---:|---:|---:|---:|---:|---:|']
    for name,label in labels.items():
        x=g[name]
        assert not x.get('mixed_cases',0)
        assert x['alert']==x.get('confirmed_bola_cases',0)+x.get('false_alert_cases',0)
        assert x['alert']+x.get('tested_no_alert',0)+x.get('skipped',0)==7528
        lines.append(f"| {label} | {x['alert']:,} | {x.get('confirmed_bola_cases',0):,} | {x.get('false_alert_cases',0):,} | {x.get('tested_no_alert',0):,} | {x.get('skipped',0):,} | {x['confirmed_paths']}/7 |")
    lines.extend(['',
      '| 앱·조회 유형 | 기본판 실제 권한 위반 확인 | 기본 + 개선·정책 실제 권한 위반 확인 |',
      '|---|---:|---:|'])
    for key,values in sorted(r['by_api']['baseline'].items()):
        app,api=ast.literal_eval(key)
        by_api_value=r['by_api']['policy'][key]
        lines.append(f"| {app} {api} | {values.get('confirmed_bola_cases',0):,} | {by_api_value.get('confirmed_bola_cases',0):,} |")
    lines.extend(['',
      '각 행은 같은 원본과 템플릿의 실행 결과를 묶은 값입니다. 조합 중 하나라도 경고하면 경고로 셉니다. 실제 경고 요청의 인증 주체, 반환 객체 소유자, 공개 정책을 대조했습니다. 동일 원본에서 여러 템플릿이 경고해도 이 표에는 한 번만 셉니다.',
      '',
      '공개 API를 제외하는 정책은 개선 템플릿에만 적용됐습니다. 기본 템플릿을 포함한 조합은 기본판에서 발생한 공개 프로필 경고를 그대로 유지합니다. 개선판만 단독 사용한 결과도 비교 표에 포함해 이 차이를 구별했습니다.',
      '',
      '원본을 변형해 생성한 검사 요청을 평가한 결과입니다. 원본 요청의 정상·취약 정답으로 변형 요청의 TP·FP·FN을 계산하지 않았습니다. 경고하지 않은 변형 요청을 전수 정답 판정하지 않아 요청별 재현율·정확도는 산출하지 않았습니다. 같은 경로와 객체를 반복한 요청이 포함돼 있으므로 경고 연결 수를 독립 취약점 수로 해석할 수 없습니다.',
      '',
      '응답 재현 대조의 기준은 #339 당시 Akto에 넣으려고 생성한 HAR입니다. 그보다 이전의 개발 로그 응답과는 #339 당시에도 7,705건 일치, 40건 차이, 184건 해시 미보유로 구분됐습니다. 이번 실험으로 이전 수집 시점의 DB 전체 상태까지 같다고 입증한 것은 아닙니다.',
      '',
      '템플릿은 PR #387의 2883d32d 버전으로 고정했습니다. 기본·개선 9종을 25개 컬렉션씩 같은 작업에 넣어 실행했습니다. 원본 구분용 템플릿 ID와 표시명만 실험용으로 바꾸고 선정·실행·판정 조건의 동일성을 확인했습니다. 공유 공격자 역할은 변경하지 않았습니다. Akto 1.78.5의 인증 교체가 이 역할을 사용한다는 점과 각 묶음 전후 설정을 확인했습니다.',
      '',
      '기본 3종의 재실행 상태를 #339 당시 결과와 원본·템플릿 단위로 전수 대조했습니다. 경고·검사 후 무경고·건너뜀 세 상태의 불일치는 0건입니다. #379 최종 평가 데이터는 이 실험에 사용하지 않았습니다.',
      '',
      '425번 묶음의 첫 실행에서 결과 4개가 누락됐습니다. 해당 실행은 원형 보존하고 묶음 전체를 다시 실행해 완전한 결과로 대체했습니다. 원본 응답이나 발견 결과를 기준으로 일부 사례를 제외하지 않았습니다.',
      '',
      '발표에는 다음처럼 한정해서 사용할 수 있습니다.',
      '',
      f'> #339의 개발 GET 7,929건을 같은 응답이 재현되는 환경에서 다시 실행했습니다. 기본 Akto가 발견한 확인 노출 경로 {b["confirmed_paths"]}/7개에 비해 개선 템플릿을 더한 조합은 {v["confirmed_paths"]}/7개를 발견했습니다. 이 개발셋의 경로 발견 비율은 {100*(v["confirmed_paths"]-b["confirmed_paths"])/7:.2f}%p 증가했고, 공개 프로필 오경고 {v.get("false_alert_cases",0)}건은 남았습니다.',
      '',
      '[사례별 공개용 집계](cases.csv) · [원집계](audit.json) · [집계 및 경고 검증 코드](audit_results.py) · [실행 코드](run.py) · [전체 응답 재현 대조](reuse-before.json) · [설정 해시](template-lock.json)',
      ''])
    (HERE/'RESULTS.md').write_text('\n'.join(lines),encoding='utf8')
    print(json.dumps({'confirmed_source_increase':delta,'relative_increase_pct':improvement,'path_increase_pp':100*(v['confirmed_paths']-b['confirmed_paths'])/7}),flush=True)
if __name__=='__main__':main()
