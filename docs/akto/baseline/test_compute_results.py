#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""compute_results.py 판정 규칙 테스트. 실행: python3 -m unittest test_compute_results"""
import unittest

from compute_results import classify, evaluate, normalize_akto

GT = '정답(정상/보류/BOLA)'
AK = 'Akto판정'
RS = '결과(맞힘/오탐/놓침/해당없음)'


def row(num, gt, akto):
    return {'번호': str(num), GT: gt, AK: akto, RS: ''}


class NormalizeTest(unittest.TestCase):
    def test_aliases(self):
        cases = {
            'BOLA': 'BOLA', 'bola': 'BOLA', ' Vulnerable ': 'BOLA', '취약': 'BOLA',
            '정상': '정상', 'NORMAL': '정상', 'Not vulnerable': '정상', '미탐지': '정상',
            '보류': '보류', 'hold': '보류',
            '미검사': '미검사', '미검사(Memos 룰 없음)': '미검사', 'NOT_RUN': '미검사',
            '': None, 'TBD(10/13 Akto 실행 필요)': None,
        }
        for raw, want in cases.items():
            self.assertEqual(normalize_akto(raw), want, raw)

    def test_unknown_raises(self):
        for raw in ('BOL A', '취약함?', 'O', 'yes'):
            with self.assertRaises(ValueError, msg=raw):
                normalize_akto(raw)


class ClassifyTest(unittest.TestCase):
    def test_bola_gold(self):
        self.assertEqual(classify('BOLA', 'BOLA'), '맞힘')
        for akto in ('정상', '보류', '미검사'):
            self.assertEqual(classify('BOLA', akto), '놓침', akto)

    def test_normal_gold(self):
        self.assertEqual(classify('정상', '정상'), '맞힘')
        self.assertEqual(classify('정상', 'BOLA'), '오탐')
        self.assertEqual(classify('정상', '보류'), '해당없음')
        self.assertEqual(classify('정상', '미검사'), '해당없음')

    def test_pending(self):
        self.assertIsNone(classify('BOLA', None))
        self.assertIsNone(classify(None, 'BOLA'))


class EvaluateTest(unittest.TestCase):
    def test_counts_and_metrics(self):
        rows = [
            row(1, 'BOLA', 'Vulnerable'),      # TP
            row(2, 'BOLA', '미검사(룰 없음)'),  # FN (미검사)
            row(3, 'BOLA', '보류'),             # FN
            row(4, '정상', '미탐지'),           # TN
            row(5, '정상', 'BOLA'),             # FP
            row(6, '정상', '미검사'),           # 해당없음 (미검사)
            row(7, 'BOLA', 'TBD(10/13 Akto 실행 필요)'),  # 미입력
        ]
        s = evaluate(rows)
        self.assertEqual((s['TP'], s['TN'], s['오탐'], s['놓침'], s['해당없음']), (1, 1, 1, 2, 1))
        self.assertEqual((s['미입력'], s['미검사'], s['검사함']), (1, 2, 4))
        self.assertAlmostEqual(s['precision'], 1 / 2)
        self.assertAlmostEqual(s['recall'], 1 / 3)
        self.assertEqual([r[RS] for r in rows],
                         ['맞힘', '놓침', '놓침', '맞힘', '오탐', '해당없음', ''])

    def test_unknown_value_stops_with_row_number(self):
        rows = [row(1, 'BOLA', 'BOLA'), row(9, 'BOLA', '잡음?')]
        with self.assertRaises(ValueError) as ctx:
            evaluate(rows)
        self.assertIn('9번 행', str(ctx.exception))


if __name__ == '__main__':
    unittest.main()
