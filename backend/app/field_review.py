"""The review of an extracted field by a handler (issue #28).

A handler confirms the value that the reader gave, or corrects it. A review is one
more record in `claim.field_reviews`. The field of the reader is never changed:
`Claim.effective()` gives the claim with the reviewed values on top.

After a review the checks, the routing rules and the settlement proposal run again
on the effective claim. Their result, the reserve and the review are saved in one
write: a failure leaves the old claim or the new one, never a part. This is not the
tool `assess_and_route`: nothing here pays, approves, refuses or writes to the
customer.

- Only a claim `in_review` can be reviewed. A claim that waits for a second approval
  goes back to review first, so an approval never stands on older values.
- A claim with a review never gets `straight_through` (`fraud/routing.py`).
- The status changes in one case: the outcome becomes `investigation`. The claim then
  goes to `in_investigation` with its report and its plan, as after the first routing.
- A signal that these checks did not give (a model check, later) is kept as it is.
- A value that a handler typed is named as typed in each signal and proposal line
  that used it (`attribute`). The source of the reader stays the source of the reader.
- A fraud report or a concluded case that the new assessment replaces stays on the
  review that replaced it (`earlier_report`, `earlier_case`). The report on the claim
  is always the one of the last assessment.

The handlers are two mock names with no login (D33): `by` is the name in the
request. It is a record, not a proof of who sent it.
"""

import json
import re
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal, get_args

from pydantic import BaseModel, ValidationError

from app.checks.consistency import check_consistency
from app.checks.history import check_history
from app.checks.rules import run_rules
from app.checks.tampering import check_tampering
from app.docintel.schemas import SCHEMAS
from app.fraud.report import write_report
from app.fraud.routing import LOW_CONFIDENCE, route, score
from app.handler import HANDLERS
from app.investigation import NotAllowed, plan
from app.models import (
    Claim,
    ClaimStatus,
    Document,
    DocumentType,
    FieldReview,
    Investigation,
    Outcome,
    Proposal,
    Signal,
)
from app.settlement import propose
from app.store import Store
from app.workflows import WORKFLOWS

WHY_NOT = {
    ClaimStatus.open: "the claim is still in the chat with the customer",
    ClaimStatus.waiting_customer: "the claim waits for the customer",
    ClaimStatus.in_investigation: "the claim is in investigation: "
    "the investigator concludes first",
    ClaimStatus.waiting_approval: "the claim waits for a second handler: "
    "return it to review first",
}
DECIDED = "the claim is decided: its fields cannot change"
MAX_AMOUNT = 10_000_000  # CHF, as the amounts of the other handler requests
# 3250.50 or 3'250.50, with the digits 0 to 9. A comma, a sign, an exponent or three
# decimals can mean two amounts: they are refused, not guessed.
AMOUNT = re.compile(r"(\d{1,3}(['’]\d{3})+|\d+)(\.\d{1,2})?", re.ASCII)


class BadReview(ValueError):
    """The request of the handler is wrong (HTTP 422)."""


class Unknown(Exception):
    """No such claim, document or field (HTTP 404)."""


class ReviewView(BaseModel):
    """What the case page needs next to the claim itself."""

    editable: bool
    why_not: str
    # the fields that still need a person: low reader confidence and no review yet
    open: list[dict[str, str]]


def why_not(claim: Claim) -> str:
    if claim.status == ClaimStatus.in_review:
        return ""
    return WHY_NOT.get(claim.status, DECIDED)


def view(claim: Claim) -> ReviewView:
    reviewed = {(r.document_id, r.field) for r in claim.field_reviews}
    open_ = [
        {"document_id": d.id, "field": f.name}
        for d in claim.documents
        for f in d.fields
        if f.confidence < LOW_CONFIDENCE and (d.id, f.name) not in reviewed
    ]
    why = why_not(claim)
    return ReviewView(editable=not why, why_not=why, open=open_)


def _typed(doc: Document, name: str, text: str) -> Any:
    """The typed text as a value of this field. The schema of the document type
    (`docintel/schemas.py`) says what the field is and checks it: a finite number, a
    real date, text that is not empty."""
    try:
        schema = SCHEMAS[DocumentType(doc.document_type)]
        kinds = get_args(schema.model_fields[name].annotation)
    except (ValueError, KeyError):
        raise BadReview(
            "this field is not in the schema: confirm it, or ask for a new read"
        ) from None
    raw: Any = text.strip()
    if float in kinds:
        if not AMOUNT.fullmatch(raw):
            raise BadReview("type an amount as 3250.50 or 3'250.50")
        raw = float(re.sub("['’]", "", raw))
        if raw > MAX_AMOUNT:
            raise BadReview(f"the amount is above CHF {MAX_AMOUNT:,}")
    blank: dict[str, Any] = dict.fromkeys(schema.model_fields)
    if "line_items" in blank:
        blank["line_items"] = []
    try:
        value = getattr(
            schema.model_validate_json(json.dumps(blank | {name: raw})), name
        )
    except ValidationError:
        raise BadReview(
            "type a date as YYYY-MM-DD" if date in kinds else "type a value"
        ) from None
    return value.isoformat() if isinstance(value, date) else value


def _signals(claim: Claim, uploads: Path) -> list[Signal]:
    """The four deterministic checks, in the order of the pipeline tools."""
    workflow = WORKFLOWS.get(claim.type or "")
    return [
        *run_rules(claim, workflow),
        *check_history(claim),
        *check_tampering(claim, uploads),
        *check_consistency(claim, workflow),
    ]


