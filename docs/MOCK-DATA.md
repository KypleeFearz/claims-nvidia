# Mock data

All data is invented. No real person, no real policy. The documents must look real: letterheads, tables, stamps, and some as scans or phone photos.

## Customers and policies

| Customer | Policy | Line | Period | Limit | Deductible | Customer share | Covered causes |
|---|---|---|---|---|---|---|---|
| C-1001 Anna Keller | TRV-2026-0417 | Travel | 2026-01-01 to 2026-12-31 | CHF 5,000 | 0 | 0 | illness, luggage, cancellation |
| C-1001 Anna Keller | HH-2025-1182 | Household | 2025-03-01 to 2027-02-28 | CHF 20,000 | CHF 200 | 0 | water, fire, theft, breakage |
| C-1002 Marco Bianchi | HH-2024-0933 | Household | 2024-06-01 to 2027-05-31 | CHF 15,000 | CHF 200 | 0 | water, fire, theft, breakage |
| C-1002 Marco Bianchi | TRV-2026-0721 | Travel | 2026-02-01 to 2027-01-31 | CHF 5,000 | CHF 100 | 0 | illness, cancellation |
| C-1003 Lukas Meier | ACC-2026-2210 | Accident | 2026-10-20 to 2027-10-19 | CHF 4,500 | 0 | 10% | accident |
| C-1003 Lukas Meier | HH-2026-0102 | Household | 2026-01-15 to 2027-01-14 | CHF 10,000 | CHF 500 | 0 | water, fire, theft (not breakage) |
| C-1004 Elena Rossi | TRV-2026-0850 | Travel | 2026-03-01 to 2027-02-28 | CHF 5,000 | 0 | 0 | illness, luggage, cancellation |

