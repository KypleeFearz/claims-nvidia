"""Duplicate information for a handler (issue #30): the documents of one claim
against a small mock reference history of earlier claims.

Off by default: `CLAIMS_DUPLICATES=on` turns it on. It is information only. It adds
no signal and no points, and it changes no outcome, no settlement and no payment.
Nothing is stored: the view is made when a handler opens the case, from the stored
file and the stored fields of each document, so it never shows an old result. It is
never for the customer or the agent: it names documents of other claims.

`app.fraud.routing` and the modules that it imports must not import this module:
`app.checks.duplicates` imports the routing, and the import would be a circle.

ponytail: the reference is one static mock file, as `history.json` is for R006 to
R010 (D68). The claims made in the demo are never added, so a visitor who plays one
story three times matches nothing. A real system keeps the fingerprint of a file at
the upload and the invoice facts after each extraction, and it looks them up by key.
"""

import json
import os
from collections.abc import Sequence
from functools import cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from app.checks.duplicates import Item, Level, Method, find_duplicates
from app.docintel.schemas import SCHEMAS
from app.fraud.routing import LOW_CONFIDENCE
from app.models import Claim, ExtractedField
from app.store import DATA

SIDES = ("this document", "the earlier document")  # the two documents of a pair
# the document types that carry no invoice number: a photo, a report, a receipt
NOT_AN_INVOICE = {
    k.value for k, s in SCHEMAS.items() if "invoice_number" not in s.model_fields
}


class Earlier(BaseModel):
    """The document of an earlier claim that a document of this claim matches."""

    claim_id: str
    name: str
    same_customer: bool
    file_kept: bool  # False: only its stored fields could be compared


class Finding(BaseModel):
    level: Level
    method: Method
    reason: str
    differs: list[str]  # verified values that are not the same: "date", "total"
    earlier: Earlier
    fields: list[ExtractedField]  # the compared fields of this document, as stored
    earlier_fields: list[ExtractedField]


class Checked(BaseModel):
    """One document of the claim: what matches it, and in `notes` each comparison
    that applies to it and did not run."""

    document_id: str
    name: str
    document_type: str
    notes: list[str] = []
    findings: list[Finding] = []


class DuplicateView(BaseModel):
    """`unavailable`: no comparison ran. `partial`: the comparison ran, but a
    comparison that applies did not: the stored file of a document could not be
    read; an invoice, or a document of an unknown type, has no invoice number; or
    an earlier document has no file and no invoice number. `checked`: every
    comparison that applies ran. None of the three says "no duplicate".

    Not a gap: a photo or a report carries no invoice number, and an earlier
    invoice with no file is compared by its fields."""

    status: Literal["off", "unavailable", "partial", "checked"]
    notes: list[str] = []
    reference: int = 0  # how many earlier documents were compared
    low_confidence: float = LOW_CONFIDENCE
    documents: list[Checked] = []


def reference_file() -> Path:
    data = Path(os.environ.get("CLAIMS_DATA") or DATA)
    return data / "mock" / "document_history.json"


@cache
def _load(path: str) -> list[tuple[Item, str, str]]:
    """Each earlier document as an `Item`, with the person of its claim and its name.
    No file: no bytes. An empty file never matches, so only the fields count."""
    file = Path(path)
    out = []
    for d in json.loads(file.read_text())["documents"]:
        fields = [
            ExtractedField.model_validate(
                {**f, "source": {**f["source"], "document_id": d["id"]}}
            )
            for f in d["fields"]
        ]
        data = (file.parent / d["file"]).read_bytes() if d["file"] else b""
        item = Item(d["claim"], d["id"], data, d["document_type"], fields)
        out.append((item, d["person"], d["name"]))
    return out


def _numbered(fields: Sequence[ExtractedField]) -> bool:
    return any(f.name == "invoice_number" for f in fields)


def duplicate_view(claim: Claim, uploads: Path) -> DuplicateView:
    if os.environ.get("CLAIMS_DUPLICATES") != "on":
        return DuplicateView(status="off")
    try:
        reference = _load(str(reference_file()))
    except (OSError, ValueError, KeyError, TypeError) as error:
        why = f"The reference history could not be read ({type(error).__name__})."
        return DuplicateView(status="unavailable", notes=[why])
    if not reference:
        why = "The reference history is empty: nothing was compared."
        return DuplicateView(status="unavailable", notes=[why])
    documents: list[Checked] = []
    for d in claim.documents:
        try:
            data = (uploads / d.file).read_bytes()
        except OSError:
            data = b""  # as above: this document cannot match by its file
        notes = []
        if d.document_type not in NOT_AN_INVOICE and not _numbered(d.fields):
            notes.append("No invoice number was read: no invoice comparison.")
        if not data:
            notes.append("The stored file could not be read: no file comparison.")
        mine = Item(claim.id, d.id, data, d.document_type, d.fields)
        checked = Checked(
            document_id=d.id,
            name=d.file_metadata.get("original_name") or d.file,
            document_type=d.document_type,
            notes=notes,
        )
        # One pair at a time: this document, then an earlier one. So no finding comes
        # from two earlier documents or from two documents of this claim, and the
        # side of a document is its place in the pair, not its id.
        for item, person, name in reference:
            for m in find_duplicates([mine, item], names=SIDES):
                seen = Earlier(
                    claim_id=item.claim_id,
                    name=name,
                    same_customer=person == claim.customer.id,
                    file_kept=bool(item.data),
                )
                finding = Finding(
                    level=m.level,
                    method=m.method,
                    reason=m.reason,
                    differs=list(m.differs),
                    earlier=seen,
                    fields=list(m.first_fields),
                    earlier_fields=list(m.second_fields),
                )
                checked.findings.append(finding)
        documents.append(checked)
    no_file = [item for item, _, _ in reference if not item.data]
    nothing = sum(1 for item in no_file if not _numbered(item.fields))
    of = f"of {len(reference)} earlier documents have no file"
    limits = []
    if len(no_file) > nothing:
        limits.append(
            f"{len(no_file) - nothing} {of}: only their fields were compared."
        )
    if nothing:
        limits.append(
            f"{nothing} {of} and no invoice number: nothing was compared with them."
        )
    return DuplicateView(
        status="partial" if nothing or any(d.notes for d in documents) else "checked",
        notes=limits,
        reference=len(reference),
        documents=documents,
    )
