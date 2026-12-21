"""Duplicate documents across claims (issue #30): the rules of `find_duplicates`.

Each test gives two documents and reads the match. The photos are mock files of
the kit. A field is an `ExtractedField`, as a reader stores it: a value, a
confidence and a source.
"""

from datetime import date, datetime
from io import BytesIO

import pytest
from PIL import Image

from app.checks.duplicates import Item, Match, find_duplicates
from app.fraud.routing import LOW_CONFIDENCE
from app.models import ExtractedField, Source
from tests.reader_contract import MOCK

# the two values that the Omni reader writes: the snippet is on the text layer of
# the page, or only the model says where the value is (a scan, a photo)
VERIFIED, UNVERIFIED = 0.9, 0.5

# ------------------------------------------------------------------ the same file


def test_the_same_file_in_two_claims_is_an_exact_match() -> None:
    a = Item("CLM-1", "D-1", b"%PDF-1.7 one invoice")
    b = Item("CLM-2", "D-2", b"%PDF-1.7 one invoice")
    other = Item("CLM-3", "D-3", b"%PDF-1.7 another invoice")

    (match,) = find_duplicates([a, b, other])

    assert (match.level, match.method) == ("exact", "file")
    assert (match.first, match.second, match.same_claim) == ("D-1", "D-2", False)
    assert "identical" in match.reason


def test_a_file_given_twice_in_one_claim_is_marked_as_the_same_claim() -> None:
    a = Item("CLM-1", "D-1", b"the same bytes")
    b = Item("CLM-1", "D-2", b"the same bytes")

    (match,) = find_duplicates([a, b])

    assert (match.level, match.same_claim) == ("exact", True)


def test_two_empty_files_are_not_a_match() -> None:
    assert find_duplicates([Item("CLM-1", "D-1", b""), Item("CLM-2", "D-2", b"")]) == []


# ------------------------------------------------------------------ the same invoice

ZANETTI: dict[str, object] = {
    "invoice_number": "ZI-2026-0652",
    "repair_company": "Zanetti Impianti SA",
    "invoice_date": "2026-11-09",
    "total": 4740.0,
}


def read(
    values: dict[str, object], document_id: str, confidence: dict[str, float]
) -> list[ExtractedField]:
    """The fields of one document. A value of None was not read: no field. Each
    field is verified, but for the names in `confidence`."""
    return [
        ExtractedField(
            name=name,
            value=value,
            confidence=confidence.get(name, VERIFIED),
            source=Source(document_id=document_id, page=1, snippet=str(value)),
        )
        for name, value in values.items()
        if value is not None
    ]


def two_invoices(
    first: dict[str, object], second: dict[str, object], **confidence: float
) -> list[Match]:
    """The matches of two invoices: two different files in two claims.
    `confidence` gives the confidence of a field of the SECOND invoice."""
    return find_duplicates(
        [
            Item("CLM-1", "D-1", b"file 1", "repair_invoice", read(first, "D-1", {})),
            Item(
                "CLM-2",
                "D-2",
                b"file 2",
                "repair_invoice",
                read(second, "D-2", confidence),
            ),
        ]
    )


def test_the_same_invoice_in_another_file_is_a_potential_match() -> None:
    scan = {
        **ZANETTI,
        "invoice_number": "zi 2026/0652",
        "repair_company": "ZANETTI IMPIANTI S.A.",
        "invoice_date": date(2026, 11, 9),
        "total": 4740,
    }

    (match,) = two_invoices(ZANETTI, scan)

    assert (match.level, match.method) == ("potential", "invoice")
    assert "'ZI-2026-0652' (written 'zi 2026/0652' in the second" in match.reason
    names = "'Zanetti Impianti SA' in the first document, 'ZANETTI IMPIANTI S.A.' in"
    assert f"({names} the second document)" in match.reason
    assert "same date and same total" in match.reason


