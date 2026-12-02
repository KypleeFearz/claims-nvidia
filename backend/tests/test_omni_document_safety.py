"""Provenance and safety tests of the document scope (issue #126).

Every test is offline: an HTTP stub, no key, no network. The documents are built here
(reportlab for text pages, Pillow for image-only pages) with invented content; nothing
is read from `data/`.

In the document scope the index of a block is a claim of the MODEL. The tests look
for a way to get a wrong value, a wrong page or a value without evidence stored at
0.8 or more, or an incomplete result that looks complete.

Most tests give the same page answers to both scopes (`both`) and ask for the same
`Extraction`: the blocks go through the checks of the page scope. A test that ends in
`_known_limit` pins a weakness that the code has today.
"""

import json
from functools import cache
from io import BytesIO
from typing import Any

import pytest
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.utils import ImageReader  # type: ignore[import-untyped]
from reportlab.pdfgen import canvas  # type: ignore[import-untyped]

from app.docintel import omni
from app.docintel.omni import UNVERIFIED, VERIFIED
from app.fraud.routing import LOW_CONFIDENCE, route
from app.models import Document, DocumentType, Extraction, Outcome
from app.workflows import WORKFLOWS
from tests.builders import travel_claim, travel_documents
from tests.test_omni_document import Model, blocks, by_document, by_page, finished
from tests.test_omni_reader import URL, doc, nothing_on

KIND = "repair_invoice"
TYPE = DocumentType.repair_invoice
DOCUMENT_ID = "D-omni"
A4_POINTS = (595.27, 841.89)
Given = tuple[Any, str]  # a value and the snippet that the model gives for it


@pytest.fixture(autouse=True)
def env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NVIDIA_KEY", "test-key-value")
    monkeypatch.setenv("VLM_BASE_URL", URL)
    monkeypatch.setenv("VLM_MODEL", "omni-test")


# --------------------------------------------------------------------- the documents
# A 3-page repair invoice. The rows are 1 to 3 (page 1), 4 to 6 (page 2); the total
# is on page 3. Page 1 and page 3 print amounts and dates that look like the total
# and the invoice date but are not (a subtotal, a deposit, a due date, a cost
# estimate), and numbers that look like the invoice number (customer, order).

PAGE_1 = [
    "Brennholt Sanitaer AG",
    "Seestrasse 12, 8700 Kusnacht",
    "Invoice no.: BS-26-0417",
    "Invoice date: 2026-10-09",
    "Customer: Ortrud Vanselow",
    "Site contact: Gregor Imhof",
    "Customer no.: K-77310",
    "Cost estimate of 2026-09-20: CHF 1,284.50",
    "Pipe replacement  2  45.00  90.00",
    "Boiler flush  1  120.00  120.00",
    "Radiator valves  3  110.00  330.00",
    "Subtotal page 1, carried forward 540.00",
    "Page 1 of 3",
]
PAGE_2 = [
    "Invoice BS-26-0417",
    "Work completed on 2026-10-02",
    "Brought forward from page 1 540.00",
    "Wall tiles  10  18.50  185.00",
    "Tiler labour  8  64.00  512.00",
    "Sealing and small material  1  47.50  47.50",
    "Carried forward to page 3 1,284.50",
    "Page 2 of 3",
]
PAGE_3 = [
    "Invoice BS-26-0417",
    "Brought forward from page 2 1,284.50",
    "Subtotal before VAT 1,284.50",
    "Total CHF 1,284.50",
    "of which VAT 8.1% 96.20",
    "Deposit received 2026-09-25: CHF 300.00",
    "Invoice date: 2026-10-09",
    "Due date: 2026-11-08",
    "Order no.: BS-26-0471",
    "Customer: Ortrud Vanselow",
    "Signed: Gregor Imhof",
    "Subcontractor: Rohrmeister Frei AG",
    "Payable within 30 days",
    "Page 3 of 3",
]
INVOICE_PAGES = [PAGE_1, PAGE_2, PAGE_3]
SCAN = frozenset({1, 2, 3})  # every page is an image
MIXED = frozenset({2})  # page 2 is an image, pages 1 and 3 are text


