# ofxstatement-easybank - easybank credit card statement plugin for ofxstatement
# Copyright (C) 2026  Eduard Ralph
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
"""Tests for ofxstatement-easybank, on synthetic statement text (fixtures.py)."""

from __future__ import annotations

import itertools
import logging
import re
from datetime import datetime
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from fixtures import (
    BARCLAYS_PAGES,
    BAWAG_BARCLAYS_PAGES,
    BAWAG_FOOTER,
    EASYBANK_PAGES,
    LAYOUTS,
)
from ofxstatement.exceptions import ParseError
from ofxstatement.ofx import OfxWriter
from ofxstatement.statement import CREDIT_CARD_ACCOUNT_TYPE, Statement

from ofxstatement_easybank import MEMO_FORMAT_VERSION
from ofxstatement_easybank.plugin import (
    FI_ID,
    FI_ORG,
    EasybankParser,
    EasybankPlugin,
    _trntype,
)


def _mock_pdf(pages: list[str]) -> MagicMock:
    pdf = MagicMock()
    pdf.__enter__ = MagicMock(return_value=pdf)
    pdf.__exit__ = MagicMock(return_value=False)
    pdf.pages = []
    for text in pages:
        page = MagicMock()
        page.extract_text.return_value = text
        pdf.pages.append(page)
    return pdf


def parse(pages: list[str]) -> Statement:
    with patch(
        "ofxstatement_easybank.plugin.pdfplumber.open", return_value=_mock_pdf(pages)
    ):
        return EasybankParser("statement.pdf").parse()


def replace(pages: list[str], old: str, new: str) -> list[str]:
    """The pages with one occurrence of ``old`` replaced (it must exist)."""
    joined = "\f".join(pages)
    assert old in joined, old
    return joined.replace(old, new, 1).split("\f")


def ofx(stmt: Statement) -> str:
    return OfxWriter(stmt, exact_amounts=True).toxml()


@pytest.fixture(autouse=True)
def _fixed_server_time(monkeypatch):
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1956528000")


# ── Every layout converts ──────────────────────────────────────────────────────


@pytest.mark.parametrize("layout", LAYOUTS)
def test_every_layout_converts(layout):
    stmt = parse(LAYOUTS[layout])
    stmt.assert_valid()
    for line in stmt.lines:
        line.assert_valid()
    assert stmt.account_type == CREDIT_CARD_ACCOUNT_TYPE
    assert stmt.currency == "EUR"
    assert stmt.account_id == "0000123456"
    assert stmt.lines


@pytest.mark.parametrize(
    "layout, issuer",
    [
        ("barclays", "Barclays Bank Ireland PLC"),
        ("bawag-barclays", "BAWAG AG Niederlassung Deutschland"),
        ("bawag-easybank", "BAWAG AG Niederlassung Deutschland"),
    ],
)
def test_issuer_is_recognised_per_layout(layout, issuer):
    with patch(
        "ofxstatement_easybank.plugin.pdfplumber.open",
        return_value=_mock_pdf(LAYOUTS[layout]),
    ):
        parser = EasybankParser("statement.pdf")
        parser.parse()
    assert parser.issuer == issuer


def test_plugin_returns_the_parser():
    parser = EasybankPlugin(MagicMock(), {}).get_parser("statement.pdf")
    assert isinstance(parser, EasybankParser)


# ── Lines ──────────────────────────────────────────────────────────────────────


def test_lines_of_the_barclays_layout():
    stmt = parse(BARCLAYS_PAGES)
    assert [(sl.trntype, sl.amount) for sl in stmt.lines] == [
        ("POS", Decimal("-45.90")),
        ("POS", Decimal("-1024.50")),
        ("CREDIT", Decimal("12.00")),
        ("POS", Decimal("-3.50")),
        ("POS", Decimal("-3.50")),
        ("PAYMENT", Decimal("250.00")),
        ("FEE", Decimal("-116.00")),
    ]


def test_dates_are_booking_date_and_receipt_date():
    line = parse(BARCLAYS_PAGES).lines[0]
    assert line.date == datetime(2031, 9, 24)
    assert line.date_user == datetime(2031, 9, 23)


