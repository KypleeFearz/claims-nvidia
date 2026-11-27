"""The generator of the MP1 set (issue #126) gives the committed files, and what it
prints is what the answer keys say.

What the tests of the scans can and cannot prove. The two scans are images: nothing
here reads them as text. The ground truth of a scan is its SYNTHETIC SOURCE, the
strings that the generator printed on each page before the page was made into an
image (`build` returns them). The key is held against those strings (a snippet is a
part of one string of its page, each cell of a line is a string). Then each committed
scan page is compared with the page that the generator makes now, by pixels, with the
tolerance of the kit (`test_mock_documents.py`: the mean grey level of a picture
reduced to 1/8, under 3 of 255). A pixel check sees the layout, the page order and a
missing block; it does NOT see one changed word. Nothing here proves that a reader
can read the scan.
"""

import importlib
import json
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageChops, ImageStat
from pypdf import PdfReader

from tests.test_mock_documents import TOLERANCE
from tests.test_mp1_dataset import MP1, SCAN_STEMS, STEMS, key_of, mp1_module

SCANS = [f"{s}.pdf" for s in SCAN_STEMS]
Made = tuple[Path, dict[str, list[list[str]]]]


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory) -> Made:
    """One run of the generator: the folder, and the strings printed on each page."""
    folder = tmp_path_factory.mktemp("mp1")
    return folder, mp1_module().build(folder)


# ============================================================ the bytes of the files


def test_a_scan_of_several_pages_treats_a_page_as_the_scan_of_the_kit_does(
    tmp_path: Path,
) -> None:
    """`scan_pages` repeats the recipe of `hard.scan` (which the kit and N1 use and
    which must not change). For a PDF of one page, the same seed and the same angle
    give the same bytes: a later change of one recipe and not of the other fails
    here."""
    mp1_module()  # puts `scripts` on the path
    hard = importlib.import_module("mockdocs.hard")
    pdfdoc = importlib.import_module("mockdocs.pdfdoc")
    source = tmp_path / "source.pdf"
    page = pdfdoc.Doc(source, "One page", "receipt")
    page.text(pdfdoc.MARGIN, pdfdoc.H - 100, "A line of text, 1,234.50")
    page.save()
    hard.scan(source, tmp_path / "one.pdf", 4711, 0.7)
    hard.scan_pages(source, tmp_path / "many.pdf", [4711], [0.7])
    assert (tmp_path / "one.pdf").read_bytes() == (tmp_path / "many.pdf").read_bytes()


def test_the_text_pdfs_the_keys_and_the_manifest_are_the_committed_bytes(
    made: Made,
) -> None:
    folder, _ = made
    committed = sorted(p.name for p in MP1.iterdir())
    assert sorted(p.name for p in folder.iterdir()) == committed
    exact = [n for n in committed if n not in SCANS]
    assert len(exact) == 6 + 8 + 1  # text PDFs, keys of the eight, the manifest
    for name in exact:
        assert (folder / name).read_bytes() == (MP1 / name).read_bytes(), name


def picture(pdf: Path, index: int) -> Image.Image:
    """The grey picture of page `index` (from 0) of a scan."""
    img = PdfReader(pdf).pages[index].images[0].image
    assert img is not None
    return img.convert("L")


