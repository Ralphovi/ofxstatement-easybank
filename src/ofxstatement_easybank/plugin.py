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
"""easybank (formerly Barclays) credit card statement parser for ofxstatement.

Reads the monthly statement PDF ("Kontoauszug zu Ihrer … Kreditkarte") through
its text layer and writes a credit card statement (``CCSTMTRS``) with the
issuer in the sign-on ``<FI>``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

import pdfplumber
from ofxstatement.exceptions import ParseError
from ofxstatement.parser import StatementParser
from ofxstatement.plugin import Plugin
from ofxstatement.statement import (
    CREDIT_CARD_ACCOUNT_TYPE,
    Statement,
    StatementLine,
)

from ofxstatement_easybank import MEMO_FORMAT_VERSION, plugin_version

logger = logging.getLogger(__name__)

# ── Issuer ─────────────────────────────────────────────────────────────────────

#: The card issuer written to the sign-on ``<FI>``. The card business moved
#: from Barclays Bank Ireland PLC to BAWAG AG (easybank) with the account
#: number unchanged, so the issuer identity stays the same across both.
FI_ORG = "easybank"
FI_ID = "easybank"

#: Legal entities named in the statement footer, with whitespace removed (the
#: text layer of newer statements drops the spaces between words). A statement
#: naming none of them is not one this plugin knows how to read.
ISSUER_MARKERS = {
    "BarclaysBankIrelandPLC": "Barclays Bank Ireland PLC",
    "BAWAGAGNiederlassungDeutschland": "BAWAG AG Niederlassung Deutschland",
}

# ── Patterns ───────────────────────────────────────────────────────────────────

# An amount as printed: German locale, thousands dots, any number of decimals
# (anything but two is refused when read, never rounded).
_AMOUNT = r"(?:0|[1-9]\d{0,2}(?:\.\d{3})*),\d+"

# "Abrechnungszeitraum: 22.12.2025 - 21.01.2026"
PERIOD_RE = re.compile(
    r"Abrechnungszeitraum:\s*(\d{2}\.\d{2}\.\d{4})\s*-\s*(\d{2}\.\d{2}\.\d{4})(?=\s|$)"
)
PERIOD_LABEL = "Abrechnungszeitraum"

# "Kontonummer: 1234567890", labelled "Barclays Kontonummer:" on older statements
# The number is followed by the next column's text on the same line
# ("… Neuer Saldo: …"), so a number split by a space or a line break is
# refused instead of cut short.
# The account number has ten digits; a shorter one is a number cut by a line
# break and refused.
ACCOUNT_RE = re.compile(r"\bKontonummer:[ \t]*(\d{10})(?=[ \t]+[^\d\s])")
ACCOUNT_LABEL_RE = re.compile(r"\bKontonummer:")

# Header balances: "Alter Saldo: EUR 1.234,56 -" (a trailing "-" is a debit,
# i.e. an amount owed). Everything after the label must be the balance.
HEADER_BALANCE_LABEL_RE = re.compile(r"\b(Alter|Neuer) Saldo:([^\n]*)$", re.MULTILINE)
HEADER_BALANCE_VALUE_RE = re.compile(rf"\s*([A-Z]{{3}})\s*({_AMOUNT})(?:\s?(-))?\s*")

# Table balances: "Alter Saldo vom 21. Dezember 2025 1.234,56-",
# "Neuer Saldo am 21. Januar 2026 123,45-"
TABLE_BALANCE_RE = re.compile(
    rf"^(Alter Saldo vom|Neuer Saldo am) (\d{{1,2}})\. (\S+) (\d{{4}}) ({_AMOUNT})(-?)$"
)

# A transaction row: Belegdatum, Buchungsdatum, description, amount with sign.
TXN_RE = re.compile(
    rf"^(\d{{2}}\.\d{{2}}\.\d{{4}}) (\d{{2}}\.\d{{2}}\.\d{{4}}) (.+) ({_AMOUNT})([-+])$"
)

# A line that starts with a date or ends with a signed amount looks like a
# row; one that is not a TXN_RE row is refused rather than taken as a detail.
ROW_LIKE_RE = re.compile(r"^\d{1,2}\.\d{1,2}\.|\d,\d+\s?[-+]$")

# After the closing row only the instalment offer's rows may start with a
# date ("dd.mm.yyyy text amount- dd.mm.yyyy"); two leading dates, or a leading
# date with a trailing signed amount, is a booked row.
AFTER_CLOSING_ROW_RE = re.compile(
    r"^\d{1,2}\.\d{1,2}\.\d{2,4}\s+\d{1,2}\.\d{1,2}\.|^\d{1,2}\.\d{1,2}\..*\d,\d+\s?[-+]$"
)

# The card column at the end of a card transaction's description:
# "Mastercard", "Mastercard A", "Visa B A".
CARD_RE = re.compile(r"\s((?:Mastercard|Visa)(?: [A-Z])*)$")

# Lines of the transaction overview that are layout, not transaction details.
TABLE_TITLE = "Umsatzübersicht"
COLUMN_HEADER_RE = re.compile(r"^(Beleg- Buchungs-/ Beschreibung|datum Valutadatum$)")
PAGE_NUMBER_RE = re.compile(r"^Seite (\d+) von (\d+)$")
PAGE_FOOTER_RE = PAGE_NUMBER_RE
# "Hauptkarte/n, <card holder>" and the like; the holder is never read.
CARD_SECTION_RE = re.compile(r"^\S*karte/n,")
# "Sonstige Umsätze"
SUBSECTION_RE = re.compile(r"^\S+ Umsätze$")

# OFX 1.x field lengths: NAME is A-32, MEMO A-255.
NAME_MAX = 32
MEMO_MAX = 255

GERMAN_MONTHS = {
    "januar": 1,
    "februar": 2,
    "märz": 3,
    "maerz": 3,
    "april": 4,
    "mai": 5,
    "juni": 6,
    "juli": 7,
    "august": 8,
    "september": 9,
    "oktober": 10,
    "november": 11,
    "dezember": 12,
}


def _amount(digits: str, negative: bool) -> Decimal:
    """Read a German-locale amount. Anything but exactly two decimals is refused:
    the OFX writer would round it, and a statement prints whole cents."""
    decimals = digits.rsplit(",", 1)[1]
    if len(decimals) != 2:
        raise ParseError(
            0,
            f"amount with {len(decimals)} decimal(s) where cents are expected; "
            "refusing to round it",
        )
    value = Decimal(digits.replace(".", "").replace(",", "."))
    return -value if negative else value


def _date(ddmmyyyy: str) -> datetime:
    try:
        return datetime.strptime(ddmmyyyy, "%d.%m.%Y")
    except ValueError:
        raise ParseError(0, f"invalid date {ddmmyyyy!r}") from None


def _german_date(day: str, month: str, year: str) -> datetime:
    m = GERMAN_MONTHS.get(month.lower())
    if m is None:
        raise ParseError(0, f"unknown month name {month!r}")
    try:
        return datetime(int(year), m, int(day))
    except ValueError:
        raise ParseError(0, f"invalid date {day}. {month} {year}") from None


def _trntype(payee: str, card: str | None, amount: Decimal) -> str:
    """OFX transaction type of a line."""
    if card:
        # A card line is a purchase, or a merchant's refund when credited.
        return "POS" if amount < 0 else "CREDIT"
    lower = payee.lower()
    if "lastschrift" in lower and amount > 0:
        # "Per Lastschrift dankend erhalten", "Gutschrift Manuelle Lastschrift":
        # the monthly repayment collected from the reference account.
        return "PAYMENT"
    if any(word in lower for word in ("jahresbeitrag", "entgelt", "gebühr")):
        return "FEE"
    if "zins" in lower:
        return "INT"
    return "CREDIT" if amount > 0 else "DEBIT"


def _id_fields(line: StatementLine) -> list[str]:
    """The fields a transaction ID is derived from (see README, memo format 1)."""
    assert line.date is not None and line.date_user is not None
    return [
        line.date_user.date().isoformat(),
        line.date.date().isoformat(),
        str(line.amount),
        line.payee or "",
        line.memo or "",
    ]


def _make_id(fields: list[str], occurrence: int) -> str:
    """Stable 16-hex-char transaction ID: SHA-256 of the fields as a JSON array,
    so no two different field lists hash the same input."""
    values: list[str | int] = [*fields, occurrence] if occurrence else [*fields]
    raw = json.dumps(values, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _check_page_numbers(pages: list[str]) -> None:
    """Every page with text carries "Seite N von M", numbered 1 to M in order;
    only blank pages (a back side) may follow. A page that is missing or has
    lost its text would otherwise drop its transactions unnoticed."""
    texts = [text for text in pages if text.strip()]
    if any(not text.strip() for text in pages[: len(texts)]):
        raise ParseError(0, "a page without text lies between pages with text")
    for number, text in enumerate(texts, 1):
        marks = [
            m.groups()
            for m in (PAGE_NUMBER_RE.match(line.strip()) for line in text.splitlines())
            if m
        ]
        if marks != [(str(number), str(len(texts)))]:
            raise ParseError(
                0,
                f"page {number} is not numbered 'Seite {number} von {len(texts)}': "
                "a page is missing or unreadable",
            )


@dataclass
class _Row:
    """A transaction row and its continuation lines, as printed."""

    user_date: str
    book_date: str
    description: str
    digits: str
    sign: str
    # In a card section ("Hauptkarte/n, …"), where every row has a card column.
    card_section: bool = False
    details: list[str] = field(default_factory=list)


@dataclass
class _Table:
    """The transaction overview ("Umsatzübersicht") of a statement."""

    rows: list[_Row] = field(default_factory=list)
    opening: tuple[datetime, Decimal] | None = None
    closing: tuple[datetime, Decimal] | None = None


# ── Plugin ─────────────────────────────────────────────────────────────────────


class EasybankPlugin(Plugin):
    """easybank (formerly Barclays) credit card statements (PDF)"""

    def get_parser(self, filename: str) -> EasybankParser:
        return EasybankParser(filename)


class EasybankParser(StatementParser[str]):
    """Parse an easybank / Barclays credit card statement PDF into OFX."""

    def __init__(self, filename: str) -> None:
        super().__init__()
        self.fin = filename
        self.issuer = ""

    # Required by the base class; parse() is overridden entirely.
    def split_records(self) -> Iterator[str]:
        return iter([])

    def parse_record(self, _: str) -> StatementLine | None:
        return None

    def parse(self) -> Statement:
        logger.info(
            "ofxstatement-easybank version %s (memo format %d)",
            plugin_version(),
            MEMO_FORMAT_VERSION,
        )
        pages = self._read_pages()
        header = pages[0]

        self.issuer = self._issuer(pages)
        account_id = self._account_id(header)
        start_date, end_date = self._period(header)
        start_balance, end_balance = self._header_balances(header)
        table = self._table(pages)

        start_balance = self._reconcile_balance("opening", start_balance, table.opening)
        end_balance = self._reconcile_balance("closing", end_balance, table.closing)
        if table.opening is not None and table.opening[0] != start_date - timedelta(1):
            raise ParseError(
                0,
                "the opening balance's date is not the day before the statement period",
            )
        if table.closing is not None and table.closing[0] != end_date:
            raise ParseError(
                0,
                "the closing balance's date differs from the end of the statement period",
            )

        stmt = Statement(
            account_id=account_id,
            currency="EUR",
            account_type=CREDIT_CARD_ACCOUNT_TYPE,
        )
        stmt.fi_org = FI_ORG
        stmt.fi_id = FI_ID
        stmt.start_date = start_date
        stmt.end_date = end_date
        stmt.start_balance = start_balance
        stmt.end_balance = end_balance

        seen: Counter[str] = Counter()
        for row in table.rows:
            line = self._line(row)
            if not (start_date <= line.date <= end_date):  # type: ignore[operator]
                raise ParseError(
                    0, "a transaction is booked outside the statement period"
                )
            fields = _id_fields(line)
            key = json.dumps(fields)
            line.id = _make_id(fields, seen[key])
            seen[key] += 1
            stmt.lines.append(line)

        total = sum(
            (sl.amount for sl in stmt.lines if sl.amount is not None), Decimal(0)
        )
        if start_balance + total != end_balance:
            raise ParseError(
                0,
                "the transactions do not add up: opening balance plus "
                f"{len(stmt.lines)} transaction(s) differs from the closing balance "
                f"by {end_balance - start_balance - total}",
            )

        self.statement = stmt
        logger.info(
            "Done: %d transaction(s), period %s to %s, issuer %s",
            len(stmt.lines),
            start_date.date().isoformat(),
            end_date.date().isoformat(),
            self.issuer,
        )
        return stmt

    # ── Input ──────────────────────────────────────────────────────────────────

    def _read_pages(self) -> list[str]:
        try:
            pdf_cm = pdfplumber.open(self.fin)
        except Exception as exc:
            raise ParseError(0, f"{self.fin!r} could not be opened as a PDF") from exc
        try:
            with pdf_cm as pdf:
                pages = [page.extract_text() or "" for page in pdf.pages]
        except Exception as exc:
            raise ParseError(
                0, f"the text of {self.fin!r} could not be extracted"
            ) from exc
        logger.info("PDF: %d page(s)", len(pages))
        if not any(text.strip() for text in pages):
            raise ParseError(
                0,
                f"{self.fin!r} has no text layer (a scanned image?); "
                "only the statement PDF as issued can be read",
            )
        _check_page_numbers(pages)
        return pages

    # ── Header ─────────────────────────────────────────────────────────────────

    @staticmethod
    def _issuer(pages: list[str]) -> str:
        """The issuer named in the page footers: the lines below "Seite N von M"."""
        footers = []
        for text in pages:
            lines = text.splitlines()
            for i, line in enumerate(lines):
                if PAGE_FOOTER_RE.match(line.strip()):
                    footers.extend(lines[i + 1 :])
                    break
        compact = re.sub(r"\s+", "", "\n".join(footers))
        found = [name for marker, name in ISSUER_MARKERS.items() if marker in compact]
        if len(found) != 1:
            raise ParseError(
                0,
                "not a recognised easybank / Barclays credit card statement: "
                + (
                    "no known issuer in the footer"
                    if not found
                    else "more than one issuer named in the footer"
                ),
            )
        return found[0]

    @staticmethod
    def _account_id(header: str) -> str:
        numbers = set(ACCOUNT_RE.findall(header))
        if len(ACCOUNT_LABEL_RE.findall(header)) != len(ACCOUNT_RE.findall(header)):
            raise ParseError(0, "cannot read the account number (Kontonummer)")
        if not numbers:
            raise ParseError(0, "no account number (Kontonummer) on the first page")
        if len(numbers) > 1:
            raise ParseError(
                0, "more than one account number (Kontonummer) on the first page"
            )
        return numbers.pop()

    @staticmethod
    def _period(header: str) -> tuple[datetime, datetime]:
        periods = set(PERIOD_RE.findall(header))
        if header.count(PERIOD_LABEL) != len(PERIOD_RE.findall(header)):
            raise ParseError(
                0, "cannot read the statement period (Abrechnungszeitraum)"
            )
        if not periods:
            raise ParseError(
                0, "no statement period (Abrechnungszeitraum) on the first page"
            )
        if len(periods) > 1:
            raise ParseError(0, "more than one statement period on the first page")
        start, end = (_date(d) for d in periods.pop())
        if start > end:
            raise ParseError(0, "the statement period ends before it starts")
        return start, end

    @staticmethod
    def _header_balances(header: str) -> tuple[Decimal | None, Decimal | None]:
        found: dict[str, set[Decimal]] = {"Alter": set(), "Neuer": set()}
        for m in HEADER_BALANCE_LABEL_RE.finditer(header):
            label, rest = m.groups()
            value = HEADER_BALANCE_VALUE_RE.fullmatch(rest)
            if value is None:
                raise ParseError(0, f"cannot read the '{label} Saldo' balance")
            currency, digits, minus = value.groups()
            if currency != "EUR":
                raise ParseError(
                    0, f"balance in {currency}; only EUR statements are supported"
                )
            found[label].add(_amount(digits, minus == "-"))
        for label, values in found.items():
            if len(values) > 1:
                raise ParseError(0, f"'{label} Saldo' appears with different amounts")
        opening = next(iter(found["Alter"]), None)
        closing = next(iter(found["Neuer"]), None)
        return opening, closing

    @staticmethod
    def _reconcile_balance(
        which: str, header: Decimal | None, table: tuple[datetime, Decimal] | None
    ) -> Decimal:
        if header is None and table is None:
            raise ParseError(0, f"no {which} balance on the statement")
        if header is not None and table is not None and header != table[1]:
            raise ParseError(
                0,
                f"the {which} balance in the header differs from the one in the table",
            )
        return header if header is not None else table[1]  # type: ignore[index]

    # ── Transaction overview ───────────────────────────────────────────────────

    @staticmethod
    def _table(pages: list[str]) -> _Table:
        """Read the transaction overview: from its title to "Neuer Saldo am"."""
        table = _Table()
        inside = False
        card_section = False
        current: _Row | None = None
        for page_no, text in enumerate(pages, 1):
            for line_no, raw in enumerate(text.splitlines(), 1):
                line = raw.strip()
                where = f"page {page_no}, line {line_no}"
                if table.closing is not None:
                    # After the closing row only one-date rows (the instalment
                    # offer) may follow; a booked row or a second balance row
                    # means the overview did not end there.
                    if (
                        TXN_RE.match(line)
                        or TABLE_BALANCE_RE.match(line)
                        or AFTER_CLOSING_ROW_RE.search(line)
                    ):
                        raise ParseError(
                            0, f"a row after the overview's closing balance ({where})"
                        )
                    continue
                if line == TABLE_TITLE:
                    # Repeated on every page of the overview; a row's details
                    # may continue below it.
                    inside = True
                    continue
                if not inside and (
                    TXN_RE.match(line)
                    or TABLE_BALANCE_RE.match(line)
                    or COLUMN_HEADER_RE.match(line)
                ):
                    # Rows above the first title: the title is missing, and
                    # these rows would be skipped unnoticed.
                    raise ParseError(
                        0,
                        f"a transaction row outside the transaction overview ({where})",
                    )
                if not inside or not line:
                    continue
                if PAGE_FOOTER_RE.match(line):
                    break  # the rest of the page is the footer
                if COLUMN_HEADER_RE.match(line):
                    continue
                bal = TABLE_BALANCE_RE.match(line)
                if bal:
                    label, day, month, year, digits, minus = bal.groups()
                    entry = (
                        _german_date(day, month, year),
                        _amount(digits, minus == "-"),
                    )
                    if label.startswith("Alter"):
                        if table.opening is not None or table.rows:
                            raise ParseError(
                                0, f"unexpected opening balance row ({where})"
                            )
                        table.opening = entry
                        continue
                    if table.opening is None:
                        raise ParseError(
                            0,
                            "the transaction overview does not start with its opening "
                            f"balance row (Alter Saldo vom) ({where})",
                        )
                    table.closing = entry
                    current = None
                    continue
                if table.opening is None:
                    # The overview opens with its opening balance row; without
                    # it, rows of a page whose title was lost could be missed.
                    raise ParseError(
                        0,
                        "the transaction overview does not start with its opening "
                        f"balance row (Alter Saldo vom) ({where})",
                    )
                if CARD_SECTION_RE.match(line) or SUBSECTION_RE.match(line):
                    card_section = bool(CARD_SECTION_RE.match(line))
                    current = None
                    continue
                row = TXN_RE.match(line)
                if row:
                    user_date, book_date, description, digits, sign = row.groups()
                    current = _Row(
                        user_date, book_date, description, digits, sign, card_section
                    )
                    table.rows.append(current)
                    continue
                if ROW_LIKE_RE.search(line):
                    raise ParseError(
                        0, f"a transaction row could not be read ({where})"
                    )
                if current is None:
                    raise ParseError(
                        0, f"unexpected text in the transaction overview ({where})"
                    )
                current.details.append(line)
        if table.closing is not None:
            return table
        if not inside:
            raise ParseError(
                0, "no transaction overview (Umsatzübersicht) in the statement"
            )
        raise ParseError(
            0, "the transaction overview has no closing balance (Neuer Saldo am)"
        )

    @staticmethod
    def _line(row: _Row) -> StatementLine:
        description = row.description.strip()
        # Only rows of a card section have a card column, and all of them do;
        # elsewhere a trailing "Visa" or "Mastercard" is part of the text.
        card_match = CARD_RE.search(description) if row.card_section else None
        if row.card_section and card_match is None:
            raise ParseError(0, "a row in a card section has no card column")
        card = card_match.group(1) if card_match else None
        payee = description[: card_match.start()].strip() if card_match else description
        if card_match is None and re.search(r"[\d.,]$", payee):
            # "… 1. 024,50-": a space inside the amount column would leave part
            # of the amount in the description and read the rest as the amount.
            # In a card section the card column separates the two, so a payee
            # may end in a digit or punctuation there ("EXAMPLE SHOP 24").
            raise ParseError(0, "a transaction row's amount column could not be read")
        amount = _amount(row.digits, row.sign == "-")
        # NAME holds at most 32 characters; a longer description is cut there
        # and kept whole as the memo's first part.
        name = payee[:NAME_MAX].rstrip()
        parts = (
            ([payee] if name != payee else []) + ([card] if card else []) + row.details
        )
        memo = " | ".join(parts) or None
        if memo is not None and len(memo) > MEMO_MAX:
            raise ParseError(
                0,
                f"a transaction's details exceed the {MEMO_MAX} characters of an OFX memo",
            )

        line = StatementLine(date=_date(row.book_date), memo=memo, amount=amount)
        line.date_user = _date(row.user_date)
        line.payee = name
        line.trntype = _trntype(payee, card, amount)
        return line