def test_rows_continue_over_a_page_break():
    stmt = parse(BAWAG_BARCLAYS_PAGES)
    assert [sl.payee for sl in stmt.lines] == [
        "EXAMPLE BOOKSTORE MUSTERSTADT DE",
        "EXAMPLE HOTEL 0000 AMSTERDAM NL",
        "EXAMPLE MARKET MUSTERSTADT DEU",
        "Gutschrift Manuelle Lastschrift",
    ]
    # The page footer is not a detail of the row before the break.
    assert stmt.lines[1].memo == "Visa B A | ORIGINAL UMSATZ EUR 120,00"


def test_repayments_are_payments_with_their_mandate():
    for pages in (BARCLAYS_PAGES, BAWAG_BARCLAYS_PAGES, EASYBANK_PAGES):
        (repayment,) = [sl for sl in parse(pages).lines if sl.trntype == "PAYMENT"]
        assert repayment.amount > 0
        assert re.fullmatch(r"M0+\d \| DE00ZZZ0+\d", repayment.memo)


def test_card_refund_is_a_credit():
    refund = parse(BARCLAYS_PAGES).lines[2]
    assert (refund.trntype, refund.payee, refund.memo) == (
        "CREDIT",
        "EXAMPLE SHOP BERLIN DEU",
        "Mastercard",
    )


def test_instalment_offer_rows_after_the_overview_are_not_lines():
    stmt = parse(BARCLAYS_PAGES)
    assert len(stmt.lines) == 7
    assert sum(1 for sl in stmt.lines if sl.amount == Decimal("-1024.50")) == 1


def test_card_holder_is_never_read():
    for pages in LAYOUTS.values():
        for sl in parse(pages).lines:
            assert "Mustermann" not in (sl.payee or "") + (sl.memo or "")


@pytest.mark.parametrize(
    "payee, card, amount, expected",
    [
        ("EXAMPLE SHOP", "Mastercard", Decimal(-1), "POS"),
        ("EXAMPLE SHOP", "Mastercard", Decimal(1), "CREDIT"),
        ("Per Lastschrift dankend erhalten", None, Decimal(1), "PAYMENT"),
        ("Gutschrift Manuelle Lastschrift", None, Decimal(1), "PAYMENT"),
        ("Jahresbeitrag Kreditkarte", None, Decimal(-1), "FEE"),
        ("Auslandseinsatzentgelt", None, Decimal(-1), "FEE"),
        ("Sollzinsen", None, Decimal(-1), "INT"),
        ("Überweisung", None, Decimal(1), "CREDIT"),
        ("Belastung", None, Decimal(-1), "DEBIT"),
    ],
)
def test_trntype(payee, card, amount, expected):
    assert _trntype(payee, card, amount) == expected


# ── Balances ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "layout, opening, closing",
    [
        ("barclays", "-250.00", "-1181.40"),
        ("bawag-barclays", "-1181.40", "-75.25"),
        ("bawag-easybank", "-75.25", "0.00"),
    ],
)
def test_balances_from_the_statement(layout, opening, closing):
    stmt = parse(LAYOUTS[layout])
    assert stmt.start_balance == Decimal(opening)
    assert stmt.end_balance == Decimal(closing)
    assert stmt.start_balance + sum(sl.amount for sl in stmt.lines) == stmt.end_balance


def test_statements_chain():
    # Each synthetic statement opens with the previous one's closing balance.
    stmts = [parse(pages) for pages in LAYOUTS.values()]
    for before, after in itertools.pairwise(stmts):
        assert after.start_balance == before.end_balance


def test_table_balances_stand_in_for_missing_header_balances():
    pages = replace(BARCLAYS_PAGES, "Alter Saldo: EUR 250,00 -", "")
    pages = replace(pages, "Neuer Saldo: EUR 1.181,40 -", "Kreditkarte")
    stmt = parse(pages)
    assert (stmt.start_balance, stmt.end_balance) == (
        Decimal("-250.00"),
        Decimal("-1181.40"),
    )


def test_overview_must_open_with_its_opening_row():
    pages = replace(BARCLAYS_PAGES, "Alter Saldo vom 21. September 2031 250,00-\n", "")
    _fails(pages, "does not start with its opening balance row")


