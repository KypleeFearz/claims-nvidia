"""Duplicate information for a handler (issue #30): the documents of a claim against
the mock reference history `data/mock/document_history.json`, through the HTTP API
with the fixture reader. Off unless `CLAIMS_DUPLICATES=on`."""

import json
import re
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.checks import document_history
from app.checks.document_history import duplicate_view
from app.docintel.fixture import FixtureReader
from app.main import create_app
from app.models import Document
from tests.builders import travel_claim
from tests.reader_contract import MOCK

MARCO = ("C-1002", "HH-2024-0933")
LUKAS = ("C-1003", "ACC-2026-2210")
CLAIM_2 = [
    f"claim-2-property/{f}" for f in ("damage-photo-1.jpg", "repair-invoice.pdf")
]
NO_NUMBER = "No invoice number was read: no invoice comparison."
NO_FILE = "The stored file could not be read: no file comparison."


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("CLAIMS_DB", str(tmp_path / "claims.db"))
    monkeypatch.setenv("CLAIMS_UPLOADS", str(tmp_path / "uploads"))
    monkeypatch.setenv("CLAIMS_DUPLICATES", "on")
    with TestClient(create_app()) as c:
        yield c


def claim_with(
    client: TestClient, *files: str, who: tuple[str, str] = MARCO, name: str = "x.pdf"
) -> str:
    """A new claim of `who` with these mock files, each sent under the name `name`."""
    cid = str(client.post("/claims", json={"customer_id": who[0]}).json()["claim_id"])
    client.put(f"/claims/{cid}/policy", json={"policy_number": who[1]})
    for file in files:
        data = (MOCK / file).read_bytes()
        res = client.post(f"/claims/{cid}/documents", files={"file": (name, data)})
        assert res.status_code == 201
    return cid


def view(client: TestClient, cid: str) -> dict[str, Any]:
    out: dict[str, Any] = client.get(f"/claims/{cid}/duplicates").json()
    return out


def checked(client: TestClient, cid: str) -> dict[str, Any]:
    """The one document of the claim in the view: its notes and its findings."""
    [document] = view(client, cid)["documents"]
    out: dict[str, Any] = document
    return out


def earlier_invoice(**changes: Any) -> dict[str, Any]:
    """The record of the earlier invoice ZH-4417 in the mock reference history (its
    file was not kept), with these changes."""
    documents = json.loads(document_history.reference_file().read_text())["documents"]
    [invoice] = [d for d in documents if d["id"] == "RD-0102"]
    return {**invoice, **changes}


def use_reference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *documents: dict[str, Any]
) -> None:
    """The view reads these records in place of the mock reference history."""
    file = tmp_path / "reference.json"
    file.write_text(json.dumps({"documents": documents}))
    monkeypatch.setattr(document_history, "reference_file", lambda: file)