def test_the_same_file_with_the_same_fields_gives_one_exact_match() -> None:
    a = Item("CLM-1", "D-1", b"one file", "repair_invoice", read(ZANETTI, "D-1", {}))
    b = Item("CLM-2", "D-2", b"one file", "repair_invoice", read(ZANETTI, "D-2", {}))

    (match,) = find_duplicates([a, b])

    assert (match.level, match.method) == ("exact", "file")


def test_a_medical_invoice_names_its_issuer_as_provider() -> None:
    praxis: dict[str, object] = {
        "invoice_number": "QM-30741",
        "repair_company": " ",  # a blank field does not hide the other one
        "provider": "Praxis Lindenhof",
        "total": 310.0,
    }

    (match,) = two_invoices(praxis, praxis)

    assert match.level == "potential"
    assert "same issuer name 'Praxis Lindenhof' and" in match.reason  # one spelling


def test_two_issuer_names_with_the_same_key_are_both_shown() -> None:
    """The issuer key ignores the spaces: `AB C AG` is `A BC AG`. The rule stays.
    The reason shows both names and does not say that the issuer is the same."""
    first = {**ZANETTI, "repair_company": "AB C AG"}

    (match,) = two_invoices(first, {**ZANETTI, "repair_company": "A BC AG"})

    assert match.level == "potential"
    assert "issuer names that agree when case, marks and spaces" in match.reason
    assert "'AB C AG' in the first document, 'A BC AG' in the second" in match.reason
    assert "same issuer" not in match.reason


def test_the_same_number_from_two_issuers_is_not_a_match() -> None:
    other = {**ZANETTI, "repair_company": "Keller Sanitär AG"}

    assert two_invoices(ZANETTI, other) == []


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("1840", "001840"),  # leading zeros count
        ("2026-1-15", "2026-11-5"),  # the marks keep their place
        ("N/A", "n/a"),  # a number has a digit
        (None, None),
    ],
)
def test_two_numbers_that_are_not_the_same_number_are_not_a_match(
    one: object, other: object
) -> None:
    first = {**ZANETTI, "invoice_number": one}
    second = {**ZANETTI, "invoice_number": other}

    assert two_invoices(first, second) == []


def test_the_same_number_with_a_missing_issuer_is_insufficient() -> None:
    no_issuer = {**ZANETTI, "repair_company": None}

    (one_side,) = two_invoices(ZANETTI, no_issuer)
    (both_sides,) = two_invoices(no_issuer, no_issuer)

    assert one_side.level == both_sides.level == "insufficient"
    assert "no issuer" in one_side.reason


def test_a_changed_total_on_the_same_invoice_is_a_potential_match() -> None:
    """The case that matters most: the same invoice again, with a higher amount."""
    higher = {**ZANETTI, "total": 4940.0}

    (match,) = two_invoices(ZANETTI, higher)

    assert match.level == "potential"
    assert match.differs == ("total",)
    assert "same date" in match.reason
    assert "another total" in match.reason


def test_another_date_with_the_same_total_is_insufficient() -> None:
    """A number that comes again in another period, for a service with a fixed
    price. The date says when: two verified dates name two invoices."""
    next_year = {**ZANETTI, "invoice_date": "2027-11-09"}

    (match,) = two_invoices(ZANETTI, next_year)

    assert match.level == "insufficient"
    assert match.differs == ("date",)
    assert "same total, but another date" in match.reason


def test_a_number_that_the_issuer_used_again_is_insufficient() -> None:
    """Some issuers start their numbers again each year."""
    next_year = {**ZANETTI, "invoice_date": "2027-02-11", "total": 1310.0}

    (match,) = two_invoices(ZANETTI, next_year)

    assert match.level == "insufficient"
    assert "another date and another total" in match.reason