@cache
def invoice(scans: frozenset[int] = frozenset()) -> bytes:
    """The invoice as a PDF. A page number in `scans` (from 1) is an image: the page
    has no text layer."""
    out = BytesIO()
    pdf = canvas.Canvas(out, pagesize=A4_POINTS, invariant=1)
    for number, lines in enumerate(INVOICE_PAGES, 1):
        if number in scans:
            image = Image.new("L", (1240, 1754), 255)
            draw = ImageDraw.Draw(image)
            font = ImageFont.load_default(size=26)
            for i, line in enumerate(lines):
                draw.text((70, 70 + 40 * i), line, fill=0, font=font)
            pdf.drawImage(ImageReader(image), 0, 0, *A4_POINTS)
        else:
            pdf.setFont("Helvetica", 10)
            for i, line in enumerate(lines):
                pdf.drawString(50, 800 - 16 * i, line)
        pdf.showPage()
    pdf.save()
    return out.getvalue()


def texts(data: bytes) -> list[str]:
    return [p.text for p in omni.pages(data)]


# The values and the text that a model would copy, from the pages above.
INV: Given = ("BS-26-0417", "Invoice no.: BS-26-0417")
HEAD: Given = ("BS-26-0417", "Invoice BS-26-0417")
DATE: Given = ("2026-10-09", "Invoice date: 2026-10-09")
COMPANY: Given = ("Brennholt Sanitaer AG", "Brennholt Sanitaer AG")
CUSTOMER: Given = ("Ortrud Vanselow", "Customer: Ortrud Vanselow")
TOTAL: Given = (1284.5, "Total CHF 1,284.50")
# a value of another thing, with the true snippet of its page
CUSTOMER_NO: Given = ("K-77310", "Customer no.: K-77310")
ORDER_NO: Given = ("BS-26-0471", "Order no.: BS-26-0471")
ESTIMATE_DATE: Given = ("2026-09-20", "Cost estimate of 2026-09-20: CHF 1,284.50")
DUE_DATE: Given = ("2026-11-08", "Due date: 2026-11-08")
DEPOSIT_DATE: Given = ("2026-09-25", "Deposit received 2026-09-25: CHF 300.00")
DONE_DATE: Given = ("2026-10-02", "Work completed on 2026-10-02")
SUBTOTAL: Given = (540.0, "Subtotal page 1, carried forward 540.00")
BROUGHT_1: Given = (540.0, "Brought forward from page 1 540.00")
BROUGHT_2: Given = (1284.5, "Brought forward from page 2 1,284.50")
CARRIED: Given = (1284.5, "Carried forward to page 3 1,284.50")
SUBTOTAL_3: Given = (1284.5, "Subtotal before VAT 1,284.50")
VAT: Given = (96.2, "of which VAT 8.1% 96.20")
DEPOSIT: Given = (300.0, "Deposit received 2026-09-25: CHF 300.00")
SIGNER: Given = ("Gregor Imhof", "Signed: Gregor Imhof")
SITE_CONTACT: Given = ("Gregor Imhof", "Site contact: Gregor Imhof")
SUBCONTRACTOR: Given = ("Rohrmeister Frei AG", "Subcontractor: Rohrmeister Frei AG")


def row(
    description: str | None, quantity: Any, unit_price: Any, amount: Any
) -> dict[str, Any]:
    return {
        "description": description,
        "quantity": quantity,
        "unit_price": unit_price,
        "amount": amount,
    }


L1 = row("Pipe replacement", 2.0, 45.0, 90.0)
L2 = row("Boiler flush", 1.0, 120.0, 120.0)
L3 = row("Radiator valves", 3.0, 110.0, 330.0)
L4 = row("Wall tiles", 10.0, 18.5, 185.0)
L5 = row("Tiler labour", 8.0, 64.0, 512.0)
L6 = row("Sealing and small material", 1.0, 47.5, 47.5)
SIX = [L1, L2, L3, L4, L5, L6]  # their amounts add up to the total, 1,284.50


def block(lines: list[dict[str, Any]] | None = None, **given: Given) -> dict[str, Any]:
    """The answer for one page of the repair invoice."""
    answer = nothing_on(TYPE)
    for name, (value, snippet) in given.items():
        answer["values"][name] = value
        answer["snippets"][name] = snippet
    answer["values"]["line_items"] = list(lines or [])
    return answer


