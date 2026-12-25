import csv
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import reconcile as r

ROOT = Path(__file__).resolve().parents[1]


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.orders = Path(self.tmp.name) / 'orders.csv'
        self.payments = Path(self.tmp.name) / 'payments.csv'
        self.output = Path(self.tmp.name) / 'report.csv'
        self.seed('O1,10.00\n', '')

    def seed(self, orders, payments):
        self.orders.write_text('order_id,expected_gbp\n' + orders, encoding='utf-8')
        self.payments.write_text('payment_id,order_id,kind,amount_gbp\n' + payments, encoding='utf-8')

    def rows(self):
        return r.reconcile(self.orders, self.payments)

    def cli(self, *extra):
        return subprocess.run([sys.executable, str(ROOT / 'reconcile.py'),
                               str(self.orders), str(self.payments), *map(str, extra)],
                              text=True, capture_output=True, check=False)

    def test_split_capture_and_refund_net_to_exact_pence(self):
        self.seed('O1,0.30\n', 'P1,O1,capture,0.10\nP2,O1,capture,0.25\nP3,O1,refund,0.05\n')
        self.assertEqual(self.rows(), [('O1', 'matched', 30, 30, 0, 3)])

    def test_missing_vs_zero_net_payment(self):
        self.seed('O1,10\nO2,10\nO3,0\n', 'P1,O2,capture,5\nP2,O2,refund,5\n')
        self.assertEqual([row[1] for row in self.rows()], ['missing_payment', 'underpaid', 'matched'])

    def test_orphan_payment_survives_even_when_net_zero(self):
        self.seed('', 'P1,O1,capture,5\nP2,O1,refund,5\n')
        self.assertEqual(self.rows(), [('O1', 'unknown_order', 0, 0, 0, 2)])

    def test_refund_only_is_a_negative_balance(self):
        self.seed('O1,0\n', 'P1,O1,refund,0.25\n')
        self.assertEqual(self.rows(), [('O1', 'underpaid', 0, -25, -25, 1)])

    def test_sample_summary_shows_offsetting_differences(self):
        rows = r.reconcile(ROOT / 'sample/orders.csv', ROOT / 'sample/payments.csv')
        self.assertEqual(r.summary(rows), {
            'order_keys': 7, 'exceptions': 4, 'status_counts': {
                'matched': 3, 'missing_payment': 1, 'overpaid': 1,
                'underpaid': 1, 'unknown_order': 1,
            }, 'expected_gbp': '126.50', 'net_paid_gbp': '115.50',
            'net_difference_gbp': '-11.00', 'shortfall_gbp': '20.00', 'excess_gbp': '9.00',
        })

    def test_report_order_headers_and_sign(self):
        self.seed('O2,10\nO1,0\n', 'P1,O2,capture,9.01\n')
        out = io.StringIO()
        r.write_report(self.rows(), out)
        rows = list(csv.DictReader(io.StringIO(out.getvalue())))
        self.assertEqual([row['order_id'] for row in rows], ['O1', 'O2'])
        self.assertEqual(rows[1]['difference_gbp'], '-0.99')
        self.assertEqual(rows[0]['difference_gbp'], '0.00')

    def test_duplicate_order_fails_with_line(self):
        self.seed('O1,10\nO1,11\n', '')
        with self.assertRaisesRegex(ValueError, 'line 3: duplicate order_id'):
            self.rows()

    def test_duplicate_payment_across_orders_fails(self):
        self.seed('O1,10\n', 'P1,O1,capture,5\nP1,O2,capture,5\n')
        with self.assertRaisesRegex(ValueError, 'line 3: duplicate payment_id'):
            self.rows()

    def test_rejects_bad_amounts(self):
        for value in ('1.001', '-1', 'NaN', '1e4', '10000000', '£1.00', ''):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'non-negative GBP'):
                r.pence(value, 'sample')

    def test_bad_kind_is_not_treated_as_capture(self):
        self.seed('O1,10\n', 'P1,O1,chargeback,1\n')
        with self.assertRaisesRegex(ValueError, 'kind must be capture or refund'):
            self.rows()

    def test_rejects_invalid_id(self):
        self.seed('=A1,10\n', '')
        with self.assertRaisesRegex(ValueError, 'invalid order_id'):
            self.rows()

    def test_header_and_extra_columns(self):
        self.orders.write_text('expected_gbp,order_id\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'expected header'):
            self.rows()
        self.seed('O1,10,GBP\n', '')
        with self.assertRaisesRegex(ValueError, 'line 2: expected 2 columns'):
            self.rows()

    def test_quoted_csv_and_utf8_bom(self):
        self.orders.write_text('order_id,expected_gbp\r\n"O1","1.20"\r\n', encoding='utf-8-sig')
        self.assertEqual(self.rows(), [('O1', 'missing_payment', 120, 0, -120, 0)])
        self.orders.write_text('order_id,expected_gbp\n"O1,1.20\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'line 2:'):
            self.rows()

    def test_empty_inputs_produce_header_and_zero_totals(self):
        self.seed('', '')
        run = self.cli()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stdout.splitlines(), [','.join(r.REPORT_FIELDS)])
        self.assertEqual(json.loads(run.stderr)['net_difference_gbp'], '0.00')

    def test_cli_exceptions_filter_preserves_full_summary(self):
        self.seed('O1,0\nO2,10\n', '')
        run = self.cli('--exceptions-only', '--output', self.output)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stdout, '')
        self.assertEqual(json.loads(run.stderr)['order_keys'], 2)
        self.assertEqual(self.output.read_text().splitlines()[1:], ['O2,missing_payment,10.00,0.00,-10.00,0'])

    def test_cli_will_not_overwrite_existing_file(self):
        self.output.write_text('keep')
        run = self.cli('--output', self.output)
        self.assertEqual(run.returncode, 2)
        self.assertEqual(self.output.read_text(), 'keep')

    def test_cli_invalid_input_does_not_create_report(self):
        self.seed('O1,bad\n', '')
        run = self.cli('--output', self.output)
        self.assertEqual(run.returncode, 2)
        self.assertIn('orders.csv: line 2', run.stderr)
        self.assertFalse(self.output.exists())


if __name__ == '__main__':
    unittest.main()