def test_it_is_off_by_default(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CLAIMS_DUPLICATES")
    cid = claim_with(client, "c1/c01-repair-invoice.pdf")
    off = {"status": "off", "notes": [], "reference": 0, "documents": []}
    assert view(client, cid) == {**off, "low_confidence": 0.8}


def test_the_same_file_under_another_name_is_an_exact_match(
    client: TestClient,
) -> None:
    cid = claim_with(client, "c1/c01-repair-invoice.pdf", name="my-invoice.pdf")
    v = view(client, cid)
    assert v["status"] == "checked" and v["reference"] == 5
    [document] = v["documents"]
    assert document["name"] == "my-invoice.pdf"
    assert document["document_type"] == "repair_invoice"
    [f] = document["findings"]
    assert (f["level"], f["method"]) == ("exact", "file")
    assert f["reason"].startswith("The two files are identical")
    assert f["earlier"] == {
        "claim_id": "REF-2026-0101",
        "name": "sanitaer-invoice.pdf",
        "same_customer": False,
        "file_kept": True,
    }


def test_the_same_invoice_as_another_file_is_a_potential_match_with_its_evidence(
    client: TestClient,
) -> None:
    cid = claim_with(client, "c1/c03-repair-invoice-no-title.pdf")
    [f] = checked(client, cid)["findings"]
    assert (f["level"], f["method"], f["differs"]) == ("potential", "invoice", [])
    assert f["earlier"]["claim_id"] == "REF-2026-0102"
    assert f["earlier"]["file_kept"] is False  # only the stored fields were compared
    # the compared fields of both documents, as stored: value, confidence and source
    [document] = client.get(f"/claims/{cid}").json()["documents"]
    stored = {x["name"]: x for x in document["fields"]}
    names = ["invoice_number", "repair_company", "invoice_date", "total"]
    assert [x["name"] for x in f["fields"]] == names
    assert all(x == stored[x["name"]] for x in f["fields"])
    number = f["earlier_fields"][0]
    assert (number["value"], number["confidence"]) == ("ZH-4417", 0.9)
    assert number["source"]["document_id"] == "RD-0102"
    assert number["source"]["snippet"] == "Invoice ZH-4417"


def test_low_confidence_in_the_earlier_document_gives_insufficient_evidence(
    client: TestClient,
) -> None:
    cid = claim_with(client, "c1/c05-medical-invoice.pdf", who=LUKAS)
    [f] = checked(client, cid)["findings"]
    assert (f["level"], f["method"]) == ("insufficient", "invoice")
    assert "low confidence in the number and the issuer" in f["reason"]
    assert {x["confidence"] for x in f["earlier_fields"]} == {0.5}


def test_the_same_invoice_with_another_total_says_what_differs(
    client: TestClient,
) -> None:
    cid = claim_with(client, "c1/c07-medical-invoice-diagnosis.pdf", who=LUKAS)
    [f] = checked(client, cid)["findings"]
    assert (f["level"], f["differs"]) == ("potential", ["total"])
    assert f["reason"].endswith("but another total.")
    both = [*f["fields"], *f["earlier_fields"]]
    assert [x["value"] for x in both if x["name"] == "total"] == [264.5, 364.5]


def test_an_unrelated_invoice_matches_nothing(client: TestClient) -> None:
    cid = claim_with(client, "mp1/mp1-05-repair-invoice-service-rows.pdf")
    assert checked(client, cid)["findings"] == [] == checked(client, cid)["notes"]
    v = view(client, cid)
    assert v["status"] == "checked" and v["reference"] == 5
    assert v["notes"] == [
        "3 of 5 earlier documents have no file: only their fields were compared."
    ]


def test_the_same_report_in_an_earlier_claim_of_the_same_customer_is_only_a_fact(
    client: TestClient,
) -> None:
    """A legitimate reuse looks the same as any exact match. The view says whose the
    earlier claim is, and a person judges. It gives no signal."""
    cid = claim_with(client, "c1/c06-medical-report.pdf", who=LUKAS)
    document = checked(client, cid)
    [f] = document["findings"]
    assert (f["level"], f["earlier"]["same_customer"]) == ("exact", True)
    # a report carries no invoice number: nothing is missing, the check is complete
    assert document["notes"] == [] and view(client, cid)["status"] == "checked"
    other = claim_with(client, "c1/c06-medical-report.pdf", who=MARCO)
    assert checked(client, other)["findings"][0]["earlier"]["same_customer"] is False
    assert client.get(f"/claims/{cid}").json()["signals"] == []


def test_a_reference_that_cannot_be_read_is_not_an_absence_of_duplicates(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cid = claim_with(client, "c1/c01-repair-invoice.pdf")
    file = tmp_path / "reference.json"
    monkeypatch.setattr(document_history, "reference_file", lambda: file)
    broken = (None, "not json", '{"documents": [{"id": "RD-1"}]}', '{"documents": []}')
    for content in broken:
        if content is not None:
            file.write_text(content)
        v = view(client, cid)
        assert (v["status"], v["reference"], v["documents"]) == ("unavailable", 0, [])
        assert v["notes"][0].startswith("The reference history")
    assert v["notes"] == ["The reference history is empty: nothing was compared."]


def test_a_stored_file_that_is_gone_is_said_and_the_fields_are_still_compared(
    client: TestClient,
) -> None:
    cid = claim_with(client, "c1/c01-repair-invoice.pdf")
    [stored] = client.get(f"/claims/{cid}").json()["documents"]
    (client.app.state.uploads / stored["file"]).unlink()  # type: ignore[attr-defined]
    document = checked(client, cid)
    assert document["notes"] == [NO_FILE] and view(client, cid)["status"] == "partial"
    [f] = document["findings"]  # the same invoice, found by its fields this time
    assert (f["level"], f["method"]) == ("potential", "invoice")


def test_a_missing_invoice_number_counts_only_where_an_invoice_number_belongs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An invoice, or a document of an unknown type, with no invoice number was not
    fully compared. A photo and a report carry no invoice number: nothing is missing."""
    monkeypatch.setenv("CLAIMS_DUPLICATES", "on")
    kinds = ["repair_invoice", "medical_invoice", "unknown", "damage_photo", "receipt"]
    documents = [Document(id=k, file=CLAIM_2[1], document_type=k) for k in kinds]
    v = duplicate_view(travel_claim(documents=documents), MOCK)
    assert v.status == "partial"
    assert [d.notes for d in v.documents] == [[NO_NUMBER]] * 3 + [[], []]
    assert (
        duplicate_view(travel_claim(documents=documents[3:]), MOCK).status == "checked"
    )


def test_an_earlier_document_with_nothing_to_compare_makes_the_check_partial(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    nothing = earlier_invoice(claim="REF-B", fields=[])
    use_reference(tmp_path, monkeypatch, earlier_invoice(), nothing)
    v = view(client, claim_with(client, "c1/c03-repair-invoice-no-title.pdf"))
    assert v["status"] == "partial"
    assert v["notes"] == [
        "1 of 2 earlier documents have no file: only their fields were compared.",
        "1 of 2 earlier documents have no file and no invoice number: "
        "nothing was compared with them.",
    ]
    [f] = v["documents"][0]["findings"]  # the comparison that ran keeps its finding
    assert (f["level"], f["earlier"]["claim_id"]) == ("potential", "REF-2026-0102")


def test_the_reason_says_which_document_writes_which_issuer_name(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The issuer key ignores case, marks and spaces. So the names agree: that the
    two companies are the same is not proven, and the reason does not say it."""
    fields = earlier_invoice()["fields"]
    [issuer] = [f for f in fields if f["name"] == "repair_company"]
    issuer["value"] = "ZGRAGGEN HOLZ-BAU GmbH"
    use_reference(tmp_path, monkeypatch, earlier_invoice(fields=fields))
    cid = claim_with(client, "c1/c03-repair-invoice-no-title.pdf")
    [f] = checked(client, cid)["findings"]
    names = "'Zgraggen Holzbau GmbH' in this document, 'ZGRAGGEN HOLZ-BAU GmbH' in the"
    assert f["level"] == "potential" and "same issuer" not in f["reason"]
    assert f"({names} earlier document)" in f["reason"]


def test_the_experimental_photo_method_stays_off(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A saved copy of a damage photo has other bytes and almost the same picture:
    the photo method would match it. The view never asks for that method."""
    Image.open(MOCK / CLAIM_2[0]).save(tmp_path / "copy.jpg", quality=60)
    copy: dict[str, Any] = {"claim": "REF-1", "person": "X-1", "id": "RD-1"}
    copy |= {"name": "copy.jpg", "file": "copy.jpg", "fields": []}
    copy["document_type"] = "damage_photo"
    use_reference(tmp_path, monkeypatch, copy)
    document = checked(client, claim_with(client, CLAIM_2[0]))
    assert document["document_type"] == "damage_photo" and document["findings"] == []


def earlier_claims(client: TestClient, cid: str) -> list[list[str]]:
    """For each document of the claim: the earlier claims that its findings name."""
    documents = view(client, cid)["documents"]
    return [[f["earlier"]["claim_id"] for f in d["findings"]] for d in documents]


def test_one_file_twice_in_a_claim_matches_the_history_and_never_itself(
    client: TestClient,
) -> None:
    known, new = "c1/c01-repair-invoice.pdf", CLAIM_2[1]
    cid = claim_with(client, known, known, new, new)
    assert earlier_claims(client, cid) == [["REF-2026-0101"], ["REF-2026-0101"], [], []]


def test_an_earlier_document_never_matches_another_earlier_document_for_the_claim(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reference holds the same invoice in two earlier claims, and the two
    records have the id of a document of this claim. The side of a document is its
    place in the comparison, never its id."""
    same, new = "c1/c03-repair-invoice-no-title.pdf", CLAIM_2[1]
    cid = claim_with(client, same, new)
    other_id = client.get(f"/claims/{cid}").json()["documents"][1]["id"]
    twice = [earlier_invoice(claim=c, id=other_id) for c in ("REF-A", "REF-B")]
    use_reference(tmp_path, monkeypatch, *twice)
    assert earlier_claims(client, cid) == [["REF-A", "REF-B"], []]


def test_two_runs_of_one_demo_story_do_not_match_each_other(
    client: TestClient,
) -> None:
    """D68: the claims of the demo are not history. Only the reference file is."""
    first, second = claim_with(client, CLAIM_2[1]), claim_with(client, CLAIM_2[1])
    assert checked(client, first)["findings"] == []
    assert checked(client, second)["findings"] == []


def test_no_document_of_the_demo_kit_matches_the_reference(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CLAIMS_DUPLICATES", "on")
    index = json.loads((MOCK / "index.json").read_text())
    files = [h["file"] for h in index["hard"]]
    for s in index["scenarios"]:
        files += [f"{s['folder']}/{d['file']}" for d in s["documents"]]
    reader, documents = FixtureReader(), []
    for i, file in enumerate(files):
        doc = Document(id=f"D-{i}", file=file)
        read = reader.extract(doc, (MOCK / file).read_bytes(), "")
        doc.document_type, doc.fields = read.document_type, read.fields
        documents.append(doc)
    v = duplicate_view(travel_claim(documents=documents), MOCK)
    assert v.status == "checked" and len(v.documents) == len(files) > 30
    assert [d.name for d in v.documents if d.findings] == []


def held(client: TestClient, cid: str) -> list[Any]:
    """All that the application holds for a claim: the claim (score, outcome,
    proposal, payment), the customer view, the messages and the events."""
    events = client.app.state.store.events_since(cid, 0)  # type: ignore[attr-defined]
    return [
        client.get(f"/claims/{cid}").json(),
        client.get(f"/claims/{cid}/customer").json(),
        client.get(f"/claims/{cid}/messages").json(),
        [e.model_dump(mode="json", exclude={"duration"}) for e in events],
    ]


def play(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, flag: str) -> tuple[str, str]:
    """Claim file 2 with one more invoice, which is in the reference history, then a
    handler approves, then the duplicate view is asked. Gives all that the
    application then holds, with no id and no time, and the status of the view."""
    monkeypatch.setenv("CLAIMS_DB", str(tmp_path / flag / "claims.db"))
    monkeypatch.setenv("CLAIMS_UPLOADS", str(tmp_path / flag / "uploads"))
    monkeypatch.setenv("CLAIMS_DUPLICATES", flag)
    with TestClient(create_app()) as client:
        cid = claim_with(client, *CLAIM_2, "c1/c01-repair-invoice.pdf")
        for text in ("Water in the kitchen.", "14 September 2026", "CHF 3,200", "done"):
            client.post(f"/claims/{cid}/messages", json={"text": text})
        body = {"action": "approve", "by": "Sofia Brunner", "amount": 3000}
        client.post(f"/claims/{cid}/decisions", json=body)
        before = held(client, cid)
        status = view(client, cid)["status"]
        after = held(client, cid)
    assert after == before  # the request reads: it writes nothing
    text = json.dumps(after)
    for n, value in enumerate([cid, *(d["id"] for d in after[0]["documents"])]):
        text = text.replace(value, f"<id {n}>")
    return re.sub(r"\d{4}-\d\d-\d\dT[\d:.]+Z?", "<time>", text), str(status)


def test_the_flag_changes_no_score_no_outcome_no_payment_and_nothing_for_the_customer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    off, off_view = play(tmp_path, monkeypatch, "off")
    on, on_view = play(tmp_path, monkeypatch, "on")
    assert (off_view, on_view) == ("off", "checked")
    assert on == off and '"status": "paid"' in on and '"amount": 3000.0' in on
    # the view is not stored: nothing of the reference history is in what the
    # customer, the agent or the pipeline panel reads
    assert "REF-" not in on and "RD-0" not in on


def test_the_module_can_be_imported_first() -> None:
    """A circle with `app.fraud.routing` shows when this module is the first import."""
    code = "import app.checks.document_history"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0