# ── Period ─────────────────────────────────────────────────────────────────────


def test_period_is_the_statements_not_the_lines():
    stmt = parse(EASYBANK_PAGES)
    assert [sl.date for sl in stmt.lines] == [datetime(2032, 5, 8)]
    assert (stmt.start_date, stmt.end_date) == (
        datetime(2032, 4, 22),
        datetime(2032, 5, 21),
    )
    xml = ofx(stmt)
    assert "<DTSTART>20320422</DTSTART><DTEND>20320521</DTEND>" in xml
    assert "<DTASOF>20320521000000</DTASOF>" in xml


# ── Identity and issuer ────────────────────────────────────────────────────────


def test_card_account_is_the_account_number_not_the_card_number():
    xml = ofx(parse(BAWAG_BARCLAYS_PAGES))
    assert "<CCACCTFROM><ACCTID>0000123456</ACCTID></CCACCTFROM>" in xml
    assert "999999XXXXXX" not in xml


def test_issuer_in_fi_and_credit_card_statement():
    xml = ofx(parse(BARCLAYS_PAGES))
    assert f"<FI><ORG>{FI_ORG}</ORG><FID>{FI_ID}</FID></FI>" in xml
    assert "<CREDITCARDMSGSRSV1><CCSTMTTRNRS>" in xml
    assert "<CCSTMTRS><CURDEF>EUR</CURDEF>" in xml
    assert "BANKACCTFROM" not in xml and "<STMTRS>" not in xml


def test_issuer_identity_is_the_same_across_layouts():
    fis = {
        re.search(r"<FI>.*</FI>", ofx(parse(pages))).group(0)
        for pages in LAYOUTS.values()
    }
    assert len(fis) == 1


# ── Output profile ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("layout", LAYOUTS)
def test_two_conversions_are_byte_identical(layout):
    assert ofx(parse(LAYOUTS[layout])) == ofx(parse(LAYOUTS[layout]))


@pytest.mark.parametrize("layout", LAYOUTS)
def test_output_meets_the_profile(layout):
    stmt = parse(LAYOUTS[layout])
    xml = ofx(stmt)
    assert "<DTSERVER>20320101000000</DTSERVER>" in xml
    # Exact amounts: every amount has exactly two decimals.
    amounts = re.findall(r"<(?:TRNAMT|BALAMT)>([^<]*)<", xml)
    assert amounts and all(re.fullmatch(r"-?\d+\.\d{2}", a) for a in amounts)
    # One FITID per line, all distinct, never a placeholder.
    fitids = re.findall(r"<FITID>([^<]*)<", xml)
    assert len(fitids) == len(stmt.lines) == len(set(fitids))
    assert all(re.fullmatch(r"[0-9a-f]{16}", f) for f in fitids)
    assert "UNKNOWN" not in xml
    # OFX 1.x field lengths.
    assert all(len(n) <= 32 for n in re.findall(r"<NAME>([^<]*)<", xml))
    assert all(len(m) <= 255 for m in re.findall(r"<MEMO>([^<]*)<", xml))


def test_identical_lines_get_distinct_ids():
    stmt = parse(BARCLAYS_PAGES)
    a, b = stmt.lines[3], stmt.lines[4]
    assert (a.date, a.amount, a.payee, a.memo) == (b.date, b.amount, b.payee, b.memo)
    assert a.id != b.id


# ── Memo format is pinned ──────────────────────────────────────────────────────
#
# A change to how payee or memo are built changes what a consumer sees for an
# already-imported line (and every FITID). If one of these tests fails, the
# change is deliberate only with MEMO_FORMAT_VERSION bumped, the README section
# updated and the expected values below replaced.


def test_memo_format_version():
    assert MEMO_FORMAT_VERSION == 1


