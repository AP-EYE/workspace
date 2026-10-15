#!/usr/bin/env python3
"""build_answer_key.py 테스트. 실행: python3 -m unittest test_build_answer_key

핵심: 다시 돌려도 채워 둔 Akto판정·결과·판정 이유·근거·비고가 사라지면 안 된다.
"""
import contextlib
import csv
import io
import json
import os
import tempfile
import unittest

import build_answer_key as bak

GT, AK, RS, REASON, EV, NOTE = bak.GT, bak.AK, bak.RS, bak.REASON, bak.EV, bak.NOTE


def make_cases():
    cases = []
    for i in range(1, 61):
        owner = None if i % 10 == 0 else ('alice' if i % 2 else 'bob')
        cases.append({'case_id': f'wger-{i:03d}', 'app': 'wger', 'version': '2.4', 'requester': 'alice',
                      'owner': owner, 'path': f'/api/v2/x/{i}/' if owner else '/api/v2/repetitions-config/',
                      'gold_label': 'BOLA' if owner == 'bob' else 'NORMAL', 'status': 200,
                      'family': 'F', 'policy': 'P'})
    for i in range(1, 37):
        cases.append({'case_id': f'Memos-{i:03d}', 'app': 'Memos', 'requester': 'bob', 'owner': 'alice',
                      'visibility': 'PRIVATE', 'kind': 'detail control', 'path': f'/api/memo/{i}',
                      'gold_label': 'NORMAL', 'status': 403})
    return cases


class BuildAnswerKeyTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.src = os.path.join(self.dir.name, 'cases.jsonl')
        self.out = os.path.join(self.dir.name, 'answer-key.csv')
        self.cases = make_cases()
        self.write_cases()

    def tearDown(self):
        self.dir.cleanup()

    def write_cases(self):
        with open(self.src, 'w', encoding='utf-8') as f:
            for c in self.cases:
                f.write(json.dumps(c) + '\n')

    def build(self, *flags):
        with contextlib.redirect_stdout(io.StringIO()):
            bak.main(['--src', self.src, '--out', self.out, *flags])

    def read(self):
        with open(self.out, encoding='utf-8-sig') as f:
            r = csv.DictReader(f)
            return r.fieldnames, list(r)

    def fill(self, mutate):
        fields, rows = self.read()
        for r in rows:
            mutate(r)
        with open(self.out, 'w', newline='', encoding='utf-8-sig') as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(rows)

    def test_fresh_build_has_all_columns_and_list_actor(self):
        self.build()
        fields, rows = self.read()
        self.assertEqual(fields, bak.HEADER)
        self.assertEqual(len(rows), 96)
        self.assertEqual(rows[9]['행위자'], '목록(alice)')  # wger-010: 소유자 없는 목록
        self.assertEqual(rows[0]['행위자'], '자기')
        self.assertEqual(rows[1]['행위자'], '타인')

    def test_rerun_merges_and_keeps_filled_columns(self):
        self.build()

        def mutate(r):
            r[AK] = 'BOLA'
            r[REASON] = '이유-' + r['번호']
            r[EV] += ' ; evidence/x.json'
            r[NOTE] += '; run_id=abc'
        self.fill(mutate)
        # 원본 정답 하나가 바뀐 상황: 결과는 다시 계산돼야 한다.
        self.cases[1]['gold_label'] = 'NORMAL'
        self.write_cases()
        self.build()
        _, rows = self.read()
        self.assertTrue(all(r[AK] == 'BOLA' for r in rows))
        self.assertEqual(rows[5][REASON], '이유-6')
        self.assertTrue(rows[5][EV].endswith('evidence/x.json'))
        self.assertTrue(rows[5][NOTE].endswith('run_id=abc'))
        self.assertEqual(rows[1][GT], '정상')
        self.assertEqual(rows[1][RS], '오탐')
        self.assertEqual(rows[3][RS], '맞힘')

    def test_reset_refuses_without_force_when_filled(self):
        self.build()
        self.fill(lambda r: r.__setitem__(AK, 'BOLA'))
        with open(self.out, 'rb') as f:
            before = f.read()
        with self.assertRaises(SystemExit):
            self.build('--reset')
        with open(self.out, 'rb') as f:
            self.assertEqual(f.read(), before)
        self.build('--reset', '--force')
        _, rows = self.read()
        self.assertTrue(all(r[AK].startswith('TBD') for r in rows))


if __name__ == '__main__':
    unittest.main()
