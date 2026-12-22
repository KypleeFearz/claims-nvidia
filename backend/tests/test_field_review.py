"""The review of a field by a handler (issue #28): confirm or correct, the history,
and the checks and the routing that run again. `local` mode, through the HTTP API."""

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.docintel.fixture import FixtureReader
from app.handler import HANDLERS
from app.main import create_app
from app.models import Claim, Document, Extraction
from app.views import TO_A_PERSON
from tests.reader_contract import MOCK
from tests.test_handler import claim, review_claim, upload
from tests.test_travel_api import run_claim as travel_claim

SOFIA, DAVID = HANDLERS  # Sofia approves alone up to CHF 20,000, David up to 2,500
WHY = "The invoice says another amount."
# claim file 1 (travel): the price is 1,840 and the refund is 340, so the loss is
# 1,500. This reader swaps two digits of the refund, and it is sure of its answer.
WRONG_REFUND = {"refund_received": (430.0, 0.9)}
TYPED = "typed by Sofia Brunner (field review 1), not read by the model"


@pytest.fixture
def client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Iterator[TestClient]:
    """`@pytest.mark.parametrize("client", [{field: (value, confidence)}],
    indirect=True)` gives a reader that misreads these fields. Default: the fixtures."""
    misread: dict[str, tuple[Any, float]] = getattr(request, "param", {})

    class Misread(FixtureReader):
        def extract(self, document: Document, data: bytes, workflow: str) -> Extraction:
            out = super().extract(document, data, workflow)
            for f in out.fields:
                f.value, f.confidence = misread.get(f.name, (f.value, f.confidence))
            return out

    monkeypatch.setenv("CLAIMS_DB", str(tmp_path / "claims.db"))
    monkeypatch.setenv("CLAIMS_UPLOADS", str(tmp_path / "uploads"))
    monkeypatch.delenv("CLAIMS_MODE", raising=False)
    monkeypatch.setattr("app.main.get_reader", Misread)
    with TestClient(create_app()) as c:
        yield c


def field(c: dict[str, Any], name: str) -> tuple[str, dict[str, Any]]:
    """The document id and the stored field of the first field with this name."""
    return next(
        (d["id"], f) for d in c["documents"] for f in d["fields"] if f["name"] == name
    )


def review(
    client: TestClient, cid: str, name: str, value: str | None = None, **more: Any
) -> Any:
    """One review by Sofia: a confirmation, or a correction when `value` is given."""
    c = claim(client, cid)
    body = {
        "by": SOFIA,
        "document_id": field(c, name)[0],
        "field": name,
        "action": "confirm" if value is None else "correct",
        "value": value,
        "reason": "" if value is None else WHY,
        "seen": len(c["field_reviews"]),
        **more,
    }
    return client.post(f"/claims/{cid}/review", json=body)


def decide(client: TestClient, cid: str, action: str, **more: Any) -> Any:
    """A decision by Sofia from a page that shows the claim of now (`seen`)."""
    seen = len(claim(client, cid)["field_reviews"])
    body = {"action": action, "by": SOFIA, "seen": seen, **more}
    return client.post(f"/claims/{cid}/decisions", json=body)


def conclude(client: TestClient, cid: str) -> None:
    """The investigator does every task, writes one note and does not confirm fraud."""
    for task in claim(client, cid)["investigation"]["tasks"]:
        body = {"by": SOFIA, "done": True, "note": "Checked."}
        client.post(f"/claims/{cid}/investigation/tasks/{task['id']}", json=body)
    note = {"by": SOFIA, "text": "Call with the repair company."}
    client.post(f"/claims/{cid}/investigation/notes", json=note)
    assert decide(client, cid, "clear", reason="A typing error.").status_code == 200


def codes(c: dict[str, Any]) -> list[str]:
    return sorted(s["code"] for s in c["signals"])


# A. Persistence


def test_a_confirmation_and_a_correction_survive_a_restart(client: TestClient) -> None:
    cid = review_claim(client)
    before = claim(client, cid)
    assert review(client, cid, "invoice_date").status_code == 200
    assert review(client, cid, "total", "3'250.50").status_code == 200
    with TestClient(create_app()) as restarted:  # a new server on the same database
        saved = claim(restarted, cid)
    first, second = saved["field_reviews"]
    assert (first["number"], first["action"], first["by"]) == (1, "confirm", SOFIA)
    assert first["value"] == "2026-09-22"  # the value that she confirmed
    assert (second["number"], second["action"]) == (2, "correct")
    assert (second["value"], second["reason"]) == (3250.5, WHY)
    # the review holds the field as the reader gave it, and the stored field is the same
    assert second["read"] == field(before, "total")[1]
    assert second["read"]["value"] == 3200 and second["read"]["confidence"] == 1.0
    assert saved["documents"] == before["documents"]


