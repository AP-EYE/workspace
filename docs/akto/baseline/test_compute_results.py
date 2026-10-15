#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""compute_results.py 판정 규칙 테스트. 실행: python3 -m unittest test_compute_results"""
import contextlib
import csv
import io
import os
import tempfile
import unittest

from compute_results import classify, evaluate, main, normalize_akto, write_csv_atomic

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

    def test_pending_row_clears_stale_result(self):
        stale = row(3, 'BOLA', 'TBD')
        stale[RS] = '맞힘'  # Akto판정을 지웠는데 예전 결과가 남은 경우
        evaluate([stale])
        self.assertEqual(stale[RS], '')


class MainFileTest(unittest.TestCase):
    """기본은 입력 파일에 덮어쓰기, --check는 파일을 건드리지 않고 최신 여부만 확인."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, 'key.csv')
        self.fields = ['번호', GT, AK, RS, '판정 이유']
        self.write([row(1, 'BOLA', 'BOLA'), row(2, '정상', 'BOLA')])

    def tearDown(self):
        self.dir.cleanup()

    def write(self, rows):
        with open(self.path, 'w', newline='', encoding='utf-8-sig') as f:
            w = csv.DictWriter(f, fieldnames=self.fields)
            w.writeheader()
            for r in rows:
                w.writerow({k: r.get(k, '') for k in self.fields})

    def read(self):
        with open(self.path, encoding='utf-8-sig') as f:
            return list(csv.DictReader(f))

    def run_main(self, *args):
        out = io.StringIO()
        code = 0
        with contextlib.redirect_stdout(out):
            try:
                main([self.path, *args])
            except SystemExit as e:
                code = e.code
        return code, out.getvalue()

    def test_default_overwrites_in_place_and_keeps_columns(self):
        code, _ = self.run_main()
        self.assertEqual(code, 0)
        rows = self.read()
        self.assertEqual([r[RS] for r in rows], ['맞힘', '오탐'])
        self.assertEqual(list(rows[0].keys()), self.fields)
        self.assertFalse(os.path.exists(self.path.replace('.csv', '.filled.csv')))

    def test_check_reports_stale_without_writing(self):
        def raw():
            with open(self.path, 'rb') as f:
                return f.read()
        before = raw()
        code, out = self.run_main('--check')
        self.assertEqual(code, 1)
        self.assertIn('최신이 아님', out)
        self.assertEqual(raw(), before)
        self.run_main()
        code, out = self.run_main('--check')
        self.assertEqual(code, 0)
        self.assertIn('최신 상태', out)

    def test_output_option_leaves_input_untouched(self):
        with open(self.path, 'rb') as f:
            before = f.read()
        out_path = os.path.join(self.dir.name, 'out.csv')
        code, _ = self.run_main('-o', out_path)
        self.assertEqual(code, 0)
        with open(self.path, 'rb') as f:
            self.assertEqual(f.read(), before)
        with open(out_path, 'rb') as f:
            data = f.read()
        self.assertTrue(data.startswith(b'\xef\xbb\xbf'), 'BOM 유지')
        with open(out_path, encoding='utf-8-sig') as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(list(rows[0].keys()), self.fields)
        self.assertEqual([r[RS] for r in rows], ['맞힘', '오탐'])

    def test_missing_required_column_exits_cleanly(self):
        self.fields = ['번호', GT, AK]  # 결과 열 없음
        self.write([row(1, 'BOLA', 'BOLA')])
        with open(self.path, 'rb') as f:
            before = f.read()
        code, out = self.run_main()
        self.assertEqual(code, 2)
        self.assertIn('필수 열이 없다', out)
        self.assertIn(RS, out)
        with open(self.path, 'rb') as f:
            self.assertEqual(f.read(), before)

    def test_failed_write_keeps_original_and_no_temp_file(self):
        with open(self.path, 'rb') as f:
            before = f.read()
        bad = [{'번호': '1', '없는열': 'x'}]  # DictWriter가 쓰는 도중 ValueError를 낸다
        with self.assertRaises(ValueError):
            write_csv_atomic(self.path, self.fields, bad)
        with open(self.path, 'rb') as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(os.listdir(self.dir.name), ['key.csv'])


if __name__ == '__main__':
    unittest.main()
