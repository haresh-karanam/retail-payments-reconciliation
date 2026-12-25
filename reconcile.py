"""Reconcile GBP order balances against captured payments and refunds."""
import argparse
import csv
import json
import re
import sqlite3
import sys
from collections import Counter
from pathlib import Path

ORDER_FIELDS = ('order_id', 'expected_gbp')
PAYMENT_FIELDS = ('payment_id', 'order_id', 'kind', 'amount_gbp')
REPORT_FIELDS = ('order_id', 'status', 'expected_gbp', 'net_paid_gbp',
                 'difference_gbp', 'payment_rows')
ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}')
AMOUNT = re.compile(r'([0-9]{1,7})(?:\.([0-9]{1,2}))?')

RECONCILE = '''
WITH payment_totals AS (
    SELECT order_id, SUM(signed_pence) AS paid, COUNT(*) AS payment_rows
    FROM payments GROUP BY order_id
), keys AS (
    SELECT order_id FROM orders
    UNION
    SELECT order_id FROM payment_totals
), balances AS (
    SELECT k.order_id, o.order_id IS NOT NULL AS has_order,
           COALESCE(o.expected_pence, 0) AS expected,
           COALESCE(p.paid, 0) AS paid,
           COALESCE(p.payment_rows, 0) AS payment_rows
    FROM keys k
    LEFT JOIN orders o ON k.order_id = o.order_id
    LEFT JOIN payment_totals p ON k.order_id = p.order_id
)
SELECT order_id,
       CASE WHEN NOT has_order THEN 'unknown_order'
            WHEN paid = expected THEN 'matched'
            WHEN payment_rows = 0 THEN 'missing_payment'
            WHEN paid < expected THEN 'underpaid'
            ELSE 'overpaid' END AS status,
       expected, paid, paid - expected AS difference, payment_rows
FROM balances ORDER BY order_id
'''


def read_rows(path, fields):
    with path.open(encoding='utf-8-sig', newline='') as file:
        reader = csv.reader(file, strict=True)
        try:
            if tuple(next(reader, [])) != fields:
                raise ValueError(f'{path}: expected header {",".join(fields)}')
            for row in reader:
                where = f'{path}: line {reader.line_num}'
                if len(row) != len(fields):
                    raise ValueError(f'{where}: expected {len(fields)} columns')
                yield where, tuple(value.strip() for value in row)
        except csv.Error as exc:
            raise ValueError(f'{path}: line {reader.line_num}: {exc}') from exc


def identifier(value, field, where):
    if not ID.fullmatch(value):
        raise ValueError(f'{where}: invalid {field}')
    return value


def pence(value, where):
    match = AMOUNT.fullmatch(value)
    if not match:
        raise ValueError(f'{where}: expected non-negative GBP with up to two decimals')
    pounds, fraction = match.groups()
    return 100 * int(pounds) + int((fraction or '').ljust(2, '0'))


def gbp(value):
    pounds, pennies = divmod(abs(value), 100)
    return f'{"-" if value < 0 else ""}{pounds}.{pennies:02d}'


def load_orders(db, path):
    for where, (order, amount) in read_rows(path, ORDER_FIELDS):
        try:
            db.execute('INSERT INTO orders VALUES (?, ?)',
                       (identifier(order, 'order_id', where), pence(amount, where)))
        except sqlite3.IntegrityError as exc:
            raise ValueError(f'{where}: duplicate order_id {order}') from exc


def load_payments(db, path):
    for where, (payment, order, kind, amount) in read_rows(path, PAYMENT_FIELDS):
        if kind not in ('capture', 'refund'):
            raise ValueError(f'{where}: kind must be capture or refund')
        amount_pence = pence(amount, where)
        try:
            db.execute('INSERT INTO payments VALUES (?, ?, ?)',
                       (identifier(payment, 'payment_id', where),
                        identifier(order, 'order_id', where),
                        -amount_pence if kind == 'refund' else amount_pence))
        except sqlite3.IntegrityError as exc:
            raise ValueError(f'{where}: duplicate payment_id {payment}') from exc


def reconcile(orders, payments):
    db = sqlite3.connect(':memory:')
    try:
        db.executescript('''
            CREATE TABLE orders (order_id TEXT PRIMARY KEY, expected_pence INTEGER NOT NULL);
            CREATE TABLE payments (payment_id TEXT PRIMARY KEY, order_id TEXT NOT NULL,
                                   signed_pence INTEGER NOT NULL);
        ''')
        load_orders(db, orders)
        load_payments(db, payments)
        return db.execute(RECONCILE).fetchall()
    finally:
        db.close()


def write_report(rows, out, exceptions_only=False):
    writer = csv.writer(out, lineterminator='\n')
    writer.writerow(REPORT_FIELDS)
    for order, status, expected, paid, difference, count in rows:
        if not exceptions_only or status != 'matched':
            writer.writerow((order, status, gbp(expected), gbp(paid), gbp(difference), count))


def summary(rows):
    counts = Counter(row[1] for row in rows)
    return {
        'order_keys': len(rows),
        'exceptions': len(rows) - counts['matched'],
        'status_counts': dict(sorted(counts.items())),
        'expected_gbp': gbp(sum(row[2] for row in rows)),
        'net_paid_gbp': gbp(sum(row[3] for row in rows)),
        'net_difference_gbp': gbp(sum(row[4] for row in rows)),
        'shortfall_gbp': gbp(sum(-row[4] for row in rows if row[4] < 0)),
        'excess_gbp': gbp(sum(row[4] for row in rows if row[4] > 0)),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('orders', type=Path)
    parser.add_argument('payments', type=Path)
    parser.add_argument('--exceptions-only', action='store_true', help='omit matched rows from CSV')
    parser.add_argument('--output', type=Path, help='write to a new file instead of stdout')
    args = parser.parse_args(argv)
    try:
        rows = reconcile(args.orders, args.payments)
        if args.output is None:
            write_report(rows, sys.stdout, args.exceptions_only)
        else:
            with args.output.open('x', encoding='utf-8', newline='') as report:
                write_report(rows, report, args.exceptions_only)
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(f'reconcile: {exc}', file=sys.stderr)
        return 2
    print(json.dumps(summary(rows)), file=sys.stderr)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
