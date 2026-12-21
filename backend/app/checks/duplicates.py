"""Duplicate documents across claims (issue #30): an offline candidate.

`find_duplicates` compares the documents that it gets, pair by pair, and says which
pairs look like the same document. It reads no Store and no file: the caller gives
the bytes and the stored fields, each document once, each with its own id. It gives
no points and no outcome.

A match is a fact for a handler, not a finding against a customer. The same police
report can belong to two claims of one event. A match names a document of another
claim: it is never for the customer panel.

Four levels, one per kind of evidence:
- `exact`: the two files have the same bytes. Known when a file arrives.
- `potential`: two invoices have the same identity, and each value that says so
  has enough confidence. Known only after the extraction.
- `insufficient`: an invoice number is the same, but too little is sure to call it
  one invoice: a value is missing, has low confidence, or says something else.
- `experimental`: two damage photos have almost the same picture hash. Off by
  default: the method was measured on drawings only.
"""

import hashlib
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from io import BytesIO
from itertools import combinations
from typing import Any, Literal

from PIL import Image, ImageOps

from app.fraud.routing import LOW_CONFIDENCE
from app.models import ExtractedField

Level = Literal["exact", "potential", "insufficient", "experimental"]
Method = Literal["file", "invoice", "image"]

# the field that names who wrote an invoice (the same two as in checks/history.py)
ISSUER_FIELDS = ("repair_company", "provider")

# The picture hash compares damage photos only. Photos of two different paper
# documents give almost the same hash: a white page on a table.
PHOTO_TYPE = "damage_photo"
HASH_SIDE = 8  # 8 x 8 = 64 bits
# Measured on the mock damage photos: a smaller or re-saved copy differs in 0 to 5
# bits, two different photos in 14 or more.
MAX_DISTANCE = 8
# A plain picture (a wall of one colour, a black screen) has no shape to compare:
# all such pictures get the same hash. A photo with less than this range of grey
# levels (of 255) in its small copy is not compared. A first guess: the mock damage
# photos have 104 or more, a wall of one colour has 0. No real photo was measured.
MIN_CONTRAST = 32


@dataclass(frozen=True)
class Item:
    """One document of one claim: its bytes, its type and its fields as the reader
    stored them (`Document.fields`)."""

    claim_id: str
    document_id: str
    data: bytes
    document_type: str = "unknown"
    fields: Sequence[ExtractedField] = ()


@dataclass(frozen=True)
class Match:
    level: Level
    method: Method
    first: str  # document ids, in the order of the input
    second: str
    same_claim: bool
    reason: str  # what was seen, in plain words
    # For an invoice match only. The facts ("date", "total") that both documents
    # hold with enough confidence and that are not the same:
    differs: tuple[str, ...] = ()
    # The evidence: the compared fields of each document, as stored (value,
    # confidence and source).
    first_fields: tuple[ExtractedField, ...] = ()
    second_fields: tuple[ExtractedField, ...] = ()


@dataclass(frozen=True)
class _Facts:
    """What is compared, read once per document. A value that cannot be read is
    missing: it never counts as different."""

    item: Item
    # From the bytes alone, so known when the file arrives. None for an empty file.
    sha256: str | None
    # From the bytes and the type, so known after the classification: the hash of a
    # damage photo. None for all other files, and when the photo method is off.
    picture: int | None
    # From the stored fields, so known only after the extraction, and to read again
    # when a field changes: "number", "issuer", "date", "total" of an invoice, each
    # as the value to compare and the field that holds it. A fact that was not read
    # is not there.
    invoice: Mapping[str, tuple[object, ExtractedField]]


def _words(value: object) -> list[str]:
    """The words of a text, in one case and with no marks. Not a text: no word."""
    return re.findall(r"[^\W_]+", value.casefold()) if isinstance(value, str) else []


def _number(value: object) -> str | None:
    """`ZI-2026-0652` is `zi 2026/0652`: only the case and the kind of mark between
    the groups are ignored. The marks keep their place: `2026-1-15` is not
    `2026-11-5`, and `A-12` is not `A12`. Leading zeros stay. A number has a digit:
    `N/A` is none."""
    key = "-".join(_words(value))
    return key if any(c.isdigit() for c in key) else None


def _name(value: object) -> str | None:
    """An issuer: `Zanetti Impianti S.A.` is `ZANETTI IMPIANTI SA`."""
    return "".join(_words(value)) or None