def only(name: str, given: Given) -> dict[str, Any]:
    """The answer for a page where the model gives one field (and no line)."""
    return block(None, **{name: given})


EMPTY = block()
PERFECT = [
    block(
        [L1, L2, L3],
        invoice_number=INV,
        invoice_date=DATE,
        repair_company=COMPANY,
        customer_name=CUSTOMER,
    ),  # fmt: skip
    block([L4, L5, L6], invoice_number=HEAD),
    block(total=TOTAL),
]


# ------------------------------------------------------------------------ the helpers


def assert_provenance(out: Extraction, data: bytes) -> None:
    """Rule 3, for every field of an `Extraction`: the document, a page of the
    document, a snippet printed on that page or a box of a page with no text layer;
    nothing at 0.8 or more without a snippet on a text layer; one field per name."""
    found = omni.pages(data)
    assert len({f.name for f in out.fields}) == len(out.fields)
    for f in out.fields:
        s = f.source
        assert s.document_id == DOCUMENT_ID
        assert 1 <= s.page <= len(found)
        assert s.snippet or s.box is not None
        page = found[s.page - 1]
        if page.text.strip():
            assert s.snippet and s.box is None
            assert 0 < len(s.snippet) <= omni.MAX_SNIPPET
            assert omni._shown(s.snippet, page.text), (f.name, s.page)
        else:
            width, height = page.size
            assert s.snippet is None and s.box == (0.0, 0.0, width, height)
            assert f.confidence < LOW_CONFIDENCE, "a scan field needs a person"
        if f.confidence >= LOW_CONFIDENCE:
            assert s.snippet and page.text.strip()


def both(data: bytes, *answers: Any) -> Extraction:
    """The same page answers through the document scope (one answer with a block
    per page) and the page scope (one answer per page): the same `Extraction`, with
    its provenance. Gives that `Extraction`."""
    document, stub = by_document(data, KIND, blocks(*answers))
    page, _ = by_page(data, KIND, *answers)
    assert_provenance(document, data)
    assert document.model_dump() == page.model_dump()
    assert len(stub.requests) == 2  # classify, then one call for the document
    return document


def stored(out: Extraction) -> dict[str, tuple[Any, int, float]]:
    """name -> (value, page, confidence)."""
    return {f.name: (f.value, f.source.page, f.confidence) for f in out.fields}


def field(out: Extraction, name: str) -> Any:
    return next(f for f in out.fields if f.name == name)


def assert_a_person_checks(out: Extraction) -> None:
    assert all(f.confidence < LOW_CONFIDENCE for f in out.fields)
    assert out.line_items == []


# -------------------------------------------------------------------- the fixtures


def test_the_fixture_documents_hold_what_the_tests_rely_on() -> None:
    text = texts(invoice())
    for page, lines in zip(text, INVOICE_PAGES, strict=True):
        assert all(line in page for line in lines)
    for number, rows in enumerate([[L1, L2, L3], [L4, L5, L6], []], 1):
        assert all(omni._on_page(line, text[number - 1]) for line in rows)
    assert round(sum(line["amount"] for line in SIX), 2) == TOTAL[0]
    assert [bool(t.strip()) for t in texts(invoice(SCAN))] == [False] * 3
    assert [bool(t.strip()) for t in texts(invoice(MIXED))] == [True, False, True]


def test_a_perfect_answer_is_stored_whole_in_both_scopes() -> None:
    """The control of every test below: what a faithful model gives."""
    out = both(invoice(), *PERFECT)
    assert stored(out) == {
        "invoice_number": ("BS-26-0417", 1, VERIFIED),
        "invoice_date": ("2026-10-09", 1, VERIFIED),
        "repair_company": ("Brennholt Sanitaer AG", 1, VERIFIED),
        "customer_name": ("Ortrud Vanselow", 1, VERIFIED),
        "total": (1284.5, 3, VERIFIED),
    }
    assert out.line_items == SIX


# ----------------------------------------------- 1. a value in the block of a page
#                                                  that does not print it


