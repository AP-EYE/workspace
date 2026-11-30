# OPTION 1 파일럿 요약 (pilotA)

> **범위**: #214 공격을 vuln-bank/vulnshop 격리 fixture에 *동형 재현*(페이로드는 label_rules 마커 동형 재구성)해 곽민경 `screening-features/6` window(60초, (api_id, 토큰 actor, 슬롯) 단위)로 측정한 **소규모 파일럿**. BOLA 탐지율·운영성능이 아니며, 임계값은 `threshold_validated=false`(cal 분위수). 지표는 **window 단위**.

## vulnbank

- window 수: train 211 / cal 40 / eval 38 / 공격(라벨) 27 (공격구간 전체 window 27)
- 공격 요청: 재생 106 (attack 라벨 106, unverified 0), 토큰없음(anonymous) 30 → **window 불가**, 인증 76, 공격 window 포함 76; unknown 재생 0
- 상태코드 분포 원본 {'400': 9, '500': 71, '401': 18, '200': 5, '404': 1, '429': 2} vs 재생 {'401': 69, '500': 26, '400': 4, '200': 5, '429': 2}
- 채택 컬럼(Track A): request_count, requests_per_second, auth_failure_ratio, not_found_ratio, other_error_ratio, request_bytes_mean, duration_ms_mean, ua_distinct_count, ua_automation_ratio
- Track B == Track A: True

| 피처 | 정상 present | 공격 present | 공격 missing 사유 |
|---|---:|---:|---|
| request_count | 100.0% (289/289) | 100.0% (27/27) | - |
| requests_per_second | 100.0% (289/289) | 100.0% (27/27) | - |
| distinct_object_count | 100.0% (289/289) | 3.7% (1/27) | {'incomplete_object_ids': 26} |
| sequential_object_ratio | 94.5% (273/289) | 0.0% (0/27) | {'no_numeric_object_steps': 27} |
| sequential_owner_count | 0.0% (0/289) | 0.0% (0/27) | {'no_sequential_owner': 27} |
| owner_other_ratio | 100.0% (289/289) | 0.0% (0/27) | {'no_owner_identity': 27} |
| median_gap_seconds | 97.2% (281/289) | 44.4% (12/27) | {'needs_two_requests': 15} |
| min_gap_seconds | 97.2% (281/289) | 44.4% (12/27) | {'needs_two_requests': 15} |
| auth_failure_ratio | 100.0% (289/289) | 100.0% (27/27) | - |
| not_found_ratio | 100.0% (289/289) | 100.0% (27/27) | - |
| other_error_ratio | 100.0% (289/289) | 100.0% (27/27) | - |
| response_bytes_mean | 100.0% (289/289) | 100.0% (27/27) | - |
| response_bytes_max | 100.0% (289/289) | 100.0% (27/27) | - |
| response_bytes_sum | 100.0% (289/289) | 100.0% (27/27) | - |
| request_bytes_mean | 100.0% (289/289) | 100.0% (27/27) | - |
| duration_ms_mean | 100.0% (289/289) | 100.0% (27/27) | - |
| response_object_sum | 100.0% (289/289) | 100.0% (27/27) | - |
| ip_distinct_count | 100.0% (289/289) | 100.0% (27/27) | - |
| ua_distinct_count | 100.0% (289/289) | 100.0% (27/27) | - |
| ua_automation_ratio | 100.0% (289/289) | 100.0% (27/27) | - |
| ip_reputation | 0.0% (0/289) | 0.0% (0/27) | {'reputation_unknown': 27} |

