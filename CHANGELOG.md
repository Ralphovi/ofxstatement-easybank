# Changelog

## [Unreleased]

## [0.1.0] - 2026-12-06

### Added
- Initial plugin: easybank (formerly Barclays) credit card statement PDFs to
  an OFX credit card statement (`CCSTMTRS`) with the issuer in the sign-on
  `<FI>`, for the Barclays Bank Ireland PLC and both BAWAG AG layouts.
- The card account is the statement's account number; opening and closing
  balance and the period come from the statement.
- Amounts with other than two decimals are refused, never rounded.
- `MEMO_FORMAT_VERSION` (currently 1): the payee/memo format is documented in
  the README, logged with the plugin version, and pinned by a golden test.
- A missing or conflicting identity, balance or date fails the conversion
  with the reason.
