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
"""Synthetic statement text, one per statement layout.

Every value is invented: the holder, addresses, account, card, IBAN and
mandate numbers, merchants, dates (2031–2032) and amounts. Only the layout
(labels, line order, how pdfplumber lays out the columns) follows the real
statements. Each constant is a list of page texts as ``extract_text()``
returns them.
"""

# ── Layout 1: Barclays Bank Ireland PLC ────────────────────────────────────────
# "Kontoauszug vom …", "Barclays Kontonummer:", spaced footer. One card,
# a foreign-currency purchase, a refund, a duplicated purchase, a repayment
# by direct debit and an annual fee; the instalment-offer table after the
# overview repeats rows with one date only.

BARCLAYS_PAGES = [
    """\
Barclays Bank Ireland PLC Hamburg Branch Postfach 1 23
Max Mustermann
Musterstraße 1
12345 Musterstadt
Kunden Nr: 0000000001
Kontoauszug vom 21. Oktober 2031
Abrechnungszeitraum: 22.09.2031 - 21.10.2031 Alter Saldo: EUR 250,00 -
Barclays Kontonummer: 0000123456 Neuer Saldo: EUR 1.181,40 -
IBAN: DE00 1111 2222 3333 4444 55 Kreditrahmen: EUR 5.000,00
BIC: TESTDEHAXXX Example Verfügungsrahmen: EUR 3.818,60
Ihre Kreditkarte - einfach, schnell und sicher
Abbuchungsbetrag (EUR) 250,00 -
Seite 1 von 3
Barclays Bank Ireland PLC Hamburg Branch | Musterweg 2 | 12345 Hamburg | example.org""",
    """\
Umsatzübersicht
Beleg- Buchungs-/ Beschreibung Karte Betrag (EUR)
datum Valutadatum
Alter Saldo vom 21. September 2031 250,00-
Hauptkarte/n, Max Mustermann
23.09.2031 24.09.2031 EXAMPLE SHOP BERLIN DEU Mastercard 45,90-
25.09.2031 26.09.2031 EXAMPLE AIRLINE 1234567 USA Mastercard 1.024,50-
ORIGINAL UMSATZ USD 1.105,00
WECHSELKURS 1 EUR = 1,0786 USD
01.10.2031 02.10.2031 EXAMPLE SHOP BERLIN DEU Mastercard 12,00+
03.10.2031 04.10.2031 EXAMPLE CAFE MUSTERSTADT DEU Mastercard A 3,50-
03.10.2031 04.10.2031 EXAMPLE CAFE MUSTERSTADT DEU Mastercard A 3,50-
Sonstige Umsätze
10.10.2031 10.10.2031 Per Lastschrift dankend erhalten 250,00+
M000000000000001
DE00ZZZ00000000001
15.10.2031 15.10.2031 Jahresbeitrag Kreditkarte 116,00-
Neuer Saldo am 21. Oktober 2031 1.181,40-
Hauptkarte/n, Max Mustermann
Umsätze Mastercard Karten-Nr. 999999XXXXXX0001 EUR 1.065,40
Zinssätze
Allgemeine Umsätze
Belegdatum Beschreibung Betrag (EUR) Einrichtung
möglich bis
25.09.2031 EXAMPLE AIRLINE 1234567 USA 1.024,50- 25.11.2031
Seite 2 von 3
Barclays Bank Ireland PLC Hamburg Branch | Musterweg 2 | 12345 Hamburg | example.org""",
    """\
Reklamation
Prüfen Sie bitte Ihren Kontoauszug.
Seite 3 von 3
Barclays Bank Ireland PLC Hamburg Branch | Musterweg 2 | 12345 Hamburg | example.org""",
    "",
]

# ── Layout 2: BAWAG AG, still "Barclays Kreditkarte" ───────────────────────────
# The address block gains a line, so the period line moves into it; the
# account number line starts with a stray "-" from the next column; the
# footer's text layer has no spaces. The overview runs over a page break and
# has a second card (Visa) and a manual direct-debit credit.

BAWAG_FOOTER = "BAWAGAGNiederlassungDeutschland|Musterweg2|12345Hamburg|AmtsgerichtHamburgHRB000000"

