"""One statement of the claim against what a photo shows (issue #25, a prototype).
No model: every observation here is invented."""

import itertools
from typing import Any, get_args

import pytest
from pydantic import ValidationError

from app.checks import photo_observation as po
from app.checks.photo_comparison import LASTING, Shown, Statement, Step, compare
from app.checks.photo_explanation import explain

NAMES = ("object", "part", "condition", "damage", "view", "several")
LINKED = Shown("D0", "after_incident", frozenset("s"))
SECOND = Shown("D1", "after_incident", frozenset("s"))

BROKEN_LOCK: Any = ("door", "lock", "damaged", ["broken"], "full", False)
CLEAN_LOCK: Any = ("door", "lock", "no_visible_damage", [], "full", False)
HIDDEN_LOCK: Any = ("door", "lock", "uncertain", [], "hidden", False)
STAIN: Any = ("ceiling", "surface", "damaged", ["stain"], "full", False)
CLEAN_CEILING: Any = ("ceiling", "surface", "no_visible_damage", [], "full", False)
DRY_PIPE: Any = ("pipe", "connection", "no_visible_damage", [], "full", False)
COLOUR = {"kind": "colour", "text": "grey"}
PLACE = {"kind": "position", "text": "above the shelf"}


def photo(
    *parts: Any, n: int = 0, quality: str = "good", room: str = "unclear"
) -> po.Observed:
    entries = [dict(zip(NAMES, p, strict=True), note="invented") for p in parts]
    seen = {"image_kind": "object_or_building", "quality": quality, "room": room}
    answer = po.PhotoObservation.model_validate(seen | {"parts": entries})
    return po.Observed([f"D{n}"], answer)


def unread(n: int = 0) -> po.Observed:
    return po.Observed([f"D{n}"], None)


def visible(thing: str, part: str | None, damage: str, **more: Any) -> Statement:
    facts: dict[str, Any] = {"id": "s", "quote": "q", "fact": "visible"}
    facts |= {"describes": "state", "object": thing, "part": part, "damage": damage}
    return Statement.model_validate(facts | more)


def states(step: Step) -> dict[str, str]:
    return {f.component: f.state for f in step.findings}


LOCK = visible("door", "lock", "broken")
CEILING = visible("ceiling", "surface", "stain")


# ------------------------------------------------------------- the clear results


def test_a_visible_damage_supports_the_statement() -> None:
    step = compare(LOCK, [LINKED], [photo(BROKEN_LOCK)])
    assert (step.comparison, step.coverage) == ("consistent", "complete")
    assert step.evidence == ("D0",)


def test_an_intact_part_contradicts_a_present_break_and_only_a_person_acts() -> None:
    step = compare(LOCK, [LINKED], [photo(CLEAN_LOCK)])
    assert (step.comparison, step.action) == ("inconsistent", "handler_assessment")
    assert "A person must assess it." in explain(LOCK, step)


# ------------------------------------- what must never give a clear contradiction


@pytest.mark.parametrize(
    ("why", "statement", "shown", "seen"),
    [
        ("nothing was reported", LOCK, LINKED, photo()),
        ("another part", LOCK, LINKED, photo(("door", "leaf", *CLEAN_LOCK[2:]))),
        ("hidden", LOCK, LINKED, photo(HIDDEN_LOCK)),
        ("half visible", LOCK, LINKED, photo((*CLEAN_LOCK[:4], "partial", False))),
        ("a poor image", LOCK, LINKED, photo(CLEAN_LOCK, quality="limited")),
        ("two doors", LOCK, LINKED, photo((*CLEAN_LOCK[:5], True))),
        ("no part named", visible("door", None, "broken"), LINKED, photo(CLEAN_LOCK)),
        ("not linked", LOCK, Shown("D0", "after_incident"), photo(CLEAN_LOCK)),
        ("not dated", LOCK, Shown("D0", "unknown", frozenset("s")), photo(CLEAN_LOCK)),
        ("a stain can be gone", CEILING, LINKED, photo(CLEAN_CEILING)),
        (
            "a detail is open",
            visible("door", "lock", "broken", qualifiers=[PLACE]),
            LINKED,
            photo(CLEAN_LOCK),
        ),
        (
            "a past event",
            visible("door", "lock", "broken", describes="past_event"),
            LINKED,
            photo(CLEAN_LOCK),
        ),
        (
            "present or past is not known",
            visible("door", "lock", "broken", describes=None),
            LINKED,
            photo(CLEAN_LOCK),
        ),
        (
            "another room",
            visible("door", "lock", "broken", room="kitchen"),
            LINKED,
            photo(CLEAN_LOCK, room="hallway"),
        ),
    ],
)
def test_no_contradiction(
    why: str, statement: Statement, shown: Shown, seen: po.Observed
) -> None:
    step = compare(statement, [shown], [seen])
    assert step.comparison == "inconclusive", why
    assert "This is not a contradiction." in explain(statement, step)