def attribute(claim: Claim, signals: list[Signal], proposal: Proposal | None) -> None:
    """Names, in each signal and each proposal line, the values in it that a handler
    typed. A check lists the source of each field that it used; for a typed value
    that source is where the reader read another value, so the text says so. To call
    it again changes nothing."""

    def said(v: Any) -> str:
        return f"{v:,.2f}" if isinstance(v, float) else str(v)

    for r in claim.typed().values():
        note = (
            f"{r.field} {said(r.value)}: typed by {r.by} (field review {r.number}), "
            f"not read by the model, which gave {said(r.read.value)}."
        )
        for s in signals:
            if r.read.source in s.evidence and note not in s.detail:
                s.detail = f"{s.detail} {note}"
        for line in proposal.lines if proposal else []:
            if r.read.source in line.sources and note not in line.typed:
                line.typed = f"{line.typed} {note}".strip()


def review_field(
    store: Store,
    uploads: Path,
    claim_id: str,
    *,
    document_id: str,
    field: str,
    action: Literal["confirm", "correct"],
    by: str,
    value: str | None,
    reason: str,
    seen: int,
) -> Claim:
    """One review of one field. `seen` is the number of reviews that the claim had
    when the handler looked at it. `Unknown`: no such claim, document or field.
    `BadReview`: the request is wrong. `NotAllowed`: the status does not allow a
    review, or the claim has a review that the handler did not see."""
    if any(c < " " or c == "\x7f" for c in (value or "") + reason):
        raise BadReview("the text has a control character")
    reason = reason.strip()
    if by not in HANDLERS:
        raise BadReview("unknown handler")
    with store.lock:  # read, check and write as one step
        claim = store.get_claim(claim_id)
        if claim is None:
            raise Unknown("unknown claim")
        doc = next((d for d in claim.documents if d.id == document_id), None)
        read = next((f for f in doc.fields if f.name == field), None) if doc else None
        if doc is None or read is None:
            raise Unknown("unknown document or field")
        if why := why_not(claim):
            raise NotAllowed(why)
        if seen != len(claim.field_reviews):
            raise NotAllowed("the claim has a newer review: load it again")
        before = claim.effective()
        current = next(
            f.value for d in before.documents if d.id == doc.id for f in d.fields
            if f.name == field
        )  # fmt: skip
        new = current
        if action == "correct":
            if not reason:
                raise BadReview("a correction needs a written reason")
            new = _typed(doc, field, value or "")
            if new == current:
                raise BadReview("this is the value in force: confirm it")
        review = FieldReview(
            number=seen + 1,
            document_id=doc.id,
            field=field,
            action=action,
            value=new,
            reason=reason,
            by=by,
            time=datetime.now(UTC),
            read=read,
        )
        claim.field_reviews.append(review)
        after = claim.effective()

        ours = {s.code for s in _signals(before, uploads)}
        found = _signals(after, uploads)
        ours |= {s.code for s in found}
        signals = [*found, *(s for s in claim.signals if s.code not in ours)]
        total = score(signals)
        outcome, reasons = route(after, signals, WORKFLOWS.get(claim.type or ""))
        proposal = propose(after)
        attribute(claim, found, proposal)
        payable = proposal.payable if proposal else None
        reserve = payable if payable is not None else claim.claimed_amount
        investigate = (
            outcome == Outcome.investigation
        )  # non-negotiable 4: with a report
        report = write_report(after, signals, outcome, total) if investigate else None
        if claim.fraud_report is not None and claim.fraud_report != report:
            review.earlier_report = claim.fraud_report
        fields: dict[str, Any] = {
            "signals": [s.model_dump(mode="json") for s in signals],
            "score": total,
            "outcome": outcome.value,
            "outcome_reasons": reasons,
            "proposal": proposal.model_dump(mode="json") if proposal else None,
            "fraud_report": report.model_dump(mode="json") if report else None,
            # the reserve follows the proposal, as after the first routing (#94)
            "reserve": round(max(reserve or 0.0, 0.0), 2),
        }
        # the routing gives investigation and did not before: the claim goes there,
        # with a plan (#92). As in `open_case`: a case that is open stays
        to_investigation = investigate and outcome != claim.outcome
        case = claim.investigation
        if to_investigation and (case is None or case.conclusion is not None):
            review.earlier_case = case
            assessed = after.model_copy(update={"signals": signals})
            new_case = Investigation(tasks=plan(assessed))
            fields["investigation"] = new_case.model_dump(mode="json")
        fields["field_reviews"] = [
            r.model_dump(mode="json") for r in claim.field_reviews
        ]
        status = ClaimStatus.in_investigation if to_investigation else claim.status
        saved = store.set_status(claim_id, status, "system", "field review", fields)
        assert saved is not None
        store.append_event(
            claim_id, "handler", "field_review",
            f"Field review: {field} {action}ed by {by}"[:80],
            {
                "review": review.number, "document_id": doc.id, "field": field,
                "action": action, "by": by, "reason": reason,
            },
            {
                "read": read.value, "value": new,
                "signals_before": [s.code for s in claim.signals],
                "signals": [s.code for s in signals],
                "score_before": claim.score, "score": total,
                "outcome_before": claim.outcome.value if claim.outcome else None,
                "outcome": outcome.value,
                "payable_before": claim.proposal.payable if claim.proposal else None,
                "payable": payable, "reserve": fields["reserve"],
            },
        )  # fmt: skip
        return saved