BAWAG_BARCLAYS_PAGES = [
    f"""\
BAWAG AG Niederlassung Deutschland
Postfach 1 23
12345 Hamburg
BAWAG AG Niederlassung Deutschland | 12345 Hamburg
Erika Mustermann
Kunden Nr: 0000000002
Beispielweg 3
12345 Musterstadt
Kontoauszug zu Ihrer Barclays Kreditkarte vom 21. Januar 2032
Abrechnungszeitraum: 22.12.2031 - 21.01.2032 Alter Saldo: EUR 1.181,40 -
- Kontonummer: 0000123456 Neuer Saldo: EUR 75,25 -
IBAN: DE00 1111 2222 3333 4444 55 Kreditrahmen: EUR 5.000,00
BIC: TESTDEHAXXX Example Verfügungsrahmen: EUR 4.924,75
Seite 1 von 3
{BAWAG_FOOTER}""",
    f"""\
Umsatzübersicht
Beleg- Buchungs-/ Beschreibung Karte Betrag (EUR)
datum Valutadatum
Alter Saldo vom 21. Dezember 2031 1.181,40-
Hauptkarte/n, Erika Mustermann
28.12.2031 29.12.2031 EXAMPLE BOOKSTORE MUSTERSTADT DEU Mastercard 19,99-
02.01.2032 03.01.2032 EXAMPLE HOTEL 0000 AMSTERDAM NL Visa B A 120,00-
ORIGINAL UMSATZ EUR 120,00
Seite 2 von 3
{BAWAG_FOOTER}""",
    f"""\
Umsatzübersicht
Beleg- Buchungs-/ Beschreibung Karte Betrag (EUR)
datum Valutadatum
05.01.2032 06.01.2032 EXAMPLE MARKET MUSTERSTADT DEU Mastercard 66,66-
Sonstige Umsätze
12.01.2032 12.01.2032 Gutschrift Manuelle Lastschrift 1.312,80+
M000000000000002
DE00ZZZ00000000002
Neuer Saldo am 21. Januar 2032 75,25-
Hauptkarte/n, Erika Mustermann
Umsätze Visa Karten-Nr. 999999XXXXXX0002 EUR 120,00
Umsätze Mastercard Karten-Nr. 999999XXXXXX0001 EUR 86,65
Seite 3 von 3
{BAWAG_FOOTER}""",
    "",
]

# ── Layout 3: BAWAG AG, "easybank Kreditkarte" ─────────────────────────────────
# The account number line starts with "0,00" from the next column. A month
# with only the repayment: no card section, a single line whose date is not
# the period's start or end.

EASYBANK_PAGES = [
    f"""\
BAWAG AG Niederlassung Deutschland
Postfach 1 23
12345 Hamburg
BAWAG AG Niederlassung Deutschland | 12345 Hamburg
Max Mustermann
Kunden Nr: 0000000001
Musterstraße 1
12345 Musterstadt
Kontoauszug zu Ihrer easybank Kreditkarte vom 21. Mai 2032
Abrechnungszeitraum: 22.04.2032 - 21.05.2032 Alter Saldo: EUR 75,25 -
0,00 Kontonummer: 0000123456 Neuer Saldo: EUR 0,00
IBAN: DE00 1111 2222 3333 4444 55 Kreditrahmen: EUR 5.000,00
BIC: TESTDEHAXXX Example Verfügungsrahmen: EUR 5.000,00
Seite 1 von 2
{BAWAG_FOOTER}""",
    f"""\
Umsatzübersicht
Beleg- Buchungs-/ Beschreibung Karte Betrag (EUR)
datum Valutadatum
Alter Saldo vom 21. April 2032 75,25-
08.05.2032 08.05.2032 Per Lastschrift dankend erhalten 75,25+
M000000000000003
DE00ZZZ00000000003
Neuer Saldo am 21. Mai 2032 0,00
Zinssätze
Seite 2 von 2
{BAWAG_FOOTER}""",
    "",
]

LAYOUTS = {
    "barclays": BARCLAYS_PAGES,
    "bawag-barclays": BAWAG_BARCLAYS_PAGES,
    "bawag-easybank": EASYBANK_PAGES,
}