def test_every_single_observation_against_every_statement() -> None:
    """The conditions of a clear result, over the whole vocabulary of one object."""
    parts, damages = get_args(po.Part), get_args(po.DamageType)
    conditions: list[tuple[str, list[str]]] = [("no_visible_damage", [])]
    conditions += [(c, [d]) for c in ("damaged", "uncertain") for d in damages]
    found = set()
    for part, view, several, (condition, damage) in itertools.product(
        parts, ("full", "partial", "unclear"), (False, True), conditions
    ):
        seen = [photo(("door", part, condition, damage, view, several))]
        for wanted, claim in itertools.product(parts, (*damages, "none")):
            s = visible("door", wanted, claim)
            result = compare(s, [LINKED], seen).comparison
            found.add(result)
            clean = condition == "no_visible_damage" and view == "full"
            if result in ("consistent", "inconsistent"):
                assert part == wanted != "other"
                assert view != "unclear" and condition != "uncertain"
            if result == "consistent":
                assert damage == [claim] or (claim == "none" and clean)
            if result == "inconsistent":
                assert not several
                assert damage[0] in LASTING if claim == "none" else claim in LASTING
                assert claim == "none" or clean
    assert found == {"consistent", "inconsistent", "inconclusive"}


# ---------------------------------------------------------------- partial support


def test_a_supported_damage_with_open_details_is_partial() -> None:
    s = visible("ceiling", "surface", "stain", qualifiers=[COLOUR, PLACE])
    step = compare(s, [LINKED], [photo(STAIN)])
    assert (step.comparison, step.coverage) == ("inconclusive", "partial")
    assert states(step) == {
        "damage": "supported",
        "colour": "unverified",
        "position": "unverified",
    }
    assert explain(s, step) == (
        "A visible stain on the ceiling is consistent with the reported damage. "
        "Its colour (grey) and position (above the shelf) could not be verified."
    )


# -------------------------------------- dynamic, temporal, causal and other facts


LEAK = Statement.model_validate(
    {"id": "s", "quote": "q", "fact": "leak", "object": "pipe"}
    | {"qualifiers": [{"kind": "time", "text": "since Monday"}]}
)


def test_no_visible_drop_does_not_show_that_a_pipe_never_leaks() -> None:
    step = compare(LEAK, [LINKED], [photo(DRY_PIPE)])
    assert (step.comparison, step.coverage) == ("inconclusive", "none")
    assert [f.claim_class for f in step.findings] == ["dynamic", "temporal"]
    text = explain(LEAK, step)
    assert "This does not show that it never leaks." in text
    assert "cannot establish the time or duration (since Monday)" in text


def test_visible_liquid_is_not_active_dripping() -> None:
    wet = ("floor", "surface", "damaged", ["liquid"], "full", False)
    step = compare(LEAK, [LINKED], [photo(wet, DRY_PIPE)])
    assert (step.comparison, step.coverage) == ("inconclusive", "none")
    assert "not the same as active dripping" in explain(LEAK, step)


@pytest.mark.parametrize("fact", ["cause", "date", "event", "value", "ownership"])
def test_no_photo_can_show_these_facts(fact: str) -> None:
    s = Statement.model_validate({"id": "s", "quote": "q", "fact": fact})
    step = compare(s, [LINKED], [photo(BROKEN_LOCK)])
    assert step.comparison == "not_visually_assessable"
    assert "No photo can show" in explain(s, step)


# ----------------------------------------------- several photos, failed photos


def test_photos_that_disagree_go_to_a_person() -> None:
    seen = [photo(BROKEN_LOCK), photo(CLEAN_LOCK, n=1)]
    for images in (seen, seen[::-1]):  # the order does not matter
        step = compare(LOCK, [LINKED, SECOND], images)
        assert (step.comparison, step.action) == ("inconclusive", "handler_review")


def test_two_photos_do_not_complete_each_other() -> None:
    """One is linked and not dated, the other is dated and not linked."""
    shown = [Shown("D0", "unknown", frozenset("s")), Shown("D1", "after_incident")]
    step = compare(CEILING, shown, [photo(STAIN), photo(STAIN, n=1)])
    assert (step.comparison, step.coverage) == ("inconclusive", "partial")


def test_an_unread_photo_removes_a_contradiction_and_is_our_problem() -> None:
    step = compare(LOCK, [LINKED, SECOND], [photo(CLEAN_LOCK), unread(1)])
    assert (step.comparison, step.action) == ("inconclusive", "technical_follow_up")
    step = compare(LOCK, [LINKED], [unread()])
    assert (step.comparison, step.action) == (None, "technical_follow_up")
    assert "says nothing about the statement" in explain(LOCK, step)


# ------------------------------------------------------------------- the contract


@pytest.mark.parametrize(
    "part",
    [
        ("door", "lock", "damaged", [], "full", False),
        ("door", "lock", "no_visible_damage", ["marks"], "full", False),
        ("door", "lock", "damaged", ["broken"], "hidden", False),
        ("door", "lock", "damaged", ["burglary"], "full", False),
    ],
)
def test_an_observation_that_contradicts_itself_is_refused(part: Any) -> None:
    with pytest.raises(ValidationError):
        photo(part)


def test_a_statement_holds_one_fact() -> None:
    with pytest.raises(ValidationError, match="split it"):
        visible("wall", "surface", "stain", fact="cause")
