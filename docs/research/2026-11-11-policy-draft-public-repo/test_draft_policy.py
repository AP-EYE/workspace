"""draft_policy 인용 검증 회귀 시험. 모델을 부르지 않는다.

    python test_draft_policy.py   (pytest가 있으면 python -m pytest test_draft_policy.py)
"""

import draft_policy as d


def test_same_line_number_in_two_files_keeps_both_quotes():
    # 두 파일의 10번 줄이 서로 덮어쓰면 앞 파일의 사용자 필터 인용이 검증에서 빠진다(#151 리뷰)
    sent = {"a.py": {10: "        return Plan.objects.filter(user=self.request.user)"},
            "b.py": {10: "        serializer_class = PlanSerializer"}}
    quotes = ["Plan.objects.filter(user=self.request.user)", "serializer_class = PlanSerializer"]
    assert d.verified(quotes, sent) == quotes


def test_quote_not_in_sent_code_is_dropped():
    sent = {"a.py": {10: "        return Plan.objects.all()"}}
    assert d.verified(["Plan.objects.filter(user=self.request.user)"], sent) == []


def test_only_target_lines_are_used_when_given():
    sent = {"a.py": {10: "    return Plan.objects.all()"}, "b.py": {20: "    return Plan.objects.filter(user=u)"}}
    assert d.verified(["Plan.objects.filter(user=u)"], sent, only=sent["a.py"]) == []


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print("통과:", name)