def _day(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _amount(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        return float(value) if math.isfinite(value) else None
    except OverflowError:  # an int too large for a float
        return None


# What is compared on an invoice: the fact, the fields that can hold it and how to
# read the value.
INVOICE_FACTS = (
    ("number", ("invoice_number",), _number),
    ("issuer", ISSUER_FIELDS, _name),
    ("date", ("invoice_date",), _day),
    ("total", ("total",), _amount),
)


def _invoice(item: Item) -> dict[str, tuple[object, ExtractedField]]:
    """The first field of a name counts, as in checks/rules.py."""
    first: dict[str, ExtractedField] = {}
    for f in item.fields:
        first.setdefault(f.name, f)
    found: dict[str, tuple[object, ExtractedField]] = {}
    for fact, names, read in INVOICE_FACTS:
        for name in names:
            key = read(first[name].value) if name in first else None
            if key is not None:
                found[fact] = (key, first[name])
                break
    return found


def _picture_hash(item: Item) -> int | None:
    """A difference hash: one bit per pixel of a small grey copy, set when the
    pixel is brighter than its right neighbour. A new size or a new JPEG quality
    changes few bits. A crop or a rotation changes many."""
    if item.document_type != PHOTO_TYPE:
        return None
    try:
        with Image.open(BytesIO(item.data)) as picture:
            small = ImageOps.exif_transpose(picture).convert("L")
            small = small.resize((HASH_SIDE + 1, HASH_SIDE), Image.Resampling.LANCZOS)
    except Exception:  # not a picture, or a broken one: the check finds nothing
        return None
    pixels, bits = small.tobytes(), 0
    if max(pixels) - min(pixels) < MIN_CONTRAST:
        return None
    for row in range(HASH_SIDE):
        for col in range(HASH_SIDE):
            at = row * (HASH_SIDE + 1) + col
            bits = bits << 1 | (pixels[at] > pixels[at + 1])
    return bits


def _facts(item: Item, photos: bool) -> _Facts:
    return _Facts(
        item=item,
        sha256=hashlib.sha256(item.data).hexdigest() if item.data else None,
        picture=_picture_hash(item) if photos else None,
        invoice=_invoice(item),
    )


def _match(
    a: _Facts, b: _Facts, level: Level, method: Method, reason: str, **more: Any
) -> Match:
    return Match(
        level=level,
        method=method,
        first=a.item.document_id,
        second=b.item.document_id,
        same_claim=a.item.claim_id == b.item.claim_id,
        reason=reason,
        **more,
    )


def _same_file(a: _Facts, b: _Facts) -> Match | None:
    if a.sha256 is None or a.sha256 != b.sha256:
        return None
    reason = f"The two files are identical (SHA-256 {a.sha256[:12]})."
    return _match(a, b, "exact", "file", reason)


def _same_invoice(a: _Facts, b: _Facts, names: tuple[str, str]) -> Match | None:
    """An invoice number belongs to its issuer: two issuers can use the same one.
    One issuer can also use a number again, for example each year. So `potential`
    needs the number, the issuer and one more fact that agrees: the date or the
    total. A total that differs is then said in the reason. Another date is another
    invoice: it never gives `potential`.

    A value below the limit of the routing (`LOW_CONFIDENCE`) needs a person: it
    proves nothing here, and it contradicts nothing. So a scan, where only the
    model says where a value is, gives `insufficient` at most."""
    x, y = a.invoice.get("number"), b.invoice.get("number")
    if x is None or y is None or x[0] != y[0]:
        return None

    def compare(fact: str) -> str:
        p, q = a.invoice.get(fact), b.invoice.get(fact)
        if p is None or q is None:
            return "no"
        if min(p[1].confidence, q[1].confidence) < LOW_CONFIDENCE:
            return "low"
        return "same" if p[0] == q[0] else "other"

    facts = {fact: compare(fact) for fact, _, _ in INVOICE_FACTS}
    if facts["issuer"] == "other":
        return None
    sure = (
        facts["number"] == facts["issuer"] == "same"
        and facts["date"] != "other"
        and "same" in (facts["date"], facts["total"])
    )
    # A key can make two different texts equal. The reason then shows both texts,
    # each with its document, and it says what agrees: the names, not the companies.
    same = f"Same invoice number {x[1].value!r}"
    if x[1].value != y[1].value:
        same += f" (written {y[1].value!r} in {names[1]})"
    if facts["issuer"] == "same":
        p, q = a.invoice["issuer"][1].value, b.invoice["issuer"][1].value
        same += (
            f" and same issuer name {p!r}"
            if p == q
            else " and issuer names that agree when case, marks and spaces are "
            f"ignored ({p!r} in {names[0]}, {q!r} in {names[1]})"
        )
    same += "".join(f" and same {f}" for f in ("date", "total") if facts[f] == "same")
    buts = [f"another {f}" for f in facts if facts[f] == "other"]
    buts += [f"no {f}" for f in facts if facts[f] == "no"]
    low = [f for f in facts if facts[f] == "low"]
    if low:
        buts.append(f"low confidence in the {' and the '.join(low)}")
    return _match(
        a,
        b,
        "potential" if sure else "insufficient",
        "invoice",
        same + (f", but {' and '.join(buts)}" if buts else "") + ".",
        differs=tuple(f for f in facts if facts[f] == "other"),
        first_fields=tuple(f for _, f in a.invoice.values()),
        second_fields=tuple(f for _, f in b.invoice.values()),
    )


def _similar_photo(a: _Facts, b: _Facts) -> Match | None:
    if a.picture is None or b.picture is None:
        return None
    distance = (a.picture ^ b.picture).bit_count()
    if distance > MAX_DISTANCE:
        return None
    bits = HASH_SIDE * HASH_SIDE
    reason = f"The two photos differ in {distance} of {bits} bits of the picture hash."
    return _match(a, b, "experimental", "image", reason)


def find_duplicates(
    items: Sequence[Item],
    *,
    experimental_photos: bool = False,
    names: tuple[str, str] = ("the first document", "the second document"),
) -> list[Match]:
    """At most one match per pair of documents: the first of the file, the invoice
    and, when the caller asks for it, the photo. `names` is how a reason calls the
    two documents of a pair, in the order of the input."""
    pairs = combinations([_facts(i, experimental_photos) for i in items], 2)
    hits = (
        _same_file(a, b) or _same_invoice(a, b, names) or _similar_photo(a, b)
        for a, b in pairs
    )
    return [hit for hit in hits if hit is not None]