def test_the_same_number_and_issuer_with_no_other_fact_is_insufficient() -> None:
    bare = {**ZANETTI, "invoice_date": None, "total": None}

    (match,) = two_invoices(ZANETTI, bare)

    assert match.level == "insufficient"
    assert "no date and no total" in match.reason


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("invoice_date", "09.11.2026"),
        ("invoice_date", " "),
        ("invoice_date", 20261109),
        ("total", "4740"),
        ("total", float("nan")),
        ("total", True),
        ("total", 10**400),
    ],
)
def test_a_value_that_cannot_be_read_is_missing_and_not_different(
    name: str, value: object
) -> None:
    (match,) = two_invoices(ZANETTI, {**ZANETTI, name: value})

    assert match.level == "potential"  # the other fact still agrees
    assert "another" not in match.reason


def test_a_date_with_a_time_is_the_same_date() -> None:
    timed = {**ZANETTI, "invoice_date": datetime(2026, 11, 9, 14, 30), "total": None}

    (match,) = two_invoices(ZANETTI, timed)

    assert match.level == "potential"


# ------------------------------------------------------------------ the confidence


@pytest.mark.parametrize("name", ["invoice_number", "repair_company"])
def test_an_unverified_number_or_issuer_gives_no_potential_match(name: str) -> None:
    """A scan: the reader stores what the model said, at 0.5. Every value agrees,
    but nobody checked the one that names the invoice."""
    (match,) = two_invoices(ZANETTI, ZANETTI, **{name: UNVERIFIED})

    assert match.level == "insufficient"
    assert "low confidence" in match.reason


def test_the_limit_is_the_limit_of_the_routing() -> None:
    (at_the_limit,) = two_invoices(ZANETTI, ZANETTI, invoice_number=LOW_CONFIDENCE)
    (below,) = two_invoices(ZANETTI, ZANETTI, invoice_number=LOW_CONFIDENCE - 0.01)

    assert (at_the_limit.level, below.level) == ("potential", "insufficient")


def test_an_unverified_date_alone_does_not_confirm_the_invoice() -> None:
    no_total = {**ZANETTI, "total": None}

    (match,) = two_invoices(ZANETTI, no_total, invoice_date=UNVERIFIED)

    assert match.level == "insufficient"


def test_an_unverified_total_that_differs_is_not_a_conflict() -> None:
    """A misread amount on a scan must not look like a changed invoice."""
    misread = {**ZANETTI, "total": 4749.0}

    (match,) = two_invoices(ZANETTI, misread, total=UNVERIFIED)

    assert match.level == "potential"  # the verified date still agrees
    assert match.differs == ()
    assert "another total" not in match.reason


def test_an_unverified_other_issuer_is_not_a_known_other_issuer() -> None:
    other = {**ZANETTI, "repair_company": "Keller Sanitär AG"}

    (match,) = two_invoices(ZANETTI, other, repair_company=UNVERIFIED)

    assert match.level == "insufficient"


def test_a_match_keeps_the_compared_fields_of_both_documents() -> None:
    """The evidence: each field with its source and its confidence, as stored."""
    (match,) = two_invoices(ZANETTI, {**ZANETTI, "extra": "x"}, total=UNVERIFIED)

    names = ["invoice_number", "repair_company", "invoice_date", "total"]
    assert [f.name for f in match.first_fields] == names
    assert [f.name for f in match.second_fields] == names
    assert {f.source.document_id for f in match.first_fields} == {"D-1"}
    assert {f.source.document_id for f in match.second_fields} == {"D-2"}
    assert match.second_fields[3].confidence == UNVERIFIED


def test_the_first_field_of_a_name_counts() -> None:
    """A reader can give a field twice. As in checks/rules.py, the first counts."""
    twice = [
        *read(ZANETTI, "D-2", {}),
        *read({"invoice_number": "ZI-2026-9999"}, "D-2", {}),
    ]
    items = [
        Item("CLM-1", "D-1", b"file 1", "repair_invoice", read(ZANETTI, "D-1", {})),
        Item("CLM-2", "D-2", b"file 2", "repair_invoice", twice),
    ]

    (match,) = find_duplicates(items)

    assert match.level == "potential"


