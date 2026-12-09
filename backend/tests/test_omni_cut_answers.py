"""A cut answer is never a complete answer (issue #137, improvement 1), with a stubbed
HTTP client: no key, no network.

The endpoint gives the finish reason `length` when it stops an answer at the token
limit. Most cut answers are JSON that does not close: nothing of them is read. These
tests are about the other case: the text is whole JSON all the same. The document
scope (#126) already reads such an answer as incomplete (`test_omni_document`); here,
the page calls and `classify`.
"""

import json
from typing import Any

import httpx2 as httpx
import pytest

from app.docintel.omni import UNVERIFIED, VERIFIED
from app.fraud.routing import route
from app.models import Document, DocumentType, Extraction, Outcome
from app.workflows import WORKFLOWS
from tests.builders import travel_claim, travel_documents
from tests.test_omni_combined import both, reader
from tests.test_omni_document import Model, finished
from tests.test_omni_reader import (
    ALL_FOUR,
    ANSWER,
    BOOKING,
    URL,
    answer_from,
    doc,
    names,
    nothing_on,
    two_pages,
)


@pytest.fixture(autouse=True)
def env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NVIDIA_KEY", "test-key-value")
    monkeypatch.setenv("VLM_BASE_URL", URL)
    monkeypatch.setenv("VLM_MODEL", "omni-test")


def cut(content: Any) -> httpx.Response:
    """A 200 answer with this content that the endpoint cut at the token limit."""
    return finished(content, "length")


def booking(*replies: Any) -> Extraction:
    """The booking (one page), read with the default settings: the type, then these
    replies to the page call."""
    stub = Model(ANSWER, *replies)
    return stub.reader().extract(doc(), BOOKING.read_bytes(), "travel")


def assert_complete(out: Extraction) -> None:
    assert names(out) == ALL_FOUR and len(out.line_items) == 3
    assert {f.confidence for f in out.fields} == {VERIFIED}


def assert_incomplete(out: Extraction) -> None:
    """The fields stay for a person; none is final and no line is kept."""
    assert names(out) == ALL_FOUR and out.line_items == []
    assert all(f.confidence <= UNVERIFIED for f in out.fields)


def test_a_cut_page_answer_that_is_whole_json_is_read_but_is_not_complete() -> None:
    """Every value has its true snippet and the three lines are on the page: only the
    finish reason says that a part of the answer can be missing. The values and their
    sources stay, as in the document scope; a person checks them."""
    answer = answer_from(BOOKING)
    whole = booking(finished(answer, "stop"))
    assert_complete(whole)
    for reply in (answer, finished(answer, None)):  # no finish reason: as before
        assert booking(reply) == whole
    marked = booking(cut(answer))
    assert_incomplete(marked)
    assert [(f.value, f.source) for f in marked.fields] == [
        (f.value, f.source) for f in whole.fields
    ]


@pytest.mark.parametrize("content", [json.dumps(answer_from(BOOKING))[:-40], ""])
def test_a_cut_answer_that_cannot_be_read_gives_no_field(content: str) -> None:
    out = booking(cut(content))
    assert out.document_type == "booking_confirmation"
    assert out.fields == [] and out.line_items == []


@pytest.mark.parametrize("page", [1, 2])
def test_one_cut_page_makes_the_whole_document_incomplete(page: int) -> None:
    """Every field comes from page 1. All go to a person also when only the answer
    of page 2 is cut: the part that is missing can hold another value."""
    kind = DocumentType.booking_confirmation
    answers: list[Any] = [answer_from(BOOKING), nothing_on(kind)]

    def two(*replies: Any) -> Extraction:
        stub = Model(ANSWER, *replies)
        return stub.reader().extract(doc(2), two_pages(), "travel")

    assert_complete(two(*answers))
    answers[page - 1] = cut(answers[page - 1])
    assert_incomplete(two(*answers))


def test_a_claim_with_a_cut_page_answer_goes_to_a_person() -> None:
    """The routing reads the confidences. The same answer with the finish reason
    `stop` gives no low-confidence reason (the control)."""

    def routed(out: Extraction) -> tuple[Outcome, list[str]]:
        document = Document(
            id="D-omni",
            file="absent.pdf",
            document_type=out.document_type.value,
            fields=out.fields,
            line_items=out.line_items,
        )
        claim = travel_claim(documents=[*travel_documents(), document])
        return route(claim, [], WORKFLOWS["travel"])

    _, control = routed(booking(finished(answer_from(BOOKING), "stop")))
    assert not any("low confidence" in r for r in control)
    outcome, reasons = routed(booking(cut(answer_from(BOOKING))))
    assert outcome == Outcome.handler_review
    assert any("low confidence" in r for r in reasons)


@pytest.mark.parametrize("combined", [False, True])
def test_a_cut_classify_answer_is_a_failure_and_nothing_of_it_is_kept(
    combined: bool,
) -> None:
    """Also when it names a type: a cut answer is a technical failure, not a
    classification. The document is `unknown` with no field, as after every failed
    call: the Reader contract cannot say more, and which rule sends such a document
    to a person is the routing of the base (D87). No type and no page-1
    answer is kept, so the next call asks again. There is no other new request."""
    answer = both() if combined else ANSWER
    stub = Model(cut(answer), answer, answer_from(BOOKING))
    r = reader(stub, combined=combined)
    data = BOOKING.read_bytes()
    out = r.extract(doc(), data, "travel")
    assert out.document_type == "unknown" and out.fields == []
    assert r.last_classify == "failed" and r._types == {} and not r._first
    assert len(stub.requests) == 1
    assert_complete(r.extract(doc(), data, "travel"))
    # the type again, then page 1 (the combined call reads both in one request)
    assert len(stub.requests) == (2 if combined else 3)
