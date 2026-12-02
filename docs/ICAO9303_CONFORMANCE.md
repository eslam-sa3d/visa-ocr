# ICAO Doc 9303 conformance

The service reads and checks machine readable zones as ICAO Doc 9303 (eighth edition, 2021) defines them. Every rule below
is enforced in code and proven by a test; `tests/test_icao9303.py` runs on every commit in CI. Each result also carries the
check: `mrz.icao9303` says whether the zone as read conforms, and lists the rule, the Part and the reason for each issue.
A zone that breaks a rule is sent to review with the flag `icao9303_nonconformant`.

## Rules checked

| Doc 9303 | Rule | Code | Test |
|---|---|---|---|
| Part 3, 4.3 | Characters A to Z, 0 to 9 and the filler `<` only | `app/mrz.py` `parse_mrz`, `app/icao9303.py` | `test_character_set_line_count_and_length` |
| Part 3, 4.9 | Check digit: weights 7, 3, 1 repeated; A = 10 ... Z = 35; `<` = 0; sum modulo 10 | `app/mrz.py` `check_digit` | `test_check_digit_rule_weights_7_3_1_letters_10_to_35_filler_0` (with the Doc 9303 worked example) |
| Part 4 | TD3 passport: 2 lines of 44; check digits on document number, birth date, expiry, personal number, and the composite over positions 1-10, 14-20 and 22-43 of line 2 | `_parse_td3` | `test_specimen_parses_...[TD3]`, `test_each_format_checks_...`, `test_composite_check_digit_...[TD3]` |
| Part 5 | TD1 card: 3 lines of 30; composite over line 1 positions 6-30 and line 2 positions 1-7, 9-15 and 19-29 | `_parse_td1` | `...[TD1]` tests |
| Part 5, Part 6 | Document number longer than 9 characters: `<` in the check position, the number continues in the optional data, then its check digit | `_overflow` | `test_long_document_number_td1`, `test_long_document_number_td2` |
| Part 6 | TD2 card: 2 lines of 36; composite over positions 1-10, 14-20 and 22-35 of line 2 | `_parse_td2` | `...[TD2]` tests |
| Part 7 | MRV-A (2 x 44) and MRV-B (2 x 36) visas: check digits on number, birth and expiry; no composite | `_parse_mrva`, `_parse_mrvb` | `...[MRVA]`, `...[MRVB]`, `test_each_format_checks_...` |
| Parts 4 to 7 | Document code: P for passports, V for visas, A, C or I for cards; the second character of a card's code may be a digit (US Green Card `C1`) | `icao9303.check`, `_fix_doc_code` | `test_document_code_letter_per_format` |
| Part 3, 5 | Issuing state and nationality: ISO 3166-1 alpha-3, plus the codes Doc 9303 adds (D for Germany, GBD to GBS, UNO, UNA, UNK, XXA, XXB, XXC, XXX, EUE and the codes for international organisations such as XPO and XOM) | `app/countries.py`, `icao9303.check` | `test_state_codes_are_iso_3166_or_icao_codes` |
| Part 3 | Sex: M, F, X or `<` | `app/validation.py`, `icao9303.check` | `test_sex_values` |
| Part 3 | Dates YYMMDD; an unknown day or month of birth written `<<` is allowed (reported, not refused); a day without a month is not | `icao9303._date_ok` | `test_unknown_day_or_month_of_birth_is_allowed_and_reported` |
| Part 3 | Dates carry no century: birth dates later than this year are taken as 19xx, expiry as 20xx, and an expiry more than 20 years ahead goes to review (it may be 19xx) | `app/mrz.py` `_parse_date`, `app/validation.py` | `tests/test_security_audit_3.py::test_expiry_more_than_twenty_years_ahead_goes_to_review` |
| Part 3, 6 | Names: primary identifier first, `<<` before the secondary identifier, single `<` between name parts; a name that fills the field may be truncated (reported) | `app/mrz.py` `_split_names`, `icao9303._name_issues` | `test_names_primary_identifier_separator_and_truncation` |
| Part 3 | Optional data of all fillers: its check digit may be `<` or 0 | `app/mrz.py` `_verify(allow_empty=True)` | `test_specimen_parses_...[TD3]` |

All five Doc 9303 specimen zones (holder ANNA MARIA ERIKSSON of Utopia) parse with every check digit passing and conform
with no issue.

## Not covered, and why

| Doc 9303 | Topic | Why |
|---|---|---|
| Parts 9 to 12 | Contactless chip (LDS, BAC/PACE, passive and active authentication, PKI) | The portal receives photos of documents; no chip can be read from a photo |
| Part 3, 6 | Transliteration of national characters into the MRZ | The MRZ is read as printed; the printed national-script name is read separately and compared roughly (`printed`, `name_differs_from_visual_zone`) |
| Part 4 | Visual inspection zone layout (zones I to VII) | Fields outside the MRZ are read by their labels, not by zone position (`app/passport_viz.py`) |
| Part 3 | Physical print quality (OCR-B size, position of the zone on the page) | A property of the document's printing, not of a photo of it; poor photos are caught by the image-quality checks |