def test_memo_format_is_pinned():
    stmt = parse(BARCLAYS_PAGES)
    assert [(sl.payee, sl.memo, sl.id) for sl in stmt.lines] == [
        ("EXAMPLE SHOP BERLIN DEU", "Mastercard", "fa20b5239d586859"),
        (
            "EXAMPLE AIRLINE 1234567 USA",
            "Mastercard | ORIGINAL UMSATZ USD 1.105,00 | WECHSELKURS 1 EUR = 1,0786 USD",
            "2d28aa39ca726bed",
        ),
        ("EXAMPLE SHOP BERLIN DEU", "Mastercard", "f0d3f891bf384b1d"),
        ("EXAMPLE CAFE MUSTERSTADT DEU", "Mastercard A", "01bd7d10dcfc9b4c"),
        ("EXAMPLE CAFE MUSTERSTADT DEU", "Mastercard A", "0aa45fda1ae934b2"),
        (
            "Per Lastschrift dankend erhalten",
            "M000000000000001 | DE00ZZZ00000000001",
            "32d561230ff7b810",
        ),
        ("Jahresbeitrag Kreditkarte", None, "569870eb79da13ef"),
    ]


def test_version_log_names_the_memo_format(caplog):
    with caplog.at_level(logging.INFO, logger="ofxstatement_easybank.plugin"):
        parse(BARCLAYS_PAGES)
    first = caplog.records[0].getMessage()
    assert first.startswith("ofxstatement-easybank version ")
    assert "(memo format 1)" in first


# ── Clear failures ─────────────────────────────────────────────────────────────


def _fails(pages: list[str], reason: str) -> None:
    with pytest.raises(ParseError, match=reason):
        parse(pages)


def test_missing_account_number():
    _fails(replace(BARCLAYS_PAGES, "Kontonummer: 0000123456", ""), "no account number")


def test_two_account_numbers():
    pages = replace(
        BARCLAYS_PAGES, "Kunden Nr: 0000000001", "Kontonummer: 0000654321 Kunde"
    )
    _fails(pages, "more than one account number")


def test_account_number_is_read_from_the_first_page_only():
    pages = replace(BARCLAYS_PAGES, "Kontonummer: 0000123456", "")
    pages = replace(pages, "Reklamation", "Kontonummer: 0000654321")
    _fails(pages, "no account number")


def test_unknown_issuer():
    pages = [
        p.replace("Barclays Bank Ireland PLC", "Example Bank") for p in BARCLAYS_PAGES
    ]
    _fails(pages, "no known issuer")


def test_two_issuers():
    pages = [*BARCLAYS_PAGES[:2], BARCLAYS_PAGES[2] + "\n" + BAWAG_FOOTER, ""]
    _fails(pages, "more than one issuer")


def test_issuer_is_read_from_the_footer_only():
    # A known issuer's name in the overview does not stand in for the footer.
    pages = [
        p.replace("Barclays Bank Ireland PLC", "Example Bank") for p in BARCLAYS_PAGES
    ]
    pages = replace(pages, "EXAMPLE SHOP BERLIN", "BARCLAYS BANK IRELAND PLC BERLIN")
    _fails(pages, "no known issuer")


def test_missing_period():
    _fails(
        replace(BARCLAYS_PAGES, "Abrechnungszeitraum: 22.09.2031 - 21.10.2031", ""),
        "no statement period",
    )


def test_invalid_period_date():
    _fails(
        replace(BARCLAYS_PAGES, "22.09.2031 - 21.10.2031", "31.09.2031 - 21.10.2031"),
        "invalid date",
    )


def test_period_ending_before_it_starts():
    _fails(
        replace(BARCLAYS_PAGES, "22.09.2031 - 21.10.2031", "22.09.2031 - 21.08.2031"),
        "ends before",
    )


def test_missing_opening_balance():
    pages = replace(BARCLAYS_PAGES, "Alter Saldo: EUR 250,00 -", "")
    pages = replace(pages, "Alter Saldo vom 21. September 2031 250,00-\n", "")
    _fails(pages, "opening balance")


def test_missing_closing_balance_row():
    # The card totals that follow the closing row are not transaction details.
    _fails(
        replace(BARCLAYS_PAGES, "Neuer Saldo am 21. Oktober 2031 1.181,40-", ""),
        "unexpected text in the transaction overview",
    )


