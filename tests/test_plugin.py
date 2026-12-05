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

import logging
import re
from datetime import datetime
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from fixtures import BARCLAYS_PAGES, BAWAG_BARCLAYS_PAGES, EASYBANK_PAGES, LAYOUTS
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
        "EXAMPLE BOOKSTORE MUSTERSTADT DEU",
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
    for before, after in zip(stmts, stmts[1:]):
        assert after.start_balance == before.end_balance


def test_table_balances_stand_in_for_missing_header_balances():
    pages = replace(BARCLAYS_PAGES, "Alter Saldo: EUR 250,00 -", "")
    pages = replace(pages, "Neuer Saldo: EUR 1.181,40 -", "")
    stmt = parse(pages)
    assert (stmt.start_balance, stmt.end_balance) == (
        Decimal("-250.00"),
        Decimal("-1181.40"),
    )


def test_header_balances_stand_in_for_missing_table_balances():
    pages = replace(BARCLAYS_PAGES, "Alter Saldo vom 21. September 2031 250,00-\n", "")
    stmt = parse(pages)
    assert stmt.start_balance == Decimal("-250.00")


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
        ("EXAMPLE SHOP BERLIN DEU", "Mastercard", "bee22c1f90d34019"),
        (
            "EXAMPLE AIRLINE 1234567 USA",
            "Mastercard | ORIGINAL UMSATZ USD 1.105,00 | WECHSELKURS 1 EUR = 1,0786 USD",
            "496387c4c5fd8268",
        ),
        ("EXAMPLE SHOP BERLIN DEU", "Mastercard", "dd60d9091baf4a71"),
        ("EXAMPLE CAFE MUSTERSTADT DEU", "Mastercard A", "beba81d3d13890fe"),
        ("EXAMPLE CAFE MUSTERSTADT DEU", "Mastercard A", "baaf35544e35ada4"),
        (
            "Per Lastschrift dankend erhalten",
            "M000000000000001 | DE00ZZZ00000000001",
            "8deaf6ee6a988ade",
        ),
        ("Jahresbeitrag Kreditkarte", None, "68b24e0e74ec0a90"),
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
    pages = replace(BARCLAYS_PAGES, "Kunden Nr: 0000000001", "Kontonummer: 0000654321")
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
    pages = replace(
        BARCLAYS_PAGES, "Reklamation", BAWAG_BARCLAYS_PAGES[0].splitlines()[-1]
    )
    _fails(pages, "more than one issuer")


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
    _fails(pages, "no opening balance")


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


def test_unreadable_balance_sign():
    pages = replace(
        BARCLAYS_PAGES, "Alter Saldo: EUR 250,00 -", "Alter Saldo: EUR 250,00 S"
    )
    _fails(pages, "sign")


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
    pages = [p.replace("Umsatzübersicht", "Übersicht") for p in BARCLAYS_PAGES]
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


def test_not_a_pdf(tmp_path):
    path = tmp_path / "statement.pdf"
    path.write_text("not a pdf")
    with pytest.raises(ParseError, match="could not be opened as a PDF"):
        EasybankParser(str(path)).parse()