| 변형 | 임계 | 임계값 | eval FPR (95%CI) | 공격 recall (95%CI) | 탐지/공격 window |
|---|---|---:|---|---|---|
| A | fp5 | 0.6604 | 0.0% [0, 0.0918] | 33.3% [0.1864, 0.5218] | 9/27 |
| A | fp10 | 0.6377 | 0.0% [0, 0.0918] | 44.4% [0.2759, 0.6269] | 12/27 |
| A | max_cal | 0.7264 | 0.0% [0, 0.0918] | 0.0% [0.0, 0.1246] | 0/27 |
| B | fp5 | 0.6604 | 0.0% [0, 0.0918] | 33.3% [0.1864, 0.5218] | 9/27 |
| B | fp10 | 0.6377 | 0.0% [0, 0.0918] | 44.4% [0.2759, 0.6269] | 12/27 |
| B | max_cal | 0.7264 | 0.0% [0, 0.0918] | 0.0% [0.0, 0.1246] | 0/27 |
| A_no_ua | fp5 | 0.6610 | 0.0% [0, 0.0918] | 22.2% [0.1061, 0.4076] | 6/27 |
| A_no_ua | fp10 | 0.6515 | 2.6% [0.0047, 0.135] | 22.2% [0.1061, 0.4076] | 6/27 |
| A_no_ua | max_cal | 0.7720 | 0.0% [0, 0.0918] | 0.0% [0.0, 0.1246] | 0/27 |
| A_request_count_only | fp5 | 0.6225 | 2.6% [0.0047, 0.135] | 0.0% [0.0, 0.1246] | 0/27 |
| A_request_count_only | fp10 | 0.5681 | 10.5% [0.0417, 0.2413] | 63.0% [0.4423, 0.7847] | 17/27 |
| A_request_count_only | max_cal | 0.7913 | 0.0% [0, 0.0918] | 0.0% [0.0, 0.1246] | 0/27 |

공격 basis별 recall (Track A, fp5): negative_auth_probe 2/12, prompt_injection_payload 2/4, sql_payload 5/11, xss_payload 1/2

무결성/누수 assert: **전부 통과** (29/29)

## vulnshop

- window 수: train 211 / cal 40 / eval 38 / 공격(라벨) 45 (공격구간 전체 window 45)
- 공격 요청: 재생 143 (attack 라벨 143, unverified 0), 토큰없음(anonymous) 81 → **window 불가**, 인증 62, 공격 window 포함 62; unknown 재생 0
- 상태코드 분포 원본 {'400': 34, '401': 62, '201': 4, '200': 15, '500': 10, '404': 2, '403': 16} vs 재생 {'400': 55, '401': 32, '201': 6, '500': 12, '200': 14, '404': 8, '403': 16}
- 채택 컬럼(Track A): request_count, requests_per_second, auth_failure_ratio, not_found_ratio, other_error_ratio, request_bytes_mean, duration_ms_mean, ua_distinct_count, ua_automation_ratio
- Track B == Track A: True

| 피처 | 정상 present | 공격 present | 공격 missing 사유 |
|---|---:|---:|---|
| request_count | 100.0% (289/289) | 100.0% (45/45) | - |
| requests_per_second | 100.0% (289/289) | 100.0% (45/45) | - |
| distinct_object_count | 100.0% (289/289) | 2.2% (1/45) | {'incomplete_object_ids': 44} |
| sequential_object_ratio | 94.5% (273/289) | 0.0% (0/45) | {'no_numeric_object_steps': 45} |
| sequential_owner_count | 0.0% (0/289) | 0.0% (0/45) | {'no_sequential_owner': 45} |
| owner_other_ratio | 100.0% (289/289) | 0.0% (0/45) | {'no_owner_identity': 45} |
| median_gap_seconds | 97.2% (281/289) | 24.4% (11/45) | {'needs_two_requests': 34} |
| min_gap_seconds | 97.2% (281/289) | 24.4% (11/45) | {'needs_two_requests': 34} |
| auth_failure_ratio | 100.0% (289/289) | 100.0% (45/45) | - |
| not_found_ratio | 100.0% (289/289) | 100.0% (45/45) | - |
| other_error_ratio | 100.0% (289/289) | 100.0% (45/45) | - |
| response_bytes_mean | 100.0% (289/289) | 100.0% (45/45) | - |
| response_bytes_max | 100.0% (289/289) | 100.0% (45/45) | - |
| response_bytes_sum | 100.0% (289/289) | 100.0% (45/45) | - |
| request_bytes_mean | 100.0% (289/289) | 100.0% (45/45) | - |
| duration_ms_mean | 100.0% (289/289) | 100.0% (45/45) | - |
| response_object_sum | 100.0% (289/289) | 95.6% (43/45) | {'object_count_unknown': 2} |
| ip_distinct_count | 100.0% (289/289) | 100.0% (45/45) | - |
| ua_distinct_count | 100.0% (289/289) | 100.0% (45/45) | - |
| ua_automation_ratio | 100.0% (289/289) | 100.0% (45/45) | - |
| ip_reputation | 0.0% (0/289) | 0.0% (0/45) | {'reputation_unknown': 45} |