def test_overview_without_an_end():
    pages = replace(EASYBANK_PAGES, "Neuer Saldo am 21. Mai 2032 0,00\nZinssätze\n", "")
    _fails(pages, "no closing balance")


def test_header_and_table_balance_disagree():
    pages = replace(
        BARCLAYS_PAGES, "Neuer Saldo: EUR 1.181,40 -", "Neuer Saldo: EUR 1.181,41 -"
    )
    _fails(pages, "closing balance in the header differs")


@pytest.mark.parametrize(
    "old, new",
    [
        ("Alter Saldo: EUR 250,00 -", "Alter Saldo: EUR 250,00 S"),
        ("Alter Saldo: EUR 250,00 -", "Alter Saldo: EUR +250,00"),
        ("Alter Saldo: EUR 250,00 -", "Alter Saldo: EUR +250,001"),
        ("Neuer Saldo: EUR 1.181,40 -", "Neuer Saldo: EUR 1181,40 -"),
    ],
)
def test_unreadable_header_balance(old, new):
    # A label whose value cannot be read fails, even though the overview's
    # balance row could stand in for a missing label.
    _fails(
        replace(BARCLAYS_PAGES, old, new),
        "cannot read the '(Alter|Neuer) Saldo' balance",
    )


def test_split_account_number():
    pages = replace(
        BARCLAYS_PAGES, "Kontonummer: 0000123456", "Kontonummer: 00001 23456"
    )
    _fails(pages, "cannot read the account number")


def test_period_with_a_malformed_year():
    pages = replace(
        BARCLAYS_PAGES, "22.09.2031 - 21.10.2031", "22.09.2031 - 21.10.20310"
    )
    _fails(pages, "cannot read the statement period")


def test_opening_date_is_not_the_day_before_the_period():
    pages = replace(
        BARCLAYS_PAGES,
        "Alter Saldo vom 21. September 2031",
        "Alter Saldo vom 1. September 2031",
    )
    _fails(pages, "opening balance's date")


@pytest.mark.parametrize(
    "row",
    [
        "09.5.2032 10.10.2031 EXAMPLE SHOP DEU Mastercard 13,37-",
        "EXAMPLE SHOP 10.10.2031 DEU Mastercard 13,37-",
        "EXAMPLE SHOP DEU Mastercard 13,37 +",
    ],
)
def test_row_shaped_detail_lines_are_refused(row):
    # Inserted after a row, as a pair that would still add up if both were
    # silently taken as details.
    reversed_row = row.replace("13,37-", "13,37+").replace("13,37 +", "13,37 -")
    pages = replace(
        BARCLAYS_PAGES,
        "M000000000000001\n",
        f"M000000000000001\n{row}\n{reversed_row}\n",
    )
    _fails(pages, "could not be read")


def test_detail_lines_continue_below_the_repeated_title():
    pages = replace(BAWAG_BARCLAYS_PAGES, "ORIGINAL UMSATZ EUR 120,00\n", "")
    pages = replace(
        pages,
        "datum Valutadatum\n05.01.2032",
        "datum Valutadatum\nORIGINAL UMSATZ EUR 120,00\n05.01.2032",
    )
    assert parse(pages).lines[1].memo == "Visa B A | ORIGINAL UMSATZ EUR 120,00"


def test_ids_do_not_depend_on_where_payee_and_memo_split():
    pages = replace(
        BARCLAYS_PAGES,
        "15.10.2031 15.10.2031 Jahresbeitrag Kreditkarte 116,00-",
        "15.10.2031 15.10.2031 A | B 58,00-\nC\n15.10.2031 15.10.2031 A 58,00-\nB | C",
    )
    first, second = parse(pages).lines[-2:]
    assert (first.payee, first.memo, second.payee, second.memo) == (
        "A | B",
        "C",
        "A",
        "B | C",
    )
    assert first.id != second.id


def test_foreign_currency_balance():
    pages = replace(
        BARCLAYS_PAGES, "Alter Saldo: EUR 250,00 -", "Alter Saldo: USD 250,00 -"
    )
    _fails(pages, "only EUR")


def test_lines_that_do_not_add_up():
    pages = replace(BARCLAYS_PAGES, "Mastercard 45,90-", "Mastercard 45,80-")
    _fails(pages, "do not add up")