def test_a_second_correction_keeps_the_first_one(client: TestClient) -> None:
    cid = review_claim(client)
    review(client, cid, "total", "3250.50")
    assert review(client, cid, "total", "3300", by=DAVID).status_code == 200
    reviews = claim(client, cid)["field_reviews"]
    assert [(r["number"], r["value"], r["by"]) for r in reviews] == [
        (1, 3250.5, SOFIA),
        (2, 3300.0, DAVID),
    ]
    assert [r["read"]["value"] for r in reviews] == [3200, 3200]


def test_a_claim_stored_before_the_reviews_existed_still_loads() -> None:
    old = '{"id": "CL-old", "customer": {"id": "C-1002", "name": "Marco Bianchi"}}'
    c = Claim.model_validate_json(old)
    assert c.field_reviews == [] and c.effective() is c


# B. Validation


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("total", "abc"),
        ("total", "1.234"),  # 1.234 or 1,234? not guessed
        ("total", "3,250.50"),
        ("total", "3250,50"),
        ("total", "-5"),
        ("total", "1e5"),
        ("total", "inf"),
        ("total", "NaN"),
        ("total", "99999999"),  # above CHF 10,000,000
        ("total", "9" * 400),  # not a finite number
        ("total", "3'200.00"),  # the value in force: that is a confirmation
        ("total", "٣٢٥٠"),  # digits, but not 0 to 9
        ("customer_name", "Marco\x00Bianchi"),  # a control character
        ("customer_name", "Marco\nBianchi"),
        ("invoice_date", "22.09.2026"),
        ("invoice_date", "2026-02-30"),
        ("customer_name", "   "),
        ("customer_name", "x" * 501),
        ("customer_name", None),
    ],
)
def test_a_wrong_value_is_refused_and_nothing_changes(
    client: TestClient, name: str, value: str | None
) -> None:
    cid = review_claim(client)
    before = claim(client, cid)
    res = review(client, cid, name, value, action="correct", reason=WHY)
    assert res.status_code == 422, res.text
    assert claim(client, cid) == before


@pytest.mark.parametrize(
    ("change", "status"),
    [
        ({"document_id": "D-nope"}, 404),
        ({"field": "iban"}, 404),
        ({"by": "Somebody Else"}, 422),
        ({"action": "delete"}, 422),
        ({"action": "correct", "value": "3250", "reason": " "}, 422),  # no reason
        ({"seen": 1}, 409),  # the page showed a review that does not exist
    ],
)
def test_a_wrong_request_is_refused_and_nothing_changes(
    client: TestClient, change: dict[str, Any], status: int
) -> None:
    cid = review_claim(client)
    before = claim(client, cid)
    assert review(client, cid, "total", **change).status_code == status
    assert claim(client, cid) == before
    assert client.post("/claims/CL-nope/review", json={}).status_code == 422
    body = {"by": SOFIA, "document_id": "D", "field": "f", "action": "confirm"}
    assert (
        client.post("/claims/CL-nope/review", json=body | {"seen": 0}).status_code
        == 404
    )


def test_the_same_request_twice_gives_one_review(client: TestClient) -> None:
    """A double click, or a second handler with an older page: the second request
    names a state that is gone. It is refused; it is not saved a second time."""
    cid = review_claim(client)
    assert review(client, cid, "total", "3250.50", seen=0).status_code == 200
    again = review(client, cid, "total", "3250.50", seen=0)
    assert again.status_code == 409 and "newer review" in again.json()["detail"]
    assert review(client, cid, "customer_name", seen=0).status_code == 409
    assert len(claim(client, cid)["field_reviews"]) == 1


def test_only_a_claim_in_review_can_be_reviewed(client: TestClient) -> None:
    cid = review_claim(client)
    assert client.get(f"/claims/{cid}/review").json()["editable"] is True
    # CHF 3,000 is above the limit of David: his approval waits for a second handler
    assert (
        decide(client, cid, "approve", by=DAVID).json()["status"] == "waiting_approval"
    )
    res = review(client, cid, "total", "3250.50")
    assert res.status_code == 409 and "return it to review" in res.json()["detail"]
    assert decide(client, cid, "approve", by=SOFIA).json()["status"] == "paid"
    assert review(client, cid, "total", "3250.50").status_code == 409
    state = client.get(f"/claims/{cid}/review").json()
    assert state["editable"] is False and "decided" in state["why_not"]
    paid = claim(client, cid)
    assert paid["field_reviews"] == [] and paid["payment"]["amount"] == 3000


