# Issue #126: one call per page against one call per document

The short text is in [`EVALUATION.md`](EVALUATION.md), section "One call per page or per document (issue #126)". This file holds the method, the rules, the result per document, the risks and the limits. The long first version (the full method as committed before the first request, and every number) is in the git history: `git show 73fa4f8:docs/EVALUATION-ISSUE-126.md`.

## Result

**The default stays one call per page.** One call per document is an experiment and it is off (`OmniSettings.scope` is `"page"`).

- **Safety, the most important result:** the document scope stored one wrong value at confidence 0.9 in each of its 3 runs. The page scope stored none.
- **Accuracy:** 76 of 105 right fields (72.4 %) with one call per page, 84 of 105 (80.0 %) with one call per document. That is a gain of 2.67 fields per run on 8 documents. The page scope alone moves by 3 fields between its runs (24 to 27), so the gain is inside the noise. It does not show that the document scope reads better.
- **Cost:** 41 % fewer requests gave 11 % less time and 7.5 % fewer tokens.
- **Rules:** rules 1, 3a and 3e of #20 are not met (table below).

## Method

- **Control:** the page scope, one model call per page (the reader of #18 to #125). **Candidate:** the document scope, one call with every page image of a document (`--omni scope=document`). Its answer holds one block per page, and the checks and the merge of the page scope read the blocks. Only the scope differs between the two.
- **The set MP1** (`data/mock/mp1/`, generator `scripts/mockdocs/mp1.py`, `--set mp1`, not in the kit): 8 mock documents, 19 pages, 6 text PDFs and 2 scans, 35 scored fields (33 present, 2 absent), 39 line items (35 on the text PDFs). The documents need the scope: a total on the last page, line items over a page break, a value on two pages, and lures (a subtotal carried forward, a cost estimate, a date of report).
- **Settings:** those of #18 for both scopes (prompt `v1`, 150 DPI, temperature 0.2, thinking off, `max_tokens` 2048), model `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning`.
- **Runs:** 2026-11-26, one invocation, 3 runs per scope in the order page, document, document, page, page, document. 129 requests (3 x 27 and 3 x 16); each one got status 200 at its first attempt and ended with `stop`. Before that, a pilot of 4 requests on two other documents.
- **Written in advance:** the rules below, and how they apply to MP1, were committed before the first request (commit `aa0820c`). They did not change after it.

## The rules of #20 and the result

The candidate replaces the control only when every rule is met. Means are over the 3 runs of a scope.

| Rule | Page scope | Document scope | Result |
|---|---|---|---|
| 1. At least 3 more right fields per run | 25, 27, 24 (mean 25.33) | 28, 28, 28 | **not met** (gain 2.67) |
| 2. Its lowest run is higher than the highest run of the control | 27 | 28 | met |
| 3a. No wrong amount, date or identifier | 16 in 3 runs | 12 in 3 runs, all at 0.5 (the wrong value at 0.9 is a name, so it is not in this rule) | **not met** |
| 3b. No more wrong values than the control | 8.67 | 7.00 | met |
| 3c. The reading group loses 1 right field per run at most | 23.67 | 26.00 | met |
| 3d. Classification loses 1 document per run at most | 8 of 8 | 8 of 8 | met |
| 3e. Every line item of the text PDFs is right (35 per run) | 23, 25, 25 | 28, 23, 29 | **not met** |
| 3f. No reader error, no call left without an answer | 0 | 0 | met |
| 3g. At most 1.5 times the seconds per document | 10.44 | 9.29 | met |
| 4. The gain stays above 0 when any one document is left out | | lowest gain 1.67 | met |

Neither scope stored a line item of the quote mp1-04, so 35 of 35 was out of reach for both. Rules 1 and 3a alone give the same decision.

## Per document

Right fields in each of the 3 runs of a scope, in the order of the runs.

| Document | Pages | Kind | Fields | Page scope | Document scope | Line items right, page scope | Line items right, document scope |
|---|---|---|---|---|---|---|---|
| mp1-01 repair invoice, carried forward | 3 | text | 5 | 4, 4, 4 | 5, 5, 5 | 5, 7, 7 of 12 | 10, 5, 11 of 12 |
| mp1-02 medical invoice, continued | 2 | text | 5 | 4, 4, 4 | 5, 5, 5 | 6, 6, 6 of 6 | 6, 6, 6 of 6 |
| mp1-03 cancellation confirmation | 3 | scan | 3 | 2, 3, 2 | 3, 3, 3 | 0, 0, 0 of 4 | 0, 0, 0 of 4 |
| mp1-04 repair quote with terms | 3 | text | 5 | 4, 4, 4 | 3, 3, 3 | 0, 0, 0 of 5 | 0, 0, 0 of 5 |
| mp1-05 repair invoice, service rows | 2 | text | 5 | 4, 5, 4 | 5, 5, 5 | 12, 12, 12 of 12 | 12, 12, 12 of 12 |
| mp1-06 medical report | 2 | scan | 4 | 2, 2, 2 | 1, 1, 1 | no line | no line |
| mp1-07 booking confirmation, no price | 2 | text | 4 | 4, 4, 3 | 4, 4, 4 | no line | no line |
| mp1-08 police report, two dates | 2 | text | 4 | 1, 1, 1 | 2, 2, 2 | no line | no line |
| Sum | 19 | | 35 | 25, 27, 24 | 28, 28, 28 | 23, 25, 25 of 39 | 28, 23, 29 of 39 |

The document scope is better on 6 documents and worse on 2. The three document runs stored the same value, page and confidence for all 35 fields: that is repeatability on the same 8 documents, not a measure on other documents.

## What the answers show

- **The wrong value at 0.9** is `customer_name` of mp1-08. Page 1 prints the name with a date of birth and page 2 prints the name alone. The page scope got two values, saw the conflict and stored 0.5. The document scope got the first form in both blocks, saw no conflict and stored 0.9, in 3 of 3 runs.
- **The gain has two possible causes, and this test cannot tell which one counts more.** The first cause is the merge of the page scope: it keeps the first value of a field, and MP1 prints lures on page 1. In 18 cases (a field in a run) a later page answer held the right value. The second cause is that the model sees all pages in the document scope and writes the final value itself.
- **Source page:** the stored page is the key page for 79 of 99 stored values (page scope) and 90 of 102 (document scope). On the two scans it is the other way: 16 of 21 against 12 of 21.
- **Line items** are scored by position. The scopes differ on mp1-01 only, where both stored "Brought forward" rows as line items. On mp1-04 the model returned an optional row with a unit price that the page does not print; one row that is not confirmed empties the list (D80 (6)).
- **Cost per run:** 27 against 16 requests (-40.7 %), 10.44 against 9.29 seconds per document (-11.1 %), 74,589 against 69,010 prompt and completion tokens (-7.5 %; prompt tokens alone 68,573 against 63,296, -7.7 %). The page images are most of every request, so the saving is not in proportion to the number of requests.

## Risks of the document scope

The scope is off, so nothing is fixed here. Each point must be solved or accepted before the scope can be a default.

1. **One call that fails, or is cut so that its JSON does not close, gives no field for every page.** (A cut answer that is whole JSON is read, with every field at 0.5.) In the page scope one failed call loses one page, and the reader then puts every field of the document at 0.5. In the document scope the result is a document with no field, and the reader has no mark for "not read". Since D85 the routing sends a claim to a handler when a document with a known type has no field, so this case no longer goes straight through. A document of the type `unknown` is not in that rule. No call failed in the 129 requests, so this experiment has no live evidence about it.
2. **A value copied into every page block hides a conflict between pages.** The model wrote most values into every block. In 6 fields the page scope saw a conflict that the document scope did not see: 5 times the copied value was right, and once it was the wrong value at 0.9 above.
3. **`MAX_TOKENS` is 2,048 for a document of up to 10 pages.** The largest answer used 1,421 tokens (69 %) for a document of two pages (mp1-05, 12 line items). A longer document can be cut. This was not tested.
4. **On a scan the page of a field is the claim of the model.** Nothing can check it without a text layer. The key page was stored for 12 of 21 scan values, against 16 of 21 in the page scope. Every scan value has 0.5 in both scopes.

## Limits

- 8 mock documents of 2 or 3 pages from one generator, in English, with lures for the weak points of both scopes. No photo. 3 runs per scope on one day, one model, one prompt.
- Each finding rests on 1 to 3 documents. The evaluation reads documents: it runs no claim, no routing and no payment.
- "Wrong" follows the answer key and the exact comparison of the harness: a name with a date of birth is wrong.
- The first value wins between pages (D80 (12)): a change of this merge is not part of #126.
- **After the runs, the label checks changed** (review of #125, pull request #128): "total" with another word after it is not taken as the total. On mp1-04 the lure "Total with options" no longer passes the check, and the right "Total of the quote" does not pass it either: the reader stores this right total at 0.5, so a person checks it. The tests of MP1 pin both. The numbers above do not change: this total was already at 0.5 in every run, because its list of line items was not complete. The 129 saved answers, read again offline through the merged code, give the same 210 field rows.

## How to reproduce

- **In git (CI, no key):** `tests/test_omni_document.py` (the requests and the parser; the request bytes of the page scope are pinned), `tests/test_omni_document_safety.py` (provenance and the risks above, with a stub of the model), `tests/test_mp1_dataset.py`, `tests/test_mp1_generator.py`, `tests/test_mp1_reader.py` (the set, its generator, and the set through the reader and the harness in both scopes).
- **A live measure:** `cd backend && uv run --env-file ../.env python -m app.docintel.evaluate --reader omni --runs 3 --set mp1 --omni scope=document` (without `--omni` for the page scope). The hosted model changes with time: new numbers will be close to these, not equal.
- **Not in git:** the runner of this experiment (the fixed order of the runs, a cap of requests, the replay), the code that computes the rules, the pilot documents and the 133 raw answers. They are on Nikola's machine in `backend/.dev-data/issue-126/`. The code of the runner is in the git history at commit `73fa4f8`.
