# Handler field review (issue #28)

**State: a development candidate that waits for review.** The owner of the project has not approved it. The points under "Open questions" are proposals of this candidate, not decisions. It takes no number in `DECISIONS.md`.

## Purpose

A handler opens a claim in the Handler desk and sees each extracted field next to its source page. The handler confirms the value, or corrects it with a written reason. Every field is shown, not only the fields below 0.8: a wrong value can have a high confidence.

## How it works

```
confirm or correct ──> FieldReview (one more record on the claim)
                              │
     stored fields ───────────┴──> Claim.effective(): the values that count now
     (never changed)                      │
                    checks ──> score ──> routing ──> settlement proposal, reserve
```

- **The value of the reader never changes.** A review is a new record in `Claim.field_reviews`: number, field, action, value, reason, handler, time, and the field as the reader gave it (value, confidence, source). The list only grows.
- **`Claim.effective()`** gives a copy of the claim with the typed values on top. The checks, the routing and the settlement read this copy. It is never saved.
- **After each review** the deterministic checks, the score, the routing, the proposal and the reserve are made again. The review and all these results are saved in one write.
- **A review decides nothing.** It pays, approves and refuses nothing, and it writes nothing to the customer. A claim with a review never gets `straight_through`: a handler decides, with the authority limits and the second approval as before.
- **A page that is too old is refused.** Each review and each decision carries `seen`: the number of field reviews that the page showed. Another number gives HTTP 409. On a decision, no number counts as zero.
- **A typed value is named.** A signal or a proposal line that uses it says who typed it and what the model gave. The export of a paid claim holds `typed_by`, `reviewed_by` and `read_value`.
- **Earlier results stay.** When a new assessment replaces a fraud report or a concluded investigation, the review that caused it keeps the earlier one.

| Part | Where |
|---|---|
| The review, the validation, the new assessment | `backend/app/field_review.py` |
| `FieldReview`, `Claim.typed()`, `Claim.effective()` | `backend/app/models.py` |
| `GET` and `POST /claims/{id}/review` | `backend/app/main.py` |
| The check of `seen` on a decision | `backend/app/handler.py` |
| The new reason of the routing | `backend/app/fraud/routing.py` |
| The page | `frontend/src/FieldReview.tsx`, in the case page of `HandlerDesk.tsx` |

The `Reader` contract and `Source` do not change. A claim that was stored before loads with an empty list.

### Which values are accepted

Only a claim `in_review` can be reviewed. The schema of the document type checks the typed value. An amount is `3250.50` or `3'250.50`, a date is `YYYY-MM-DD`. A comma, a sign, an exponent or three decimals in an amount are refused, not guessed.

## Verified behaviour

Offline, in `local` mode, with mock data and the fixture reader. The tests are in `backend/tests/test_field_review.py`.

| Behaviour | Test |
|---|---|
| The value, the confidence and the source of the reader stay the same | `test_a_confirmation_and_a_correction_survive_a_restart` |
| Corrections are saved and stay after a restart; an earlier correction stays | the same, and `test_a_second_correction_keeps_the_first_one` |
| The checks and the routing run again | `test_a_correction_runs_the_checks_and_the_routing_again` |
| A decision from an older page is refused | `test_a_decision_from_a_page_older_than_a_review_is_refused` |
| A correction and an approval at the same time give one whole claim | `test_a_correction_and_an_approval_at_the_same_time_give_one_whole_claim` |
| A correction pays nothing, and the system never pays a reviewed claim alone | `test_a_corrected_amount_changes_the_proposal_and_pays_nothing`, `test_a_reviewed_claim_that_opens_again_is_never_paid_by_the_system` |
| Earlier reports and investigation cases stay | `test_an_earlier_report_and_an_earlier_case_stay_with_the_review_that_replaced_them` |
| A failure leaves no half saved review | `test_a_failure_leaves_no_half_saved_review` |

## Limits

- **`seen` counts field reviews only.** It is not a version of the claim: it does not see a new document, a note, an expert answer or a decision of another handler.
- **The "typed by" sentence depends on the check.** It is added when the check lists the source of the field in its evidence. This was not tested for every check and every field. It is text, not structured data.
- **Line items cannot be reviewed.** They win over a corrected invoice total. The page says so when the proposal then needs a person.
- **A signal of a model stays as it is.** A review does not run a model again.
- **The event is a second write.** If it fails, the claim is complete and correct, but the `field_review` event is missing.
- **The handlers are mock names with no login (D33).** `by` is a record, not a proof.
- **Not tested:** a document that is read again after a review; several browsers at the same time (only requests at the same time); the modes `nim` and `sandbox`; a live model; the CI on Linux.

## Open questions for the owner of the project

1. **Routing.** Is the new reason right: "A handler reviewed a field: a handler decides."?
2. **Two persons.** One handler can correct a field and then approve the same claim, inside the authority limit. Must a second handler approve?
3. **Stale pages.** Is the count of field reviews enough, or does the claim need a version for every change?
4. **Storage.** The reviews are a list in the JSON of the claim. Does this fit the next architecture of the platform?
5. **Size.** The candidate has about 1,500 added lines without this file. Is one pull request right, or two (backend, then page)?

The detection of duplicate documents (issue #30) is separate work. Nothing here depends on it.
