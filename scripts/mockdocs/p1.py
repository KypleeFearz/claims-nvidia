"""P1, three difficult documents of issue #22 (Nemotron Parse): a dark phone photo, a
scan with a rubber stamp over the total, and a scan of three pages with 12 lines.

Each one is a kit or MP1 document made harder with `hard.py`. The answer key is the key
of the source, with `variant` and `source_document` added: the values do not change.
The stamp says only "RECEIVED": it adds no value that competes with a field.

Run: cd backend && uv run python ../scripts/generate_mock_documents.py [out_dir]
The set goes to `<out_dir>/p1`. It is not part of the kit (`demo.NOT_KIT`). `out` is
the mock folder that already holds the kit and `mp1/`: the sources are read there.
"""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
from PIL import Image, ImageDraw, ImageFont

from . import hard
from .n1 import write_json

PURPOSE = (
    "Difficult documents of issue #22 for the Nemotron Parse reader: a dark phone "
    "photo, a scan with a stamp over the total, a three-page scan with a long table."
)
SCALE = hard.DPI / 72


def stamp_over(pdf: Path, text: str) -> Callable[[Image.Image], Image.Image]:
    """A semi-transparent, turned rubber stamp, centred on `text` of the page."""
    doc = pdfium.PdfDocument(str(pdf))
    try:
        page = doc[0]
        found = page.get_textpage().search(text).get_next()
        assert found is not None, f"{text!r} is not on the page"
        first, count = found
        boxes = [page.get_textpage().get_charbox(i) for i in (first, first + count - 1)]
        height = page.get_height()
    finally:
        doc.close()
    cx = (boxes[0][0] + boxes[1][2]) / 2 * SCALE
    cy = (height - (boxes[0][1] + boxes[0][3]) / 2) * SCALE - 6

    def mark(page_image: Image.Image) -> Image.Image:
        w, h = 250, 66
        layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        g = ImageDraw.Draw(layer)
        ink = (150, 30, 60, 165)
        g.rounded_rectangle((3, 3, w - 4, h - 4), 12, outline=ink, width=5)
        g.text(
            (w / 2, h / 2),
            "RECEIVED",
            fill=ink,
            font=ImageFont.load_default(44),
            anchor="mm",
        )
        layer = layer.rotate(-5, Image.Resampling.BICUBIC, expand=True)
        rgba = page_image.convert("RGBA")
        rgba.alpha_composite(
            layer, (int(cx - layer.width / 2), int(cy - layer.height / 2))
        )
        return rgba.convert("RGB")

    return mark


def generate_p1(out: Path) -> None:
    """Writes the three documents, their answer keys and `manifest.json` into
    `<out>/p1`."""
    folder = out / "p1"
    folder.mkdir(parents=True, exist_ok=True)
    lukas = "kit-lukas-clean/medical-invoice.pdf"
    quote = "kit-anna-theft/repair-quote.pdf"
    invoice = "mp1/mp1-01-repair-invoice-carried-forward.pdf"
    dark, stamped, long = (
        "p1-01-medical-invoice-low-light.jpg",
        "p1-02-repair-quote-stamp-scan.pdf",
        "p1-03-repair-invoice-long-table-scan.pdf",
    )
    hard.photo(out / lukas, folder / dark, 31, exposure=0.5, noise=12)
    stamp = stamp_over(out / quote, "2,640.00")
    hard.scan(out / quote, folder / stamped, 32, 0.8, mark=stamp)
    hard.scan_pages(out / invoice, folder / long, [33, 34, 35], [0.5, -0.6, 0.4])
    documents: list[dict[str, Any]] = []
    for file, source, kind, case, pages in (
        (dark, lukas, "photo", "low_light", 1),
        (stamped, quote, "scan", "stamp_over_total", 1),
        (long, invoice, "scan", "long_table", 3),
    ):
        key = json.loads(
            (out / source).with_suffix(".expected.json").read_text("utf-8")
        )
        key["variant"], key["source_document"] = kind, source
        write_json((folder / file).with_suffix(".expected.json"), key)
        documents.append(
            {
                "file": file,
                "document_type": key["document_type"],
                "kind": kind,
                "case": case,
                "source_document": source,
                "pages": pages,
            }
        )
    write_json(
        folder / "manifest.json",
        {"set": "p1", "issue": 22, "purpose": PURPOSE, "documents": documents},
    )
