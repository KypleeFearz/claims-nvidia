# Duplicate documents across claims (issue #30): prototype and handler view

**State: not a fraud detection feature of the platform.** It adds no fraud signal, no points, no routing change and no storage. Issue #30 is not complete.

- **The prototype** is the pure function `find_duplicates` and its tests. It reads no Store and it has no caller of its own.
- **The integration** is one view for a handler (section "Information for a handler"). It is the only caller. It is off by default, it compares with a mock reference history, and it is a candidate for review.
- **Production** is not near. It needs the decisions of the base (last section), a real history with a lookup by key, and access control (D33). No real reader and no live model went through this code.

Code: `backend/app/checks/duplicates.py` and, for the view, `backend/app/checks/document_history.py`. Tests: `backend/tests/test_duplicates.py` and `backend/tests/test_document_history.py`.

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
- The issuer is compared with less care: the case, the marks and the spaces are ignored, so `Zanetti Impianti S.A.` is `ZANETTI IMPIANTI SA`. With this rule `AB C AG` is also `A BC AG`. When the two names are not written the same way, the reason shows both, each with its document. It says that the names agree. It does not say that the two companies are the same: a person judges.
- A value below 0.8 proves nothing and contradicts nothing. Two issuers that are both at 0.8 or more and that differ give no match.

## Information for a handler (integration candidate, off by default)

`CLAIMS_DUPLICATES=on` turns it on. With the default, the endpoint answers `off`, the handler desk shows nothing more, and it does not ask again for the next case.

- **What.** `GET /claims/{id}/duplicates` compares the documents of one claim with a mock reference history, `data/mock/document_history.json`. The handler desk shows the answer on the case page, section "Documents seen in earlier claims": the kind of match, the reason, the compared fields of both documents with confidence and source, what differs and what is uncertain.
- **When.** The view is made when a handler opens the case, from the stored file and the stored fields of each document. Nothing is stored on the claim: no signal, no event, no field. So the score, the outcome, the settlement and the payment are the same with the flag on and off, and the view never shows an old result.
- **Against what.** Only the reference file, as `history.json` for R006 to R010 (D68). The claims made in the demo are never added, and no document of the demo kit is in the file: a kit story shows no match. Each comparison is one pair: a document of this claim, then an earlier document. The reason calls them "this document" and "the earlier document". Two documents of the same claim are never compared with each other, and two earlier documents are not either.
- **How complete the check is.** The status is one of three, and none of them says "no duplicate":
  - `unavailable`: no comparison ran. The reference cannot be read, or it is empty.
  - `partial`: the comparison ran, but a comparison that applies did not. The causes: the stored file of a document cannot be read (no file comparison for it); an invoice, or a document of an unknown type, has no invoice number (no invoice comparison for it); an earlier document has no file and no invoice number (nothing can be compared with it). The view names each cause, on the document or at the top. A finding of a comparison that ran stays.
  - `checked`: every comparison that applies ran.
  - Not a cause of `partial`: a photo, a report or a receipt carries no invoice number, so nothing is missing. An earlier invoice with no file is compared by its fields, and a missing file does not stop that comparison.
- **Never for the customer.** A match names a document of another claim. The customer view, the agent tools, the messages and the events do not get it. The handler desk is the only page that asks for it. That is a choice of the page, not a protection: the application has no access control (D33), so the server does not check who asks. With the flag on, any caller who knows a claim id gets the answer: the id of the earlier claim, the name of its file and the compared fields of its document. **Do not turn the flag on in a deployment that the public can reach before an access control design is agreed.** Production needs a handler role on it, a record of who looked, and a rule for what a handler can see of the claim of another customer.
- **Photo similarity** stays off: the view never asks for it.

## What was checked

All the evidence is offline: unit tests, synthetic cases, and a replay of saved answers of the Omni reader on the document kit. No live request was made for this work. The synthetic cases and the saved answers are not in the repository.

- 40 unit tests of the module.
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
- When a document has two fields with the same name, the first one counts, as in `checks/rules.py`. The readers of today do not give two: the Omni reader keeps one field for each name, and it lowers the confidence to 0.5 when two pages disagree, so such a value gives `insufficient` at most. The mock answers have one field for each name. The stored model (`Document.fields`, a list) does not forbid two. A new reader that gives two must be checked against this rule first.
- The comparison is pair by pair: the time grows with the square of the number of documents. The view compares each document of the claim with each earlier document and makes the file hash again for each pair. That is right for a few mock documents, not for a real history.
- The module imports `LOW_CONFIDENCE` from `app.fraud.routing`. That module imports `app.checks.rules` and the workflows. So none of them can import `duplicates.py` or `document_history.py` at its top: the import would be a circle. A test guards this. A fraud signal that uses this module needs the limit in a module with no application import first, or as an argument.

## Not built: decisions of the base

- If `potential` becomes a fraud signal: its points and its place in the fraud report (D68).
- The claim context that makes `exact` more than a fact.
- The storage of the keys, and a lookup in place of the pair comparison. The file hash is fixed at upload. The invoice facts belong to one version of the extraction.
- A match in the queue of the handler desk, and a way for a handler to record what he decided about it.