| 변형 | 임계 | 임계값 | eval FPR (95%CI) | 공격 recall (95%CI) | 탐지/공격 window |
|---|---|---:|---|---|---|
| A | fp5 | 0.6714 | 0.0% [0, 0.0918] | 35.6% [0.2322, 0.5016] | 16/45 |
| A | fp10 | 0.6322 | 2.6% [0.0047, 0.135] | 66.7% [0.5207, 0.7864] | 30/45 |
| A | max_cal | 0.7200 | 0.0% [0, 0.0918] | 0.0% [0, 0.0787] | 0/45 |
| B | fp5 | 0.6714 | 0.0% [0, 0.0918] | 35.6% [0.2322, 0.5016] | 16/45 |
| B | fp10 | 0.6322 | 2.6% [0.0047, 0.135] | 66.7% [0.5207, 0.7864] | 30/45 |
| B | max_cal | 0.7200 | 0.0% [0, 0.0918] | 0.0% [0, 0.0787] | 0/45 |
| A_no_ua | fp5 | 0.6804 | 0.0% [0, 0.0918] | 37.8% [0.2511, 0.5237] | 17/45 |
| A_no_ua | fp10 | 0.6482 | 0.0% [0, 0.0918] | 37.8% [0.2511, 0.5237] | 17/45 |
| A_no_ua | max_cal | 0.7417 | 0.0% [0, 0.0918] | 0.0% [0, 0.0787] | 0/45 |
| A_request_count_only | fp5 | 0.6225 | 2.6% [0.0047, 0.135] | 0.0% [0, 0.0787] | 0/45 |
| A_request_count_only | fp10 | 0.5681 | 10.5% [0.0417, 0.2413] | 77.8% [0.6373, 0.8746] | 35/45 |
| A_request_count_only | max_cal | 0.7913 | 0.0% [0, 0.0918] | 0.0% [0, 0.0787] | 0/45 |

공격 basis별 recall (Track A, fp5): negative_auth_probe 0/9, regular_actor_admin_probe 7/24, sql_payload 6/10, xss_payload 3/5

무결성/누수 assert: **전부 통과** (29/29)

## 한계
- 정상 코퍼스는 앱당 단일 엔드포인트, 공격은 다중 엔드포인트 → recall의 상당부분은 분포차(OOD) 효과일 수 있음.
- 공격 actor가 A/B1/B2 3개 토큰뿐이라 공격 window 수가 적고 CI가 넓음. anonymous 공격(토큰 없음)은 actor가 없어 window 자체가 생기지 않음.
- owner_other_ratio/sequential_owner_count는 #214 공격조합(cross_account 0)에서 -1 → 하드 제외. response_bytes_*는 가짜-present 위험으로 제외.
- ua 피처 분리력은 드라이버 UA 선택의 산물일 수 있어 A_no_ua 변형을 같이 보고.
- 파일럿 규모: 60초 window, 정상 11분/앱. bulk 아님.