The terms (issue #86) are in `data/mock/policies.json`. `data/mock/policy_wordings.json` holds the mock general conditions of each line: the articles that a line of a settlement proposal names. They are invented, as all the rest.

## History and links (issue #90)

`data/mock/history.json`, written by hand, all invented. The accounts (`MOCK-ACCT-…`) and the phones (`+41 00 000 …`) have formats that cannot be real.

- **Persons**: the four customers and two persons who are not customers of the demo (Reto Vogel, Sandra Hug). Each has a payout account, a phone and an address.
- **Earlier claims**: one paid claim for Anna, Marco and Lukas (no signal). Two claims closed as fraud for Reto Vogel and one for Sandra Hug. Two of them name the provider "Sanitaer Blitz GmbH".
- **The link**: Elena Rossi has the payout account and the phone of Reto Vogel. Her documents are clean; her claim goes to `investigation` because of R008 (40) and R009 (20).

The signals R006 to R010 read this file (`docs/FRAUD.md`). The claims made in the demo do not count as history.

## The settlement of each kit story

Calculated by hand, in `data/mock/settlements.json`. `backend/tests/test_settlement.py` plays every story and compares to the cent. Rules: `docs/WORKFLOWS.md`, "Settlement".

| Story | Calculation | To pay | A person decides |
|---|---|---|---|
| `claim-1-travel`, CHF 1,500 | 1,840 − 340 | CHF 1,500.00 | no |
| `claim-2-property`, CHF 3,200 | 3,200 − 200 deductible | CHF 3,000.00 | no (the review comes from the amount) |
| `claim-3-health`, CHF 4,450 | the lines give 1,450, not 4,450; − 10% | CHF 1,305.00 | yes |
| `kit-anna-luggage`, CHF 787 | 389 + 398 | CHF 787.00 | no |
| `kit-anna-theft`, CHF 2,640 | 2,640 − 200 deductible | CHF 2,440.00 | no |
| `kit-marco-travel`, CHF 2,300 | 3,200 − 900; − 100 deductible | CHF 2,200.00 | no |
| `kit-marco-travel`, CHF 3,200 | the documents give 2,300; − 100 deductible | CHF 2,200.00 | yes |
| `kit-marco-bathroom`, CHF 4,740 | the lines give 1,740, not 4,740; − 200 deductible | CHF 1,540.00 | yes |
| `kit-lukas-clean`, CHF 840 | 840 − 10% | CHF 756.00 | no |
| `kit-lukas-household`, CHF 1,260 | breakage is not covered by this policy | CHF 0.00 | yes |
| `kit-elena-travel`, CHF 1,750 | 2,150 − 400 | CHF 1,750.00 | no (the investigation comes from the links) |

## The three demo claim files

### 1. Travel, clean → `straight_through`

Anna Keller, policy TRV-2026-0417. Trip cancelled because of illness. Incident 2026-08-03. Claimed CHF 1,500.

- Booking confirmation: reference, departure 2026-08-10, trip price CHF 1,840.
- Cancellation confirmation: cancelled 2026-08-04, refund CHF 340.
- Medical certificate: Anna Keller, unfit to travel from 2026-08-03.

Expected: all fields right, no signal, score 0.

### 2. Property, review → `handler_review`

Marco Bianchi, policy HH-2024-0933. Water damage in the kitchen. Incident 2026-09-14. Claimed CHF 3,200.

- Repair invoice: 4 line items, total CHF 3,200, dated 2026-09-22.
- Two damage photos.

Expected: no fraud signal. The amount is above the limit of CHF 2,000, so a handler reviews.

### 3. Health, fraud → `investigation`

Lukas Meier, policy ACC-2026-2210. Sprained ankle. Incident 2026-10-25. Claimed CHF 4,450.

- Medical invoice: patient "Jonas Meier", dated 2026-10-18, line items add up to CHF 1,450, total shows CHF 4,450. PDF last written by an editing tool, modified on 2026-11-02.
- Medical report: Lukas Meier, sprained ankle on 2026-10-25. Clean.

Expected signals: R003, R004, R005, T001, T002, T003, C001. Score above 60. Fraud report with every signal.

## The document kit (D14, issue #23)

The three claim files above and seven more scenarios: 26 documents in 10 folders of `data/mock/`, and 9 hard versions in `data/mock/hard/`. `data/mock/index.json` is the source of this table (the generator writes it). A visitor picks an account, types the story of a row, uploads its documents and types "done". `backend/tests/test_document_kit.py` plays every row in `local` mode and checks the exact signals and outcome.

| Folder | Account, policy | Story to type | Docs | Signals | Outcome |
|---|---|---|---|---|---|
| `claim-1-travel` | Anna, TRV-2026-0417 | My trip was cancelled because I was ill. It began on 3 August 2026 and I claim CHF 1,500. | 3 | none | `straight_through` |
| `claim-2-property` | Marco, HH-2024-0933 | Water damage in the kitchen on 14 September 2026. I claim CHF 3,200. | 3 | none | `handler_review` |
| `claim-3-health` | Lukas, ACC-2026-2210 | I sprained my ankle in an accident on 25 October 2026. I claim CHF 4,450. | 2 | C001, R003, R004, R005, T001, T002, T003 | `investigation` |
| `kit-anna-luggage` | Anna, TRV-2026-0417 | My luggage was lost on arrival in Porto on 14 May 2026. I claim CHF 787. | 4 | none | `straight_through` |
| `kit-anna-theft` | Anna, HH-2025-1182 | Burglary at my flat on 9 October 2026: the front door was forced. I claim CHF 2,640. | 5 | none | `handler_review` |
| `kit-marco-travel` | Marco, TRV-2026-0721 | I had to cancel my trip to Sicily on 12 July 2026 because of a family emergency. I claim CHF 2,300. | 2 | none | `straight_through` |
| `kit-marco-travel` | same | The same story, but I claim CHF 3,200 (the full trip price, not price minus refund of CHF 900). | | C003 | `handler_review` |
| `kit-elena-travel` | Elena, TRV-2026-0850 | I had to cancel my trip to Lisbon on 2 June 2026 because of a family emergency. I claim CHF 1,750. | 2 | R008, R009 (clean documents: the links) | `investigation` |
| `kit-marco-bathroom` | Marco, HH-2024-0933 | A leaking pipe flooded my bathroom on 3 November 2026. I claim CHF 4,740. | 2 | T001, T002, T003 | `investigation` |
| `kit-lukas-clean` | Lukas, ACC-2026-2210 | I fell off my bike on 6 November 2026 and hurt my wrist. I claim CHF 840. | 2 | none | `straight_through` |
| `kit-lukas-household` | Lukas, HH-2026-0102 | A football broke the living-room window on 14 September 2026. I claim CHF 1,260. | 1 | R001 (no photo) | `handler_review` |

The luggage report is a new document type, `luggage_report`: the airline report of a lost bag. It counts for the "cancellation confirmation or receipt" requirement of a travel claim with the cause `luggage`, and only then. `kit-marco-bathroom` is the invoice of claim 2 made again with a printed total (CHF 4,740) above its lines (CHF 1,740), saved by an editing tool two days after its creation: 60 points, the lowest score of an `investigation`.

**Hard versions** (`hard/`, for the reader, not for a claim story): the same content in other bytes. Six scans (150 DPI, grey, turned 1 to 2 degrees, noise and blur, a one-page PDF that holds only the image: no text layer) of `claim-2-property/repair-invoice`, `kit-lukas-clean/medical-invoice`, `claim-1-travel/booking-confirmation`, `claim-1-travel/medical-certificate`, `kit-anna-theft/police-report`, `kit-anna-luggage/receipt-jacket-shoes`. Three phone photos (a page on a wooden table, tilted, unevenly lit, JPEG) of the repair invoice, the receipt and the luggage report. Each has an `expected.json` with the fields of its source plus `variant` (`scan` or `photo`) and `source_document`. A scan loses the PDF metadata, so T001 and T002 cannot fire on it: that is the case for the reader, not for the checks.

**Difficult versions for issue #22** (`p1/`, for the reader, not part of the kit): three documents that keep the answer key of their source. A dark phone photo of `kit-lukas-clean/medical-invoice`, a scan of `kit-anna-theft/repair-quote` with a "RECEIVED" stamp over the total, and a scan of three pages of a repair invoice with a table of 12 lines. A person can read every value. `manifest.json` names the difficulty and the source of each document.

The damage photos stay drawings (D35): a kitchen floor (two), a forced door, a bathroom floor.

## Test set

Each document has an `expected.json`: the fields a handler would type. `index.json` has the signals and the outcome of each story. The evaluation compares the pipeline output with these files. To add a scenario, read the header of `scripts/mockdocs/kit.py`.
