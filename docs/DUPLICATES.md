# Duplicate documents across claims (issue #30): offline prototype

**State: an offline prototype. It is not a fraud detection feature of the platform.** The application does not call the module. It adds no fraud signal, no points, no routing change, no storage and no screen. Issue #30 is not complete.

Code: `backend/app/checks/duplicates.py`. Tests: `backend/tests/test_duplicates.py`.

## What it does

`find_duplicates(items)` is a pure function. The caller gives one `Item` per document: the claim id, the document id, the bytes of the file, the document type and the stored fields (`ExtractedField`, not changed). The function compares every pair and returns a list of `Match`. It reads no Store and writes nothing.

A match says that two documents look the same. It does not say why. It is not evidence of an intent to deceive: the same police report can belong to two claims of one event. A match names a document of another claim, so it is never for the customer panel.

## The four kinds of match

| `level` | Rule | Known when |
|---|---|---|
| `exact` | The two files have the same bytes (SHA-256). An empty file never matches. | The file arrives |
| `potential` | The same invoice number and the same issuer (`repair_company` or `provider`), and an invoice date or a total that agrees. Each of these values has a confidence of `LOW_CONFIDENCE` (0.8) or more. No verified date differs. | After the extraction |
| `insufficient` | The same invoice number, but a value is missing, is below 0.8, or the verified dates differ. | After the extraction |
| `experimental` | Two documents of the type `damage_photo` have almost the same picture hash. Off by default: `experimental_photos=True` turns it on. | Not for use |

- An invoice match keeps the compared fields of both documents, with their confidence and source (`first_fields`, `second_fields`). `differs` names a verified date or total that is not the same: `("total",)` is the same invoice with another amount.
- The invoice number is compared with care. Only the case and the mark between its groups are ignored: `ZI-2026-0652` is `zi 2026/0652`, but `A-12` is not `A12`, and leading zeros stay.
- A value below 0.8 proves nothing and contradicts nothing. Two issuers that are both at 0.8 or more and that differ give no match.

## What was checked

All the evidence is offline: unit tests, synthetic cases, and a replay of saved answers of the Omni reader on the document kit. No live request was made for this work. The synthetic cases and the saved answers are not in the repository.

- 39 unit tests of the module.
- 25 synthetic cases, with the expected outcome written before the rules: 25 as expected. No pair of different invoices was `potential`.
- 6 saved reader runs on the kit, 35 documents each:
  - pairs of different documents: 0 of 3,504 reported;
  - the same invoice as two files (a text PDF and a scan or a photo): 24 pairs, all `insufficient`, none `potential`;
  - the same text PDF invoice read in two runs: 21 of 24 pairs `potential`, 3 not found.

## Limits

- A scan or a photo carries 0.5 on every field today (D80). So a photo of an invoice that is already in another claim gives `insufficient`, never `potential`.
- Two verified spellings of one issuer ("X AG" and "X AG, street, city") give no match.
- A number that the reader did not read is a miss. `A-12` against `A12` is a miss too: the number is not normalised more, on purpose.
- Receipts, reports, certificates and bookings have no rule. Only the same bytes find them.
- The photo method was measured on four mock photos, which are drawings. No real photo was measured. In the saved runs the reader gave these photos the type `unknown`, so the method compared nothing.
- The sources in the checks are placeholders: the tests build each source from the value itself. No real `Source` of a reader went through the module. The checks prove the level of a match. They do not prove that its evidence points to the right place on a page.
- The comparison is pair by pair: the time grows with the square of the number of documents.
- The module imports `LOW_CONFIDENCE` from `app.fraud.routing`. That module imports `app.checks.rules` and the workflows. If one of them imports this module at its top, the import is a circle. Before an integration, the limit must move to a module with no application import, or come as an argument.

## Not built: decisions of the base

- If `potential` becomes a fraud signal: its points and its place in the fraud report (D68).
- The claim context that makes `exact` more than a fact.
- The storage of the keys, and a lookup in place of the pair comparison. The file hash is fixed at upload. The invoice facts belong to one version of the extraction.
- The adapter from `Claim` and `Document` to `Item`, and what a handler sees.