# ------------------------------------------------------------------ the same photo

BATHROOM = (MOCK / "kit-marco-bathroom" / "damage-photo.jpg").read_bytes()
KITCHEN_1 = (MOCK / "claim-2-property" / "damage-photo-1.jpg").read_bytes()
KITCHEN_2 = (MOCK / "claim-2-property" / "damage-photo-2.jpg").read_bytes()
# photos of two different paper documents
RECEIPT = (
    MOCK / "hard" / "kit-anna-luggage-receipt-jacket-shoes-photo.jpg"
).read_bytes()
REPAIR_INVOICE = (MOCK / "n1" / "n8-repair-invoice-photo.jpg").read_bytes()


def two_photos(first: bytes, second: bytes, kind: str = "damage_photo") -> list[Match]:
    """The matches of two picture files in two claims, with the photo method on."""
    return find_duplicates(
        [Item("CLM-1", "D-1", first, kind), Item("CLM-2", "D-2", second, kind)],
        experimental_photos=True,
    )


def jpeg(picture: Image.Image, **options: object) -> bytes:
    out = BytesIO()
    picture.save(out, "JPEG", **options)
    return out.getvalue()


def smaller_copy(data: bytes) -> bytes:
    """The same picture at half the size, saved again with a low quality."""
    picture = Image.open(BytesIO(data))
    half = picture.resize((picture.width // 2, picture.height // 2))
    return jpeg(half, quality=40)


def stored_on_its_side(data: bytes) -> bytes:
    """What a phone writes: the pixels on their side, and an EXIF note that says
    how to turn them. A viewer shows the same picture as before."""
    picture = Image.open(BytesIO(data))
    note = picture.getexif()
    note[0x0112] = 6  # orientation: turn 90 degrees clockwise to show
    return jpeg(picture.rotate(90, expand=True), exif=note)


def test_photos_are_not_compared_unless_the_caller_asks() -> None:
    """The picture hash is an experiment: it was measured on drawings only."""
    photos = [
        Item("CLM-1", "D-1", BATHROOM, "damage_photo"),
        Item("CLM-2", "D-2", smaller_copy(BATHROOM), "damage_photo"),
    ]

    assert find_duplicates(photos) == []


def test_a_smaller_copy_of_a_damage_photo_is_an_experimental_match() -> None:
    (match,) = two_photos(BATHROOM, smaller_copy(BATHROOM))

    assert (match.level, match.method) == ("experimental", "image")
    assert "of 64" in match.reason


def test_a_photo_stored_on_its_side_by_a_phone_is_an_experimental_match() -> None:
    (match,) = two_photos(BATHROOM, stored_on_its_side(BATHROOM))

    assert (match.level, match.method) == ("experimental", "image")


def test_two_different_damage_photos_are_not_a_match() -> None:
    assert two_photos(KITCHEN_1, KITCHEN_2) == []  # two views of the same damage
    assert two_photos(KITCHEN_1, BATHROOM) == []


def test_two_plain_pictures_are_not_compared() -> None:
    """A wall of one colour or a black screen has no shape: its hash says nothing."""
    white = jpeg(Image.new("L", (400, 300), 240))
    black = jpeg(Image.new("L", (400, 300), 5))

    assert two_photos(white, black) == []


def test_photos_of_paper_documents_are_not_compared_as_pictures() -> None:
    """Two different pages on a table look the same to the picture hash: as damage
    photos they would match. With their own type, they do not."""
    assert two_photos(RECEIPT, REPAIR_INVOICE) != []

    assert two_photos(RECEIPT, REPAIR_INVOICE, kind="repair_invoice") == []


def test_a_damage_photo_that_is_not_a_picture_gives_no_match_and_no_error() -> None:
    assert two_photos(b"%PDF-1.7 a", b"%PDF-1.7 b") == []
