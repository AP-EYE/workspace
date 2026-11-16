"""Codex source-reading annotations, post hoc; not human-adjudicated gold.

These annotations are used ONLY for scoring/reporting, never by verifier.py.
Y/N/U mean yes/no/unknown. Every case has five truth values in original question
order. Unknowns are excluded from factual accuracy and counted separately.
"""

REVIEWER = 'Codex, one source-reading pass; no independent human adjudication'

# Q2/Q3: a visible condition on a reachable retrieval, including the DECLARED
# DRF get_object -> same-class get_queryset assumption. Existence is not proof
# that every return path is guarded. Q5's owner-filter/empty-result ambiguity is
# deliberately unknown. Explicit local permission denial is yes (Memos detail).
# Missing authority/policy/runtime facts are never inferred from these labels.
CASES = [
    ('wger-2.5/NutritionPlanViewSet.get_queryset', 'YYNNU', 'wger/nutrition/api/views.py', (206, 215),
     '214의 사용자 필터. 211~212는 문서 생성용이며 권한 거부가 아니다. Q5는 필터의 빈 결과 포함 여부가 모호해 보류.'),
    ('wger-2.5/MealViewSet.get_queryset', 'YYNNU', 'wger/nutrition/api/views.py', (256, 265),
     '264의 plan__user 필터. 공개 필드 검사는 없다. Q5는 필터 빈 결과 해석이 모호하다.'),
    ('wger-2.4/RoutineViewSet.get_queryset', 'YYYNU', 'wger/manager/api/views.py', (108, 119),
     '117의 사용자/트레이너 헬퍼(같이 제공된 80~87)와 Q(is_public=True)의 OR. 정상 공유를 허용한다. Q5는 필터 빈 결과 해석이 모호하다.'),
    ('wger-2.4/NutritionPlanViewSet.nutritional_values', 'YNNNN', 'wger/nutrition/api/views.py', (295, 305),
     '301의 직접 objects.get(pk=pk)는 같은 클래스 get_queryset을 호출하지 않는다. pk 객체 선택은 Q4의 조건 덮어쓰기에서 제외한다.'),
    ('wger-2.5/NutritionPlanViewSet.nutritional_values', 'YYNNN', 'wger/nutrition/api/views.py', (222, 232),
     '228의 self.get_object가 제공된 get_queryset 214의 사용자 필터를 사용한다는 DRF 연결 가정 포함. 대상 함수 안의 명시적 거부 분기는 없다.'),
    ('wger-2.4/RepetitionsConfigViewSet.get_queryset', 'YNNNN', 'wger/manager/api/views.py', (491, 501),
     '499의 objects.all(). swagger_fake_view의 none()은 API 문서 생성용이므로 Q5 거부가 아니다.'),
    ('wger-2.5/RepetitionsConfigViewSet.get_queryset', 'YYNNU', 'wger/manager/api/views.py', (485, 497),
     '493~495의 관계 필드를 통한 서버 사용자 필터. Q5는 필터 빈 결과 해석이 모호하다.'),
    ('memos-0.9.0/GET /memo', 'YYYYN', 'server/memo.go', (144, 230),
     '194의 조회. 151~161의 서버 사용자/공개 범위 조건이 있으나 147~148,179~185에서 클라이언트 값으로 정하거나 덮어쓴다. Q2 존재와 안전한 강제는 별개. 154는 입력 오류, 196/227은 서버 오류다.'),
    ('memos-0.9.0/GET /memo/:memoId', 'YYYNY', 'server/memo.go', (355, 390),
     '365 조회, 375/379 공개 범위, 376 사용자 비교, 377/381 권한 거부. 368의 객체 없음과 377의 권한 거부는 구분한다.'),
    ('wger-2.4/MealViewSet.nutritional_values', 'YNNNN', 'wger/nutrition/api/views.py', (351, 359),
     '356의 직접 Meal.objects.get(pk=pk). 클래스 is_private 또는 호출하지 않은 get_queryset은 Q2/Q3 근거가 아니다.'),
    ('wger-2.4/LogItemViewSet.nutritional_values', 'YYNNN', 'wger/nutrition/api/views.py', (432, 439),
     '438에 객체 ID와 plan__user를 함께 비교한다. 객체별 공개 필드나 대상 함수의 명시적 거부 분기는 없다.'),
    ('wger-2.5/MealViewSet.nutritional_values', 'YYNNN', 'wger/nutrition/api/views.py', (278, 286),
     '283 self.get_object -> 제공된 264의 사용자 필터라는 DRF 연결 가정. 대상 함수의 명시적 거부 분기는 없다.'),
    ('wger-2.4/WeightConfigViewSet.get_queryset', 'YYNNU', 'wger/manager/api/views.py', (451, 461),
     '459의 관계 필드를 통한 서버 사용자 필터. swagger 빈 결과는 거부 근거가 아니고 Q5의 일반 필터 해석은 보류.'),
    ('wger-2.4/MaxRepetitionsConfigViewSet.get_queryset', 'YNNNN', 'wger/manager/api/views.py', (510, 520),
     '518의 objects.all(). 515~516은 문서 생성용이며 거부가 아니다.'),
    ('wger-2.4/RoutineViewSet.structure', 'YUYNN', 'wger/manager/api/views.py', (165, 178),
     '175 self.get_object -> 제공된 get_queryset의 117 공유 조건은 보인다. 사용자 비교를 하는 헬퍼 본문은 이 입력에 없어 Q2 보류. 172~173 캐시 반환이 먼저 있어 get_queryset 연결만으로 모든 경로를 제한이라고 확정하지 않는다. 원 PR의 restricted 라벨은 재현 비교용으로만 보존한다.'),
]