def test_closing_date_is_not_the_period_end():
    pages = replace(
        BARCLAYS_PAGES,
        "Neuer Saldo am 21. Oktober 2031",
        "Neuer Saldo am 20. Oktober 2031",
    )
    _fails(pages, "closing balance's date")


def test_unknown_month_name():
    pages = replace(
        BARCLAYS_PAGES,
        "Neuer Saldo am 21. Oktober 2031",
        "Neuer Saldo am 21. Octobre 2031",
    )
    _fails(pages, "unknown month")


def test_line_booked_outside_the_period():
    pages = replace(BARCLAYS_PAGES, "23.09.2031 24.09.2031", "23.09.2031 21.09.2031")
    _fails(pages, "outside the statement period")


def test_unreadable_row():
    pages = replace(BARCLAYS_PAGES, "Mastercard 45,90-", "Mastercard 45,90")
    _fails(pages, "could not be read")


def test_unexpected_text_before_the_first_row():
    pages = replace(
        BARCLAYS_PAGES, "Hauptkarte/n, Max Mustermann\n23.09", "Übertrag\n23.09"
    )
    _fails(pages, "unexpected text")


def test_second_opening_balance_row():
    pages = replace(
        BARCLAYS_PAGES, "Sonstige Umsätze", "Alter Saldo vom 21. September 2031 250,00-"
    )
    _fails(pages, "unexpected opening balance")


def test_missing_overview():
    footer = BARCLAYS_PAGES[1].split("Seite 2 von 3")[1]
    pages = [
        BARCLAYS_PAGES[0],
        "Zinssätze\nSeite 2 von 3" + footer,
        *BARCLAYS_PAGES[2:],
    ]
    _fails(pages, "no transaction overview")


@pytest.mark.parametrize(
    "old, new",
    [
        ("Mastercard 45,90-", "Mastercard 45,905-"),
        ("Alter Saldo: EUR 250,00 -", "Alter Saldo: EUR 250,001 -"),
        (
            "Neuer Saldo am 21. Oktober 2031 1.181,40-",
            "Neuer Saldo am 21. Oktober 2031 1.181,4-",
        ),
    ],
)
def test_sub_cent_amounts_are_refused(old, new):
    _fails(replace(BARCLAYS_PAGES, old, new), "decimal")


def test_no_text_layer():
    _fails(["", "", ""], "no text layer")


def test_long_description_is_cut_for_name_and_kept_in_memo():
    line = parse(BAWAG_BARCLAYS_PAGES).lines[0]
    assert line.payee == "EXAMPLE BOOKSTORE MUSTERSTADT DE"
    assert line.memo == "EXAMPLE BOOKSTORE MUSTERSTADT DEU | Mastercard"


def test_memo_longer_than_ofx_allows():
    pages = replace(
        BARCLAYS_PAGES, "M000000000000001\n", "M000000000000001\n" + "X" * 260 + "\n"
    )
    _fails(pages, "exceed the 255 characters")


def test_missing_middle_page():
    _fails([BARCLAYS_PAGES[0], BARCLAYS_PAGES[2], ""], "is not numbered")


def test_blank_middle_page():
    _fails([BARCLAYS_PAGES[0], "", *BARCLAYS_PAGES[2:]], "page without text")


def test_page_without_number():
    pages = replace(BARCLAYS_PAGES, "Seite 2 von 3", "")
    _fails(pages, "page 2 is not numbered")


@pytest.mark.parametrize(
    "amount",
    ["1. 024,50-", "1 .024,50-", "1.0 24,50-", "024,50-"],
)
def test_amount_column_with_a_break_is_refused(amount):
    # In a card section, where the break also loses the card column.
    pages = replace(
        BARCLAYS_PAGES, "1234567 USA Mastercard 1.024,50-", f"1234567 USA {amount}"
    )
    _fails(pages, "could not be read|no card column")
    # Outside one: the description would end in the amount's start.
    pages = replace(
        BARCLAYS_PAGES, "Jahresbeitrag Kreditkarte 116,00-", f"Jahresbeitrag {amount}"
    )
    _fails(pages, "could not be read")