@pytest.mark.parametrize("client", [{"total": (3200.0, 0.55)}], indirect=True)
def test_the_page_learns_which_fields_still_need_a_person(client: TestClient) -> None:
    cid = review_claim(client)
    doc = field(claim(client, cid), "total")[0]
    state = client.get(f"/claims/{cid}/review").json()
    assert state["open"] == [{"document_id": doc, "field": "total"}]
    review(client, cid, "total")
    assert client.get(f"/claims/{cid}/review").json()["open"] == []
    # a person read it, and the confidence of the reader is still what it was
    assert field(claim(client, cid), "total")[1]["confidence"] == 0.55


# C. The checks, the routing and the settlement run again


def test_a_correction_runs_the_checks_and_the_routing_again(client: TestClient) -> None:
    cid = review_claim(client)
    before = claim(client, cid)
    messages = client.get(f"/claims/{cid}/messages").json()
    assert (before["score"], codes(before)) == (0, [])
    c = review(client, cid, "total", "3250.50").json()
    # the lines of the invoice add up to 3,200, and the customer claims 3,200
    assert codes(c) == ["C003", "T003"] and c["score"] == 45
    assert c["outcome"] == "handler_review"
    assert "Score 45 is 20 or more." in c["outcome_reasons"]
    assert (
        "The lines of an invoice do not add up to its total."
        in (c["proposal"]["needs_person"])
    )
    # nothing else happened: no decision, no payment, no word to the customer
    assert (c["status"], c["decisions"], c["payment"]) == ("in_review", [], None)
    assert client.get(f"/claims/{cid}/messages").json() == messages
    # the handler corrects it back: the signals of the wrong value go
    c = review(client, cid, "total", "3200").json()
    assert (c["score"], codes(c), c["proposal"]["needs_person"]) == (0, [], [])


def test_each_review_writes_one_event_with_before_and_after(client: TestClient) -> None:
    cid = review_claim(client)
    review(client, cid, "total", "3250.50")
    events = client.app.state.store.events_since(cid, 0)  # type: ignore[attr-defined]
    (event,) = [e for e in events if e.stage == "field_review"]
    assert event.actor == "handler" and event.inputs["by"] == SOFIA
    assert event.inputs["reason"] == WHY
    assert (event.outputs["read"], event.outputs["value"]) == (3200, 3250.5)
    assert (event.outputs["score_before"], event.outputs["score"]) == (0, 45)
    assert event.outputs["signals"] == ["T003", "C003"]


@pytest.mark.parametrize("client", [WRONG_REFUND], indirect=True)
def test_a_corrected_amount_changes_the_proposal_and_pays_nothing(
    client: TestClient,
) -> None:
    cid = travel_claim(client)
    before = claim(client, cid)
    assert (before["status"], codes(before)) == ("in_review", ["C003"])
    assert (before["proposal"]["payable"], before["reserve"]) == (1410, 1410)
    c = review(client, cid, "refund_received", "340").json()
    assert (c["proposal"]["payable"], c["reserve"], codes(c)) == (1500, 1500, [])
    # with the right value the claim is clean. The system still does not pay it alone:
    assert c["outcome"] == "handler_review"
    assert c["outcome_reasons"] == ["A handler reviewed a field: a handler decides."]
    assert (c["status"], c["payment"], c["decisions"]) == ("in_review", None, [])
    assert client.get(f"/claims/{cid}/customer").json()["message"] == TO_A_PERSON
    # David confirms what Sofia typed, approves inside his limit, and then it is paid
    review(client, cid, "refund_received", by=DAVID)
    assert decide(client, cid, "approve", by=DAVID).json()["payment"]["amount"] == 1500
    # the export gives the value that was paid on, what the reader gave, and who typed
    exported = client.get(f"/claims/{cid}/export").json()["fields"]
    refund = next(f for f in exported if f["name"] == "refund_received")
    assert (refund["value"], refund["read_value"]) == (340, 430)
    assert (refund["typed_by"], refund["reviewed_by"]) == (SOFIA, DAVID)
    # the letter for the customer names no handler
    assert "typed" not in str(client.get(f"/claims/{cid}/customer").json()["letter"])