@pytest.mark.parametrize(
    ("name", "given", "block_number", "page"),
    [
        ("total", TOTAL, 0, None),  # printed on page 3, given in the block of page 1
        ("total", TOTAL, 1, None),
        ("invoice_number", HEAD, 0, None),  # printed on pages 2 and 3, not on page 1
        ("invoice_number", INV, 1, None),  # printed on page 1 only
        ("invoice_number", INV, 2, None),
        ("customer_name", CUSTOMER, 1, None),  # printed on pages 1 and 3, not on 2
        ("customer_name", CUSTOMER, 2, 3),  # page 3 prints it too: stored there
        ("repair_company", SUBCONTRACTOR, 0, None),
    ],
)
def test_a_correct_snippet_copied_from_another_page_is_refused(
    name: str, given: Given, block_number: int, page: int | None
) -> None:
    """The value is right and the snippet is printed, but not on the page of the
    block that gives it: refused, and never moved to the page that prints it. A page
    that prints the same text is a page where the snippet is real, and the field is
    stored with the page of the block."""
    answers = [EMPTY, EMPTY, EMPTY]
    answers[block_number] = only(name, given)
    out = both(invoice(), *answers)
    if page is None:
        assert out.fields == []
    else:
        assert stored(out)[name][1] == page


def test_a_whole_answer_shifted_by_one_page_stores_no_wrong_page() -> None:
    """The model puts the content of page k in the block of page k+1 (and the last
    block is empty), or one block early."""
    later = both(invoice(), EMPTY, PERFECT[0], PERFECT[1])
    assert {f.name for f in later.fields} == {"invoice_number"}
    assert stored(later)["invoice_number"][1:] == (3, VERIFIED)  # the header, page 3
    assert later.line_items == []  # rows 1 to 3 are not on page 2
    earlier = both(invoice(), PERFECT[1], PERFECT[2], EMPTY)
    assert earlier.fields == []  # no snippet is printed on the page of its block
    assert earlier.line_items == []


def test_a_snippet_that_spans_the_page_break_is_refused_in_both_blocks() -> None:
    """The end of page 1 and the top of page 2 are not one text: a snippet made of
    both is printed on no page."""
    spanning = ("BS-26-0417", "Page 1 of 3\nInvoice BS-26-0417")
    assert omni._shown(spanning[1], "\n".join(texts(invoice())))  # joined: it is there
    for index in (0, 1):
        answers = [EMPTY, EMPTY, EMPTY]
        answers[index] = only("invoice_number", spanning)
        assert both(invoice(), *answers).fields == []


@pytest.mark.parametrize(
    ("name", "value", "snippet"),
    [
        ("invoice_number", "BS-26-0417", "Invoice nr. BS-26-0417"),  # printed nowhere
        ("invoice_number", "BS-26-0471", "Invoice no.: BS-26-0417"),  # not the value
        ("total", 1284.5, "Total CHF 1,284.00"),
        ("total", 1284.5, "Total EUR 1,284.50"),
        ("total", 284.5, "284.50"),  # cuts the number "1,284.50"
        ("invoice_date", "2026-10-10", "Invoice date: 2026-10-09"),
        ("repair_company", "Brennholt Sanitaer", "Rohrmeister Frei AG"),
    ],
)
def test_a_snippet_that_is_not_printed_or_does_not_hold_the_value_is_refused(
    name: str, value: Any, snippet: str
) -> None:
    out = both(invoice(), EMPTY, EMPTY, only(name, (value, snippet)))
    assert name not in stored(out)
    out = both(invoice(), only(name, (value, snippet)), EMPTY, EMPTY)
    assert name not in stored(out)


# ------------------------------------- 2. the safeguards of #125 read the blocks too


@pytest.mark.parametrize(
    ("name", "given", "block_number"),
    [
        ("invoice_number", CUSTOMER_NO, 0),
        ("invoice_number", ORDER_NO, 2),
        ("invoice_date", DUE_DATE, 2),
        ("invoice_date", ESTIMATE_DATE, 0),
        ("invoice_date", DEPOSIT_DATE, 2),
        ("invoice_date", DONE_DATE, 1),
        ("total", SUBTOTAL, 0),
        ("total", BROUGHT_1, 1),
        ("total", BROUGHT_2, 2),
        ("total", CARRIED, 1),
        ("total", SUBTOTAL_3, 2),
        ("total", VAT, 2),
        ("total", DEPOSIT, 2),
    ],
    ids=lambda v: v[1][:18] if isinstance(v, tuple) else str(v),
)
def test_a_true_snippet_with_the_wrong_label_is_stored_at_half(
    name: str, given: Given, block_number: int
) -> None:
    """The value and the snippet are true and on the page; the words in front of the
    value name another thing. The field is stored with its page and the snippet of
    the model at 0.5, so a person checks it. Never 0.9."""
    answers = [EMPTY, EMPTY, EMPTY]
    answers[block_number] = only(name, given)
    out = both(invoice(), *answers)
    assert stored(out)[name] == (given[0], block_number + 1, UNVERIFIED)
    assert field(out, name).source.snippet == given[1]


