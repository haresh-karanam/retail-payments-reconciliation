# Retail payments reconciliation

Two exports can disagree even when the difference in their totals looks small. This command-line tool matches GBP orders to captures and refunds, then produces a CSV of balances by order. A retail operations analyst could start with the exceptions and check them against the source exports.

## Run on a Mac

You need Git and Python 3.10 or later. Check with `git --version` and `python3 --version`. If Python is missing or too old, install it from [python.org](https://www.python.org/downloads/macos/). There is nothing to install with pip; the project uses Python's built-in SQLite library.

```sh
git clone https://github.com/haresh-karanam/retail-payments-reconciliation.git
cd retail-payments-reconciliation
python3 reconcile.py sample/orders.csv sample/payments.csv --exceptions-only
python3 -m unittest discover -s tests -v
```

The CSV goes to stdout and the JSON summary goes to stderr. To save the CSV, append `--output exceptions.csv`. The file must not already exist. Drop `--exceptions-only` to include matched rows. It changes the CSV only, not the summary. Finding exceptions is a successful run; invalid input or an I/O error exits with status 2.

## What the example shows

All sample rows are synthetic and contain no customer details. Six orders and seven payment events produce seven order keys, including one payment with no matching order. Three keys match, including a zero-balance order with no payment. The four rows below are from the example run.

| Order | Result | Expected | Net paid | Difference |
| --- | --- | ---: | ---: | ---: |
| ORD-103 | Missing payment | £15.00 | £0.00 | −£15.00 |
| ORD-104 | Underpaid after refund | £40.00 | £35.00 | −£5.00 |
| ORD-105 | Overpaid | £12.00 | £13.00 | +£1.00 |
| ORD-999 | Payment without order | £0.00 | £8.00 | +£8.00 |

Net paid is £115.50 against £126.50 expected, a gap of −£11.00. The net hides two different review queues: £20.00 of shortfalls and £9.00 of excess, of which £8.00 belongs to a payment with no matching order. These are differences to investigate, not confirmed losses.

## Use your own exports

| File | Exact header | What a row represents |
| --- | --- | --- |
| Orders | `order_id,expected_gbp` | One order and the amount it should retain after any expected adjustments |
| Payments | `payment_id,order_id,kind,amount_gbp` | One actual `capture` or `refund`, with a unique payment ID |

Use UTF-8 CSV and positive or zero amounts such as `40.00` (up to seven digits before the decimal and two after). Supply refunds as positive amounts; their `kind` determines the sign. IDs are case-sensitive, up to 64 characters, and start with a letter or digit; hyphens and underscores are also allowed after that. Surrounding spaces in values are trimmed. Duplicate order or payment IDs are rejected before producing a report.

Export both files for the same scope and cut-off. This tool does not match payouts, infer fees, reconcile across currencies or determine whether a missing payment is caused by timing. An order with an expected balance of zero and no payment is treated as matched. A payment for an unknown order stays flagged even when its captures and refunds net to zero.

## How it works

1. Python validates the input and converts GBP amounts to integer pence, avoiding decimal rounding in comparisons.
2. SQLite groups captures and refunds by order before joining. That means two payments for one order never double-count its expected value.
3. The query joins against the union of both order-ID sets. A normal left join from orders alone would hide payments for unknown orders. For those rows the report uses zero expected so that the totals tie out.

For an interview, run the sample and explain why ORD-102 still matches after two separate captures, then explain why ORD-999 survives the join. Try editing the sample in a copy to see how a refund moves an order into the review queue.

Built with AI assistance for a data portfolio. The assistant ran the sample and 17 tests on Linux with Python 3.10.12 on 25 December 2026. The Mac steps were not tested on a Mac.
