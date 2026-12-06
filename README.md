# ofxstatement-easybank

[ofxstatement](https://github.com/kedder/ofxstatement) plugin for **easybank
(formerly Barclays) credit card** statements. It reads the monthly statement
PDF ("Kontoauszug zu Ihrer … Kreditkarte") and writes an OFX credit card
statement.

```
ofxstatement convert -t easybank --exact-amounts statement.pdf statement.ofx
```

Set `SOURCE_DATE_EPOCH` (for example to `0`) for byte-identical output; see
[Output](#output).

## Supported statements

The statement PDF as issued, read through its text layer (pdfplumber). A
scanned statement has no text layer and is refused; there is no OCR.

The card business moved from Barclays Bank Ireland PLC to BAWAG AG
(Niederlassung Deutschland), which later rebranded it easybank. Three
layouts are known and handled:

| Issuer named in the footer         | Statement title                                   | Account number label     |
|------------------------------------|---------------------------------------------------|--------------------------|
| Barclays Bank Ireland PLC          | `Kontoauszug vom …`                               | `Barclays Kontonummer:`  |
| BAWAG AG Niederlassung Deutschland | `Kontoauszug zu Ihrer Barclays Kreditkarte vom …` | `Kontonummer:`           |
| BAWAG AG Niederlassung Deutschland | `Kontoauszug zu Ihrer easybank Kreditkarte vom …` | `Kontonummer:`           |

A statement whose footer names neither issuer is refused.

## Output

- **Credit card statement:** `CREDITCARDMSGSRSV1/CCSTMTRS`, written by
  ofxstatement ≥ 0.9.4 for `account_type = CREDITCARD`.
- **Card account:** `CCACCTFROM/ACCTID` is the statement's account number
  (`Kontonummer`), read from the first page. It is the same for every card on
  the account and across the change of issuer; the card numbers, which appear
  only on statements with card transactions and are masked, are not used.
- **Issuer:** the sign-on `<FI>` is `<ORG>easybank</ORG><FID>easybank</FID>`
  for every layout, so the card keeps one identity across the change from
  Barclays to BAWAG (the account number did not change).
- **Balances:** the opening (`Alter Saldo`) and closing (`Neuer Saldo`)
  balance as printed on the first page, checked against the overview's
  `Alter Saldo vom` / `Neuer Saldo am` rows. The overview's rows are always
  required (it opens with `Alter Saldo vom` and ends with `Neuer Saldo am`);
  a header balance whose label is absent (not unreadable) is taken from them. A trailing `-` is an amount owed,
  so a balance owed and a purchase are negative, a repayment positive.
  `LEDGERBAL` carries the closing balance as of the period's last day.
- **Period:** `DTSTART`/`DTEND` are the statement's `Abrechnungszeitraum`, not
  the first and last line.
- **Amounts** are read as printed and must have exactly two decimals; nothing
  is rounded. Use `--exact-amounts` (or `exact_amounts = true`) so the writer
  never rounds either.
- **Deterministic:** everything the plugin produces depends only on the PDF.
  The one varying field is the writer's `DTSERVER`, the conversion time:
  ofxstatement ≥ 0.9.4 writes `SOURCE_DATE_EPOCH` instead when it is set, so
  with it set converting the same statement twice gives byte-identical files.
  A plugin cannot set `DTSERVER` itself.

Foreign-currency purchases are booked in EUR; the original amount and the
exchange rate (`ORIGINAL UMSATZ …`, `WECHSELKURS …`) are kept in the memo.

### Transaction types

| Line                                                                        | `TRNTYPE` |
|-----------------------------------------------------------------------------|-----------|
| Card purchase (a card section row, debited)                                 | `POS`     |
| Card refund (a card section row, credited)                                  | `CREDIT`  |
| Repayment by direct debit (`Per Lastschrift …`, `… Lastschrift`, credited)  | `PAYMENT` |
| Fees (`…jahresbeitrag…`, `…entgelt…`, `…gebühr…`)                           | `FEE`     |
| Interest (`…zins…`)                                                         | `INT`     |
| Anything else                                                               | `CREDIT` / `DEBIT` by sign |

## Payee, memo and transaction IDs (memo format 1)

The payee and memo are part of this plugin's output contract: the synthesised
transaction ID is derived from them, and a consumer that recognises a
re-converted line by its date, amount and memo relies on them staying the
same. The format is versioned as `MEMO_FORMAT_VERSION` (currently **1**,
logged with the plugin version on every conversion); any change to it bumps
the version and is noted in the CHANGELOG.

A line of the overview is its row (`Belegdatum Buchungsdatum Beschreibung
[Karte] Betrag±`) plus the detail lines printed below it, each stripped:

- `DTPOSTED`: the booking date (`Buchungs-/Valutadatum`); `DTUSER`: the
  receipt date (`Belegdatum`).
- The card column exists only in the overview's card sections
  (`Hauptkarte/n, …`), where every row must have one; outside them (repayments,
  fees, `Sonstige Umsätze`) a trailing `Visa` or `Mastercard` is part of the
  description.
- `NAME` (payee): the description, without the card column, cut to the 32
  characters OFX allows (trailing spaces removed).
- `MEMO`, joined with ` | `: the whole description if `NAME` had to cut it;
  the card column (`Mastercard`, `Mastercard A`, `Visa B A`, …) if the row has
  one; then the detail lines (original amount, exchange rate, the mandate
  reference and creditor ID of a repayment). A row with none of these has no
  `MEMO`; a memo over OFX's 255 characters fails the conversion.
- `FITID`: the first 16 hex digits of the SHA-256 of the UTF-8 JSON array
  `["<Belegdatum>","<Buchungsdatum>","<amount>","<NAME>","<MEMO>"]`, written
  compactly (`json.dumps(…, ensure_ascii=False, separators=(",", ":"))`):
  dates in ISO form (`2031-09-23`), the amount as a signed decimal (`-45.90`,
  `250.00`), a missing memo as `""`. The n-th repetition (n ≥ 1) of an
  identical line in the same statement appends `n` as a sixth element, so
  identical purchases on the same day keep distinct IDs.

The card holder named in the overview's card sections is never read.

## Failures

The conversion stops with a `ParseError` naming the reason, instead of
guessing, when:

- the file is not a PDF, its text cannot be extracted, or it has no text
  layer;
- the pages with text are not numbered `Seite 1 von M` … `Seite M von M` in
  order (a page is missing or unreadable), or a blank page lies between them
  (blank pages may only follow, as the back side does);
- the page footers (below `Seite N von M`) name no known issuer, or both;
- the first page has no account number, two different ones, or one that
  cannot be read in full (ten digits, followed by the next column's text on
  the same line);
- the period is missing, cannot be read, is invalid, or ends before it starts;
- an opening or closing balance is missing, cannot be read, is not in EUR, or
  the header and the overview disagree;
- the overview's column headers, a transaction or a balance row lie above its
  first title (the title is missing);
- the overview is missing, does not open with its opening row, has no
  closing row, or a row that looks booked (two dates, or a date and a signed
  amount) or a balance row follows the closing row, its opening row is not dated
  the day before the period, or its closing row not the period's last day;
- a line in the overview looks like a row (starts with a date, or ends with a
  signed amount) but cannot be read, its amount column is broken (the
  description would end in a digit or separator), or the overview holds text
  that belongs to no row;
- a row in a card section has no card column;
- a transaction's memo would exceed 255 characters;
- an amount has other than two decimals (sub-cent values are refused, not
  rounded);
- a line is booked outside the period;
- the lines do not add up: opening balance plus lines differs from the
  closing balance.

Error messages point to the page and line where they can; they never quote
the account number, names or merchants from the statement.

## Installation

```
pip install ofxstatement-easybank
```

Or from source:

```
git clone https://github.com/Ralphovi/ofxstatement-easybank
cd ofxstatement-easybank
python -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

## Development

```
make          # pytest, mypy, black, ruff
```

The tests use synthetic statement text only (`tests/fixtures.py`, one
statement per layout): invented names, numbers, merchants, dates and amounts.
Never add text from a real statement to the repository.

## License

This program is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version. See [LICENSE.txt](LICENSE.txt).

Copyright (C) 2026  Eduard Ralph