def test_a_label_of_another_page_never_verifies_a_value() -> None:
    """Page 1 prints 1,284.50 as a cost estimate; page 3 prints it as the total. The
    label check reads the text of the page of the block: the "Total" of page 3 does
    not verify a value given in the block of page 1."""
    for snippet in (
        "CHF 1,284.50",
        "1,284.50",
        "Cost estimate of 2026-09-20: CHF 1,284.50",
    ):
        out = both(invoice(), block(total=(1284.5, snippet)), EMPTY, EMPTY)
        assert stored(out) == {"total": (1284.5, 1, UNVERIFIED)}, snippet


@pytest.mark.parametrize("placeholder", ["Not answerable", "n/a", "null", "unknown"])
def test_a_placeholder_is_not_stored_and_makes_no_conflict(placeholder: str) -> None:
    holder: Given = (placeholder, placeholder)
    first = both(
        invoice(), block(invoice_number=holder), block(invoice_number=HEAD), EMPTY
    )
    assert stored(first) == {"invoice_number": ("BS-26-0417", 2, VERIFIED)}
    alone = both(invoice(), block(invoice_number=holder), EMPTY, EMPTY)
    assert alone.fields == []


# --------------------------------------------------------------------- 3. conflicts


def test_a_running_header_given_in_every_block_is_stored_once_without_a_conflict() -> (
    None
):
    out = both(
        invoice(),
        block(invoice_number=INV),
        block(invoice_number=HEAD),
        block(invoice_number=HEAD),
    )
    assert stored(out) == {"invoice_number": ("BS-26-0417", 1, VERIFIED)}
    assert field(out, "invoice_number").source.snippet == INV[1]


CONFLICTS = [
    # name, (the first block, its value), (the later block, its value)
    ("invoice_number", (0, INV), (2, ORDER_NO)),  # right first
    ("invoice_number", (0, CUSTOMER_NO), (1, HEAD)),  # wrong first
    ("invoice_date", (0, DATE), (2, DUE_DATE)),
    ("invoice_date", (0, ESTIMATE_DATE), (2, DATE)),
    ("customer_name", (0, CUSTOMER), (2, SIGNER)),
    ("customer_name", (0, SITE_CONTACT), (2, CUSTOMER)),
    ("total", (0, SUBTOTAL), (2, TOTAL)),
    ("total", (1, CARRIED), (2, VAT)),
]


@pytest.mark.parametrize(
    ("name", "first", "later"),
    CONFLICTS,
    ids=[f"{c[0]}-{i}" for i, c in enumerate(CONFLICTS)],
)
def test_two_values_in_two_blocks_keep_the_first_at_half(
    name: str, first: tuple[int, Given], later: tuple[int, Given]
) -> None:
    answers = [EMPTY, EMPTY, EMPTY]
    for index, given in (first, later):
        answers[index] = only(name, given)
    out = both(invoice(), *answers)
    assert stored(out)[name] == (first[1][0], first[0] + 1, UNVERIFIED)


def test_the_first_value_refused_at_its_source_still_counts_for_the_conflict() -> None:
    """Block 1 gives another date with an invented snippet: not stored. Block 3 gives
    the right date: stored, but at 0.5, because two values were given."""
    invented = ("2026-09-20", "Date: 2026-09-20")  # printed nowhere
    out = both(invoice(), block(invoice_date=invented), EMPTY, block(invoice_date=DATE))
    assert stored(out) == {"invoice_date": ("2026-10-09", 3, UNVERIFIED)}


