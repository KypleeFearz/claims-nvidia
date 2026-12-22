"""The P1 set (issue #22): a dark phone photo, a scan with a stamp over the total and
a scan of three pages, each made from a kit or MP1 document (`data/mock/p1/`).

The generator needs the kit and MP1 as its sources, so the tests make both in a
temporary folder. Images are compared with the pixel tolerance of the kit. A pixel
check does not prove that a reader can read a document: a person looked at the
pictures (the stamp and the photo must keep every value readable).
"""

import importlib
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageChops, ImageStat
from pypdf import PdfReader

from app.docintel import evaluate
from tests.reader_contract import MOCK
from tests.test_mock_documents import TOLERANCE
from tests.test_mp1_generator import distance, picture

P1 = MOCK / "p1"
SCRIPTS = str(MOCK.parents[1] / "scripts")
PHOTO, STAMP, LONG = (
    "p1-01-medical-invoice-low-light.jpg",
    "p1-02-repair-quote-stamp-scan.pdf",
    "p1-03-repair-invoice-long-table-scan.pdf",
)
SOURCES = {
    PHOTO: "kit-lukas-clean/medical-invoice.pdf",
    STAMP: "kit-anna-theft/repair-quote.pdf",
    LONG: "mp1/mp1-01-repair-invoice-carried-forward.pdf",
}
PAGES = {PHOTO: 1, STAMP: 1, LONG: 3}


def mockdocs(name: str) -> Any:
    if SCRIPTS not in sys.path:
        sys.path.insert(0, SCRIPTS)
    return importlib.import_module(f"mockdocs.{name}")


def contents(folder: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(folder.iterdir())}


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict[str, bytes]]:
    """The kit and MP1 (the sources), then P1 twice: the first run's files, and the
    root folder, which holds the second run's files."""
    root = tmp_path_factory.mktemp("mock")
    mockdocs("kit").generate(root)
    mockdocs("mp1").generate_mp1(root / "mp1")
    mockdocs("p1").generate_p1(root)
    first = contents(root / "p1")
    mockdocs("p1").generate_p1(root)
    return root, first


def image(path: Path, page: int = 0) -> Image.Image:
    return (
        Image.open(path).convert("L") if path.suffix == ".jpg" else picture(path, page)
    )


def test_two_runs_give_the_same_bytes(made: tuple[Path, dict[str, bytes]]) -> None:
    root, first = made
    assert contents(root / "p1") == first


def test_the_committed_files_are_what_the_generator_makes(
    made: tuple[Path, dict[str, bytes]],
) -> None:
    root, _ = made
    committed = sorted(p.name for p in P1.iterdir())
    assert committed == sorted(p.name for p in (root / "p1").iterdir())
    for name in committed:
        if name.endswith(".json"):
            assert (P1 / name).read_bytes() == (root / "p1" / name).read_bytes(), name
    for name, pages in PAGES.items():
        for i in range(pages):
            assert (
                distance(image(P1 / name, i), image(root / "p1" / name, i)) < TOLERANCE
            )
    assert distance(image(P1 / LONG, 0), image(P1 / LONG, 1)) >= TOLERANCE  # can fail


@pytest.mark.parametrize("name", PAGES)
def test_the_key_is_the_key_of_the_source_and_the_file_has_no_text(name: str) -> None:
    key = json.loads((P1 / name).with_suffix(".expected.json").read_text("utf-8"))
    source = json.loads(
        (MOCK / SOURCES[name]).with_suffix(".expected.json").read_text("utf-8")
    )
    kind = "photo" if name.endswith(".jpg") else "scan"
    assert key == {**source, "variant": kind, "source_document": SOURCES[name]}
    if kind == "scan":
        pdf = PdfReader(P1 / name)
        assert len(pdf.pages) == PAGES[name]
        assert not any((page.extract_text() or "").strip() for page in pdf.pages)


def test_the_harness_reads_three_documents_with_their_kinds() -> None:
    docs = evaluate.kit("p1")
    assert [d.id for d in docs] == [f"p1/{n}" for n in PAGES]
    assert [d.key_error for d in docs] == [None] * 3
    assert [d.kind for d in docs] == ["photo", "scan", "scan"]
    manifest = json.loads((P1 / "manifest.json").read_text("utf-8"))
    assert {d["file"]: d["pages"] for d in manifest["documents"]} == PAGES
    assert {d["source_document"] for d in manifest["documents"]} == set(
        SOURCES.values()
    )


def test_the_photo_is_much_darker_than_the_other_photos() -> None:
    def paper(path: Path) -> float:  # the mean grey level of the middle of the page
        img = Image.open(path).convert("L")
        w, h = img.size
        return float(
            ImageStat.Stat(
                img.crop((w * 2 // 5, h * 2 // 5, w * 3 // 5, h * 3 // 5))
            ).mean[0]
        )

    usual = paper(MOCK / "hard" / "kit-anna-luggage-luggage-report-photo.jpg")
    assert usual > 200 and paper(P1 / PHOTO) < usual - 80


def test_the_stamp_changes_the_total_and_nothing_far_from_it(tmp_path: Path) -> None:
    """The same scan with no stamp differs at the total and only there."""
    plain = tmp_path / "plain.pdf"
    mockdocs("hard").scan(MOCK / SOURCES[STAMP], plain, 32, 0.8)
    diff = ImageChops.difference(image(plain), image(P1 / STAMP))
    total = (1000, 780, 1241, 860)  # CHF 2,640.00, at 150 DPI
    near = float(ImageStat.Stat(diff.crop(total)).mean[0])
    far = float(ImageStat.Stat(diff.crop((0, 0, 1241, 700))).mean[0])
    assert near > 5 and far < 1