@pytest.mark.parametrize("client", [WRONG_REFUND], indirect=True)
def test_a_reviewed_claim_that_opens_again_is_never_paid_by_the_system(
    client: TestClient,
) -> None:
    """The handler corrects, then asks the customer for a document. The claim opens
    again and the pipeline routes it again, on the reviewed values."""
    cid = travel_claim(client)
    review(client, cid, "refund_received", "400")  # not what the document shows
    decide(client, cid, "request", reason="Please send the booking again.")
    assert (
        upload(client, cid, MOCK / "claim-1-travel" / "booking-confirmation.pdf") == 201
    )
    assert claim(client, cid)["status"] == "open"
    client.post(f"/claims/{cid}/messages", json={"text": "done"})
    c = claim(client, cid)
    assert (c["proposal"]["payable"], codes(c)) == (1440, ["C003"])  # reviewed value
    assert (
        TYPED in c["signals"][0]["detail"]
        and TYPED in c["proposal"]["lines"][0]["typed"]
    )
    assert (c["outcome"], c["status"], c["payment"]) == (
        "handler_review",
        "in_review",
        None,
    )
    assert len(c["field_reviews"]) == 1


def test_a_signal_that_the_checks_did_not_give_stays(client: TestClient) -> None:
    """Later a model can give a signal (C004). A field review does not run that
    check again, so it must not drop its signal."""
    cid = review_claim(client)
    other = {
        "code": "C004", "category": "consistency", "severity": "medium", "points": 20,
        "title": "Photo does not fit the declared damage", "detail": "From a model.",
    }  # fmt: skip
    client.app.state.store.update_claim(cid, {"signals": [other]})  # type: ignore[attr-defined]
    c = review(client, cid, "total", "3250.50").json()
    assert codes(c) == ["C003", "C004", "T003"] and c["score"] == 65


def test_a_correction_that_gives_investigation_sends_the_claim_there(
    client: TestClient,
) -> None:
    cid = review_claim(client)
    messages = client.get(f"/claims/{cid}/messages").json()
    review(client, cid, "total", "3250.50")  # T003 and C003: 45 points
    c = review(client, cid, "customer_name", "Reto Vogel").json()  # C001: 20 more
    assert (c["score"], c["outcome"], c["status"]) == (
        65,
        "investigation",
        "in_investigation",
    )
    assert [f["code"] for f in c["fraud_report"]["findings"]] == [
        "T003",
        "C001",
        "C003",
    ]
    assert c["investigation"]["tasks"] and c["investigation"]["conclusion"] is None
    t003 = c["fraud_report"]["findings"][0][
        "saw"
    ]  # the reader's evidence stays its own
    assert t003.endswith(f"total 3,250.50: {TYPED}, which gave 3,200.00.")
    assert c["signals"][0]["evidence"][0]["snippet"] == "CHF 3,200.00"
    # an investigator reports before any decision; the customer reads nothing new
    assert decide(client, cid, "approve").status_code == 409
    assert review(client, cid, "total", "3200").status_code == 409
    assert (c["payment"], c["decisions"]) == (None, [])
    assert client.get(f"/claims/{cid}/messages").json() == messages
    assert client.get(f"/claims/{cid}/customer").json()["message"] == TO_A_PERSON


def test_an_earlier_report_and_an_earlier_case_stay_with_the_review_that_replaced_them(
    client: TestClient,
) -> None:
    cid = review_claim(client)
    review(client, cid, "total", "3250.50")
    first = review(client, cid, "customer_name", "Reto Vogel").json()["fraud_report"]
    conclude(client, cid)  # 65 points; the claim is back with the handler
    review(client, cid, "invoice_date", "2026-01-05")  # R005: 85 points
    c = review(client, cid, "customer_name", "Marco Bianchi").json()  # no C001: 65
    # the same score as the first report, and other findings: the report is the new one
    now = c["fraud_report"]
    assert now["score"] == first["score"] == 65 and now != first
    assert [f["code"] for f in now["findings"]] == ["T003", "R005", "C003"]
    assert (c["status"], c["investigation"]["conclusion"]["result"]) == (
        "in_review",
        "not_confirmed",
    )
    # each replaced report stays with the review that replaced it
    third, fourth = c["field_reviews"][2:]
    assert third["earlier_report"] == first and fourth["earlier_report"]["score"] == 85
    review(client, cid, "invoice_date", "2026-09-22")
    c = review(client, cid, "total", "3200").json()  # clean again: no report now
    assert (c["score"], c["outcome"], c["fraud_report"]) == (0, "handler_review", None)
    assert c["field_reviews"][2]["earlier_report"] == first  # a later review keeps it
    # the wrong values come back: a new case. The concluded case stays, whole
    review(client, cid, "total", "3250.50")
    c = review(client, cid, "customer_name", "Reto Vogel").json()
    assert c["status"] == "in_investigation" and not c["investigation"]["notes"]
    kept = c["field_reviews"][-1]["earlier_case"]
    assert kept["conclusion"]["result"] == "not_confirmed"
    assert kept["notes"][0]["text"] == "Call with the repair company."
    assert all(task["done"] for task in kept["tasks"])