def test_a_conflict_the_model_leaves_out_is_not_seen_document_only_known_limit() -> (
    None
):
    """Page 1 prints a subtotal of 540.00 that a model reading page 1 alone would
    give as the total, and the reader would then see the conflict with page 3. In the
    document call the model sees every page and can give one value only (it leaves
    the subtotal out, or it copies one value into every block): the reader sees one
    value and stores it at 0.9. The two answers below give the same `Extraction` in
    both scopes; only the document call lets the model make that choice, so this is
    a risk of the document scope."""
    seen = both(invoice(), only("total", SUBTOTAL), EMPTY, only("total", TOTAL))
    assert stored(seen)["total"] == (540.0, 1, UNVERIFIED)
    left_out = both(invoice(), EMPTY, EMPTY, only("total", TOTAL))
    assert stored(left_out)["total"] == (1284.5, 3, VERIFIED)


# --------------------------------------------------------------------------- 4. scans

FIELDS = [
    ("invoice_number", INV),
    ("invoice_date", DATE),
    ("repair_company", COMPANY),
    ("customer_name", CUSTOMER),
    ("total", TOTAL),
]


@pytest.mark.parametrize("block_number", [0, 1, 2])
@pytest.mark.parametrize(("name", "given"), FIELDS, ids=[n for n, _ in FIELDS])
def test_on_a_scan_a_value_gets_the_page_of_its_block_at_half_known_limit(
    name: str, given: Given, block_number: int
) -> None:
    """Nothing can check the page of a value on a scan: the page of the block is the
    claim of the model, stored as the whole page with no snippet, at 0.5, whichever
    block gives it (even a block of a page where the value is not). A risk of the
    document scope: in the page scope the page is the page of the call."""
    answers = [EMPTY, EMPTY, EMPTY]
    answers[block_number] = only(name, given)
    out = both(invoice(SCAN), *answers)
    assert stored(out) == {name: (given[0], block_number + 1, UNVERIFIED)}
    f = field(out, name)
    assert f.source.snippet is None and f.source.box is not None


def test_in_a_mixed_document_the_text_blocks_verify_and_the_scan_block_gives_half() -> (
    None
):
    text_first = both(
        invoice(MIXED), PERFECT[0], block(invoice_number=HEAD), PERFECT[2]
    )
    assert stored(text_first)["invoice_number"] == ("BS-26-0417", 1, VERIFIED)
    assert stored(text_first)["total"] == (1284.5, 3, VERIFIED)
    scan_only = both(invoice(MIXED), EMPTY, block(invoice_number=HEAD), EMPTY)
    assert stored(scan_only) == {"invoice_number": ("BS-26-0417", 2, UNVERIFIED)}
    assert field(scan_only, "invoice_number").source.box is not None


def test_a_scan_block_that_gives_a_line_empties_the_list_and_marks_the_total() -> None:
    out = both(invoice(MIXED), *PERFECT)
    assert out.line_items == []
    assert stored(out)["total"] == (1284.5, 3, UNVERIFIED)
    assert stored(out)["customer_name"][2] == VERIFIED  # the other fields stay


# ---------------------------------------------------------------------- 5. the lines


@pytest.mark.parametrize(
    "line",
    [
        row("Pipe replacement", 2.0, 45.0, 91.0),  # an amount that is not printed
        row("Pipe replacement", 2.0, 46.0, 90.0),
        row("Pipe replacement and cleaning", 2.0, 45.0, 90.0),
        row("Wall tiles", 10.0, 18.5, 185.0),  # a line of page 2 in the block of page 1
        row(None, None, None, 1285.5),  # an amount that no page prints
    ],
)
def test_a_line_that_is_not_on_its_page_empties_the_list_and_marks_the_total(
    line: dict[str, Any],
) -> None:
    answers = [
        block([L1, L2, L3, line], invoice_number=INV, customer_name=CUSTOMER),
        block([L4, L5, L6]),
        block(total=TOTAL),
    ]
    out = both(invoice(), *answers)
    assert out.line_items == []
    assert stored(out)["total"] == (1284.5, 3, UNVERIFIED)
    assert stored(out)["invoice_number"] == ("BS-26-0417", 1, VERIFIED)
    assert stored(out)["customer_name"][2] == VERIFIED