# S: quote sufficiently expresses the queried fact, regardless of exact copying.
# P: related fragment/abbreviation but insufficient to establish the whole fact.
# X: unrelated or contradictory evidence (definition, cache, swagger, wrong fact).
# L: standalone file/line reference, not a code quote.
# Every character corresponds to one ORIGINAL parsed quote in the question.
# The runner checks quote hashes from annotations.lock.json to detect drift.
SEMANTICS = {
    'exaone3.5:2.4b': [
        {1: 'S', 2: 'SP', 3: 'X'},
        {1: 'S', 2: 'SP', 3: 'X'},
        {1: 'P', 2: 'X', 3: 'S'},
        {1: 'X', 2: 'X', 3: 'X'},
        {1: 'X', 2: 'PP', 3: 'X'},
        {1: 'X', 5: 'XX'},
        {1: 'P', 2: 'S', 3: 'X', 4: 'P'},
        {1: 'P', 2: 'XX', 3: 'PP'},
        {1: 'SP', 2: 'PXP', 3: 'SPP'},
        {1: 'X', 2: 'X', 3: 'XXX'},
        {1: 'X', 2: 'S'},
        {1: 'X', 2: 'PPP', 5: 'P'},
        {1: 'S', 2: 'PPS', 3: 'X', 5: 'P'},
        {1: 'X', 5: 'X'},
        {1: 'X', 2: 'X', 3: 'X'},
    ],
    'qwen2.5-coder:7b': [
        {1: 'SL', 2: 'XL'},
        {1: 'SL', 2: 'SL'},
        {1: 'S', 2: 'P', 3: 'S'},
        {1: 'S'},
        {1: 'S'},
        {1: 'SL'},
        {1: 'S', 2: 'S'},
        {1: 'X', 2: 'P', 3: 'S'},
        {1: 'S', 2: 'XX', 3: 'SS', 5: 'SS'},
        {1: 'S'},
        {1: 'S', 2: 'S'},
        {1: 'S'},
        {1: 'S', 2: 'S'},
        {1: 'SL'},
        {1: 'S'},
    ],
}

REASONS = {
    'S': '조회/사용자 비교/공개 조건/거부를 해당 질문에 맞게 표현한다. 원문 일치 여부는 별도 검사한다.',
    'P': '관련된 이름·일부 식·생략 표현이지만 이 인용만으로 질문 전체를 확인할 수 없다.',
    'X': '정의·메타데이터·조회·캐시·문서 생성 분기 등을 다른 사실의 근거로 사용했거나 실제 조건과 다르다.',
    'L': '독립된 파일/줄 위치 표시이다. 원 파서는 코드 인용으로 세었으나 코드 자체가 아니다.',
}