def distance(a: Image.Image, b: Image.Image) -> float:
    """The mean grey level of the difference of two pictures reduced to 1/8; a
    different size is as far as it can be."""
    if a.size != b.size:
        return 255.0
    small = (a.width // 8, a.height // 8)
    diff = ImageChops.difference(
        a.resize(small, Image.Resampling.BOX), b.resize(small, Image.Resampling.BOX)
    )
    return float(ImageStat.Stat(diff).mean[0])


@pytest.mark.parametrize("file", SCANS)
def test_a_scan_matches_the_committed_file_page_by_page_up_to_the_jpeg_codec(
    file: str, made: Made
) -> None:
    folder, _ = made
    assert b"Exif" not in (folder / file).read_bytes()
    pages = len(PdfReader(MP1 / file).pages)
    assert len(PdfReader(folder / file).pages) == pages
    for i in range(pages):
        assert distance(picture(folder / file, i), picture(MP1 / file, i)) < TOLERANCE
    # the comparison can fail: the next page of the same scan is far away
    assert distance(picture(folder / file, 0), picture(MP1 / file, 1)) >= TOLERANCE


def test_the_json_files_have_unix_line_ends_and_hold_only_ascii() -> None:
    paths = sorted(MP1.glob("*.json"))
    assert len(paths) == 8 + 1
    for path in paths:
        data = path.read_bytes()
        assert b"\r" not in data, path.name
        assert data.isascii(), path.name
        assert json.loads(data)  # and it is JSON


# ================================================== the key against the source text


def source_problems(key: dict[str, Any], pages: list[list[str]]) -> list[str]:
    """The key against the printed strings of each page, in drawing order (what
    `mp1.build` returns). A snippet or an evidence text is a part of ONE string; a
    cell of a table is a string of its own."""
    out: list[str] = []
    if len(pages) != key["pages"]:
        out.append(f"page count: {len(pages)} source pages, {key['pages']} in the key")
        return out

    def part_of_one(text: str, p: int) -> bool:
        return 1 <= p <= len(pages) and any(text in s for s in pages[p - 1])

    def a_cell(text: str, p: int) -> bool:
        return 1 <= p <= len(pages) and any(s.strip() == text for s in pages[p - 1])

    for f in key["fields"]:
        if f["value"] is None:
            continue
        evidence = f.get("page_snippets") or {str(f["page"]): f["snippet"]}
        for p, text in sorted(evidence.items(), key=lambda kv: int(kv[0])):
            if not part_of_one(text, int(p)):
                out.append(f"{f['name']}: {text!r} is not in one string of page {p}")
    for i, (line, p) in enumerate(
        zip(key["line_items"], key["line_pages"], strict=True), 1
    ):
        for name, value in line.items():
            if isinstance(value, str):
                cell = value
            elif name == "quantity":
                cell = str(value)
            else:
                cell = f"{value:,.2f}"  # 2 decimals, "," for thousands, the sign
            if not a_cell(cell, p):
                out.append(f"line {i}: the {name} {cell!r} is not a cell of page {p}")
    return out


@pytest.mark.parametrize("stem", STEMS)
def test_the_key_of_each_document_is_true_of_its_printed_strings(
    stem: str, made: Made
) -> None:
    _, printed = made
    assert source_problems(key_of(stem), printed[f"{stem}.pdf"]) == []


@pytest.mark.parametrize("stem", SCAN_STEMS)
def test_the_scan_pages_hold_every_value_of_the_key_in_their_source(
    stem: str, made: Made
) -> None:
    """Ground truth of a scan: value, key page and accepted pages, from the source."""
    _, printed = made
    pages = printed[f"{stem}.pdf"]
    for f in key_of(stem)["fields"]:
        if f["value"] is None:
            continue
        accepted = f.get("accepted_pages") or [f["page"]]
        holding = [
            n
            for n, strings in enumerate(pages, 1)
            if any(f["snippet"] in s for s in strings)
        ]
        assert holding == accepted, (stem, f["name"])


def test_the_key_check_names_a_snippet_a_cell_and_a_page_count_of_a_wrong_source(
    made: Made,
) -> None:
    _, printed = made
    stem, file = SCAN_STEMS[0], SCANS[0]
    key = key_of(stem)
    assert source_problems(key, printed[file]) == []
    # a scan whose source has another word on page 3
    changed = [list(page) for page in printed[file]]
    changed[2] = [s.replace("1,893.00", "1,983.00") for s in changed[2]]
    found = source_problems(key, changed)
    assert any("refund_received" in p and "page 3" in p for p in found), found
    # a line that is not a cell of its page
    wrong = key_of(stem)
    wrong["line_items"][1]["amount"] = -859.0
    assert any(
        "not a cell of page 2" in p for p in source_problems(wrong, printed[file])
    )
    # a page missing from the source
    assert any("page count" in p for p in source_problems(key, printed[file][:2]))