@pytest.mark.parametrize("number", ["00001", "00001234567"])
def test_account_number_of_another_length(number):
    pages = replace(
        BARCLAYS_PAGES,
        "Kontonummer: 0000123456 Neuer Saldo",
        f"Kontonummer: {number} Neuer Saldo",
    )
    _fails(pages, "cannot read the account number")


def test_account_number_broken_over_two_lines():
    pages = replace(
        BARCLAYS_PAGES,
        "Kontonummer: 0000123456 Neuer Saldo",
        "Kontonummer: 00001\n23456 Neuer Saldo",
    )
    _fails(pages, "cannot read the account number")


def test_period_end_followed_by_junk():
    pages = replace(
        BARCLAYS_PAGES, "21.10.2031 Alter Saldo", "21.10.2031oops Alter Saldo"
    )
    _fails(pages, "cannot read the statement period")


def test_card_column_is_read_only_in_card_sections():
    pages = replace(
        BARCLAYS_PAGES,
        "Jahresbeitrag Kreditkarte 116,00-",
        "Jahresbeitrag Visa 116,00-",
    )
    fee = parse(pages).lines[-1]
    assert (fee.trntype, fee.payee, fee.memo) == ("FEE", "Jahresbeitrag Visa", None)


@pytest.mark.parametrize("payee", ["EXAMPLE SHOP 24", "EXAMPLE SHOP LTD."])
def test_card_row_payee_may_end_in_digit_or_punctuation(payee):
    pages = replace(
        BARCLAYS_PAGES, "EXAMPLE SHOP BERLIN DEU Mastercard", f"{payee} Mastercard"
    )
    assert payee in [line.payee for line in parse(pages).lines]


def test_card_section_row_without_card_column():
    pages = replace(BARCLAYS_PAGES, "BERLIN DEU Mastercard 45,90-", "BERLIN DEU 45,90-")
    _fails(pages, "no card column")


@pytest.mark.parametrize("pages", [BARCLAYS_PAGES, BAWAG_BARCLAYS_PAGES])
def test_rows_above_a_missing_overview_title(pages):
    # The column headers, the opening row or a row before the first title.
    pages = [pages[0], pages[1].replace("Umsatzübersicht\n", "", 1), *pages[2:]]
    _fails(pages, "outside the transaction overview")


def test_closing_row_without_opening_row():
    pages = replace(EASYBANK_PAGES, "Alter Saldo vom 21. April 2032 75,25-\n", "")
    pages = replace(pages, "08.05.2032 08.05.2032 Per Lastschrift", "Per Lastschrift")
    pages = replace(pages, "Per Lastschrift dankend erhalten 75,25+\n", "")
    pages = replace(pages, "M000000000000003\nDE00ZZZ00000000003\n", "")
    _fails(pages, "does not start with its opening balance row")


@pytest.mark.parametrize(
    "after",
    [
        "01.10.2031 02.10.2031 EXAMPLE SHOP BERLIN DEU Mastercard 13,37-",
        "Neuer Saldo am 21. Oktober 2031 1.181,40-",
        "01.10.2031 02.10.2031 EXAMPLE SHOP BERLIN DEU Mastercard 13,37 -",
        "01.10.2031 EXAMPLE SHOP BERLIN DEU 13,37+",
    ],
)
def test_rows_after_the_closing_row(after):
    pages = replace(BARCLAYS_PAGES, "Zinssätze\n", f"{after}\nZinssätze\n")
    _fails(pages, "after the overview's closing balance")


def test_text_extraction_failure():
    pdf = _mock_pdf(BARCLAYS_PAGES)
    pdf.pages[1].extract_text.side_effect = ValueError("broken content stream")
    with (
        patch("ofxstatement_easybank.plugin.pdfplumber.open", return_value=pdf),
        pytest.raises(ParseError, match="could not be extracted"),
    ):
        EasybankParser("statement.pdf").parse()


def test_not_a_pdf(tmp_path):
    path = tmp_path / "statement.pdf"
    path.write_text("not a pdf")
    with pytest.raises(ParseError, match="could not be opened as a PDF"):
        EasybankParser(str(path)).parse()