# D. A decision stands on the reviews that its page showed


@pytest.mark.parametrize("client", [{"refund_received": (340.0, 0.6)}], indirect=True)
@pytest.mark.parametrize(
    "old_page",
    [
        {"seen": 0, "amount": 1500, "reason": "Fits the documents."},  # the old amount
        {"seen": 0},  # no amount: the new proposal, which this page did not show
        {"seen": None},  # a client that sends no number is not let through
    ],
)
def test_a_decision_from_a_page_older_than_a_review_is_refused(
    client: TestClient, old_page: dict[str, Any]
) -> None:
    cid = travel_claim(client)
    assert claim(client, cid)["proposal"]["payable"] == 1500
    review(client, cid, "refund_received", "440")  # the proposal is 1,400 now
    res = decide(client, cid, "approve", by=DAVID, **old_page)
    assert res.status_code == 409 and "load it again" in res.json()["detail"]
    c = claim(client, cid)
    assert (c["status"], c["payment"], c["decisions"]) == ("in_review", None, [])
    for action in ("refuse", "request", "investigate"):  # every decision, not only one
        more = {"reason": "Why.", "customer_reason": "Not covered.", "seen": 0}
        assert decide(client, cid, action, **more).status_code == 409
    # the page of now approves, and the authority limits are as they were
    assert decide(client, cid, "approve", by=DAVID).json()["payment"]["amount"] == 1400


@pytest.mark.parametrize("order", ["approval first", "correction first", "together"])
def test_a_correction_and_an_approval_at_the_same_time_give_one_whole_claim(
    client: TestClient, order: str
) -> None:
    """Both pages show the claim with no review and CHF 3,000. One request wins. The
    other one is refused: a paid claim takes no review, and an older page approves
    nothing, also when the amount is the same and only the signals are new."""
    cid = review_claim(client)
    doc = field(claim(client, cid), "invoice_date")[0]
    approval = {"action": "approve", "by": SOFIA, "seen": 0, "amount": 3000}
    correction = {
        "by": DAVID, "document_id": doc, "field": "invoice_date", "action": "correct",
        "value": "2026-01-05", "reason": WHY, "seen": 0,
    }  # fmt: skip

    def approve() -> Any:
        return client.post(f"/claims/{cid}/decisions", json=approval)

    def correct() -> Any:
        return client.post(f"/claims/{cid}/review", json=correction)

    if order == "together":
        with ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(approve), pool.submit(correct)]
            a, r = (job.result() for job in jobs)
    elif order == "approval first":
        a, r = approve(), correct()
    else:
        r, a = correct(), approve()
    assert sorted([a.status_code, r.status_code]) == [200, 409]
    assert order == "together" or (a.status_code == 200) == (order == "approval first")
    c = claim(client, cid)
    if a.status_code == 200:  # paid on what the page showed; no review after it
        assert (c["status"], c["payment"]["amount"]) == ("paid", 3000)
        assert (c["field_reviews"], codes(c)) == ([], [])
    else:  # the review is saved with its signal; nothing is decided or paid
        assert (c["status"], c["payment"], c["decisions"]) == ("in_review", None, [])
        assert (len(c["field_reviews"]), codes(c)) == (1, ["R005"])
        assert c["proposal"]["payable"] == 3000  # the same amount, a new signal


def test_a_failure_leaves_no_half_saved_review(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*args: Any, **more: Any) -> None:
        raise RuntimeError("the disk is full")

    cid = review_claim(client)
    review(client, cid, "total", "3250.50")
    before = claim(client, cid)
    with monkeypatch.context() as m:  # the assessment fails: nothing is saved
        m.setattr("app.field_review.propose", fail)
        with pytest.raises(RuntimeError):
            review(client, cid, "customer_name", "Reto Vogel")
    assert claim(client, cid) == before
    with monkeypatch.context() as m:  # the events fail, after the claim is saved
        m.setattr("app.store.Store.append_event", fail)
        with pytest.raises(RuntimeError):
            review(client, cid, "customer_name", "Reto Vogel")
    c = claim(client, cid)  # all of it is there: the claim went in one write
    assert (c["status"], len(c["field_reviews"])) == ("in_investigation", 2)
    assert c["fraud_report"]["score"] == c["score"] == 65
    assert c["investigation"]["tasks"] and c["reserve"] == c["proposal"]["payable"]
