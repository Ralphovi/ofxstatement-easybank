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
"""End to end: a synthetic PDF per layout through ``ofxstatement convert``."""

from __future__ import annotations

import re

import pytest
from fixtures import LAYOUTS
from ofxstatement import tool
from pdfgen import write_pdf


def convert(tmp_path, layout: str, name: str) -> bytes:
    pdf = tmp_path / f"{layout}.pdf"
    write_pdf(str(pdf), LAYOUTS[layout])
    out = tmp_path / name
    no_config = tmp_path / "no-config.ini"  # absent: no configuration mode
    argv = ["convert", "-c", str(no_config), "-t", "easybank", "--exact-amounts"]
    assert tool.run([*argv, str(pdf), str(out)]) == 0
    return out.read_bytes()


@pytest.mark.parametrize("layout", LAYOUTS)
def test_pdf_converts_byte_identically(tmp_path, monkeypatch, layout):
    # SOURCE_DATE_EPOCH fixes DTSERVER (ofxstatement >= 0.9.4); without it
    # DTSERVER is the conversion time.
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1956528000")
    first = convert(tmp_path, layout, "first.ofx")
    second = convert(tmp_path, layout, "second.ofx")
    assert first == second
    text = first.decode("utf-8")
    assert "<DTSERVER>20320101000000</DTSERVER>" in text
    assert "<FI><ORG>easybank</ORG><FID>easybank</FID></FI>" in text
    assert "<CCACCTFROM><ACCTID>0000123456</ACCTID></CCACCTFROM>" in text
    assert re.search(r"<LEDGERBAL><BALAMT>-?\d+\.\d\d</BALAMT>", text)


def test_pdf_serialises_the_pinned_lines(tmp_path, monkeypatch):
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1956528000")
    text = convert(tmp_path, "barclays", "out.ofx").decode("utf-8")
    assert (
        "<STMTTRN><TRNTYPE>POS</TRNTYPE><DTPOSTED>20310926</DTPOSTED>"
        "<DTUSER>20310925</DTUSER><TRNAMT>-1024.50</TRNAMT><FITID>2d28aa39ca726bed</FITID>"
        "<NAME>EXAMPLE AIRLINE 1234567 USA</NAME>"
        "<MEMO>Mastercard | ORIGINAL UMSATZ USD 1.105,00 | WECHSELKURS 1 EUR = 1,0786 USD</MEMO>"
        "</STMTTRN>"
    ) in text
    assert (
        "<BANKTRANLIST><DTSTART>20310922</DTSTART><DTEND>20311021</DTEND>" in text
        and "<LEDGERBAL><BALAMT>-1181.40</BALAMT><DTASOF>20311021000000</DTASOF>"
        in text
    )


def test_scanned_pdf_is_refused(tmp_path, caplog):
    pdf = tmp_path / "scan.pdf"
    write_pdf(str(pdf), ["", ""])
    no_config = tmp_path / "no-config.ini"
    argv = ["convert", "-c", str(no_config), "-t", "easybank"]
    assert tool.run([*argv, str(pdf), str(tmp_path / "out.ofx")]) == 2
    assert "no text layer" in caplog.text