def test_the_rows_in_the_blocks_of_the_wrong_pages_are_refused() -> None:
    """The right rows, shifted by one block: each row is on the page before."""
    out = both(invoice(), EMPTY, block([L1, L2, L3]), block([L4, L5, L6], total=TOTAL))
    assert out.line_items == []
    assert stored(out)["total"][2] == UNVERIFIED


# ---------------------------------------------- 6. missing blocks and failed answers


@pytest.mark.parametrize("missing", [0, 1, 2])
def test_a_missing_page_block_leaves_every_stored_field_below_08_and_no_line(
    missing: int,
) -> None:
    answers: list[Any] = list(PERFECT)
    answers[missing] = None
    out = both(invoice(), *answers)
    assert_a_person_checks(out)
    every = {
        "invoice_number",
        "invoice_date",
        "repair_company",
        "customer_name",
        "total",
    }
    expected = {
        0: {"invoice_number", "total"},  # the header of page 2 and the total
        1: every,
        2: every - {"total"},
    }
    assert set(stored(out)) == expected[missing]


def test_a_document_with_a_missing_block_cannot_go_straight_through() -> None:
    """The routing reads the confidences: one missing block gives a field below 0.8,
    so the claim goes to a person. The same claim with the perfect answer has no
    low-confidence reason (the control). No outcome is a rejection."""

    def route_with(out: Extraction) -> tuple[Outcome, list[str]]:
        document = Document(
            id=DOCUMENT_ID,
            file="absent.pdf",
            document_type=out.document_type.value,
            fields=out.fields,
            line_items=out.line_items,
        )
        claim = travel_claim(documents=[*travel_documents(), document])
        return route(claim, [], WORKFLOWS["travel"])

    _, control_reasons = route_with(both(invoice(), *PERFECT))
    assert not any("low confidence" in r for r in control_reasons)
    for missing in range(3):
        answers: list[Any] = list(PERFECT)
        answers[missing] = None
        outcome, reasons = route_with(both(invoice(), *answers))
        assert outcome == Outcome.handler_review
        assert any("low confidence" in r for r in reasons)
    assert {o.value for o in Outcome} == {
        "straight_through",
        "handler_review",
        "investigation",
    }


def twice() -> str:
    """The JSON of a good answer with the key "page_1" a second time at the end."""
    one, two, three, again = (json.dumps(b) for b in (*PERFECT, EMPTY))
    return f'{{"page_1": {one}, "page_2": {two}, "page_3": {three}, "page_1": {again}}}'


def cut_answer() -> str:
    """A good answer without its last 60 characters: its JSON does not close."""
    return json.dumps(blocks(*PERFECT))[:-60]


FAILED = [
    ("not json", "this is not json"),
    ("empty", ""),
    ("cut", cut_answer()),
    ("cut, and marked length", finished(cut_answer(), "length")),
    ("a list", json.dumps([PERFECT[0]])),
    ("page_1 twice", twice()),
]


@pytest.mark.parametrize(("name", "reply"), FAILED, ids=[n for n, _ in FAILED])
def test_a_failed_document_answer_gives_no_field_no_line_and_no_exception(
    name: str, reply: Any
) -> None:
    out, stub = by_document(invoice(), KIND, reply)
    assert out.document_type == TYPE and out.fields == [] and out.line_items == []
    assert len(stub.requests) == 2, "no second call, no call per page"


@pytest.mark.parametrize("status", [400, 401, 404])
def test_a_client_error_ends_the_document_call_at_once(status: int) -> None:
    stub = Model({"document_type": KIND}, status)
    out = stub.scoped("document").extract(doc(3), invoice(), "travel")
    assert out.fields == [] and len(stub.requests) == 2


def test_a_failed_call_is_the_same_as_a_document_that_prints_nothing_known_limit() -> (
    None
):
    """`Extraction` has no "not read": a document call that fails gives a document
    with no field and no line, exactly the extraction of a document whose every page
    holds nothing. One failed call loses every page; in the page scope this needs a
    failure of every page call."""
    stub = Model({"document_type": KIND}, 500, 500, 500)
    failed = stub.scoped("document").extract(doc(3), invoice(), "travel")
    empty = both(invoice(), EMPTY, EMPTY, EMPTY)
    assert failed.model_dump() == empty.model_dump()
    assert failed.fields == [] and failed.line_items == []
