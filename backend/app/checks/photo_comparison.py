"""One statement of the claim against what the photos show (issue #25, a prototype).

Plain code, no model, no write to a claim, no signal and no points. Nothing in the
application calls it. The comparison and the proposed next step are two fields, and
the handler review stays whatever the result is. docs/DAMAGE-PHOTO-REVIEW.md

A statement has components: the damage, the room, and each qualifier. The comparison is
about the whole statement, so one component that nobody compared stops `consistent`.
`findings` says which components are supported.
"""

from typing import Literal, NamedTuple

from pydantic import Field, model_validator

from app.checks.photo_observation import (
    DamageType,
    Object,
    Observed,
    Part,
    PartObservation,
    Room,
)
from app.docintel.schemas import _Schema

Comparison = Literal[
    "consistent", "inconsistent", "inconclusive", "not_visually_assessable"
]
Action = Literal[
    "proceed_to_usual_checks",
    "handler_assessment",  # a contradiction: a person only, no request
    "handler_review",  # not settled: a person reads what is open
    "ask_photo",
    "ask_clarification",
    "suggest_document",
    "technical_follow_up",  # our side, never the customer
]
Fact = Literal[
    "visible", "leak", "function", "event", "value", "ownership", "date", "cause"
]
Kind = Literal["colour", "position", "size", "number", "cause", "time"]
Class = Literal["static", "dynamic", "temporal", "causal", "other"]
State = Literal["supported", "contradicted", "unverified"]
Coverage = Literal["complete", "partial", "none"]
# as the customer says. "after_incident": and nothing was changed since then
Taken = Literal["after_incident", "other_time", "unknown"]
# What one still photo can say: a static state only. A drop that is not there proves no
# dry pipe, and liquid proves no dripping. No photo shows a duration or a cause.
CLASSES: dict[str, Class] = {
    "leak": "dynamic", "function": "dynamic", "time": "temporal", "date": "temporal",
    "cause": "causal", "event": "other", "value": "other", "ownership": "other",
}  # fmt: skip

# Damage that stays and that is easy to see. Only this can be excluded by a view
# without damage, and only this excludes "it was not damaged".
LASTING: set[DamageType] = {"broken", "detached", "burnt"}
# These words name a group: a chair and a table are both furniture. A clean one says
# nothing about another one, and a stolen one is not in the picture at all.
GROUPS: set[Object] = {"furniture", "appliance"}
# A model can call the same thing by either name. Damage under one of them is a doubt.
SAME_THING: tuple[set[Object], ...] = ({"cabinet", "furniture"},)
OVERLAP: set[Part] = {"surface", "other"}  # each can be any other part
DOCUMENTS: dict[Fact, str] = {  # a suggestion: the required documents do not change
    "event": "police report",
    "value": "purchase receipt or valuation",
    "ownership": "purchase receipt or valuation",
    "function": "report of a technician",
    "leak": "report of a plumber",
}
TOPIC: dict[Action, str] = {
    "ask_photo": "photo",
    "ask_clarification": "story",
    "suggest_document": "document",
}


class Qualifier(_Schema):
    """A part of the statement that no observation answers. All of them count: the code
    does not decide that one is unimportant."""

    kind: Kind
    text: str


class Statement(_Schema):
    """One visible damage, or one fact that no photo shows. "Water damage on the floor"
    is two statements: a visible stain, and a cause. None: the customer did not say."""

    id: str
    quote: str
    fact: Fact
    object: Object | None = None
    part: Part | None = (
        None  # "other": the customer named a part that is not in the list
    )
    damage: DamageType | Literal["none"] | None = None  # "none": "it was not damaged"
    room: Room | None = None
    # "is broken" or "was broken off". None: not known. An intact part today says
    # nothing about a past event
    describes: Literal["state", "past_event"] | None = None
    qualifiers: list[Qualifier] = Field(default=[])

    @model_validator(mode="after")
    def _only_a_visible_fact_has_details(self) -> "Statement":
        details: list[object] = [self.part, self.damage, self.describes]
        if self.fact != "leak":
            details += [self.object, self.qualifiers or None]
        if self.fact != "visible" and any(details):
            raise ValueError("split it: a visible statement and one for the other fact")
        return self


class Shown(NamedTuple):
    """One uploaded photo: what the customer or the upload flow says about it, never the
    model. `shows`: the statements that this photo was given for."""

    document_id: str
    taken: Taken = "unknown"
    shows: frozenset[str] = frozenset()


class Finding(NamedTuple):
    """What the photos say about one component of the statement."""

    component: str  # "damage", "room", a kind of qualifier, a fact, or an open question
    text: str
    state: State

    @property
    def claim_class(self) -> Class:
        return CLASSES.get(self.component, "static")


class Step(NamedTuple):
    statement: str
    comparison: Comparison | None  # None: a technical failure left nothing to compare
    action: Action
    detail: str = ""  # what to ask for
    reason: str = ""  # for the handler
    evidence: tuple[str, ...] = ()  # the documents that the result rests on
    findings: tuple[Finding, ...] = ()

    @property
    def coverage(self) -> Coverage:
        """How much of the statement was compared, whatever the result was."""
        open_ = [f.state == "unverified" for f in self.findings]
        return "none" if all(open_) else "partial" if any(open_) else "complete"


class _Seen(NamedTuple):
    """One entry of an image, with what the code knows about it."""

    documents: tuple[str, ...]
    part: PartObservation
    sharp: bool  # the view of this part is good enough to see damage in it
    clean: bool  # the whole part is visible without damage, and it is the only one
    ours: bool  # the customer gave this photo for this statement
    timely: bool
    room: Literal["same", "unknown", "another"]


def compare(s: Statement, photos: list[Shown], images: list[Observed]) -> Step:
    """`photos` and `images` are linked by the ids of the documents."""
    step = _compare(s, photos, images)
    if step.findings:
        return step
    state: State = "contradicted" if step.comparison == "inconsistent" else "unverified"
    return step._replace(findings=_findings(s, state))


def _findings(
    s: Statement, damage: State, room: State | None = None
) -> tuple[Finding, ...]:
    """`room`: a contradiction needs the right room, so it is settled with it."""
    if s.fact != "visible":
        out = [Finding(s.fact, s.quote, "unverified")]
    else:
        out = [Finding("damage", s.damage or "not said", damage)]
    if s.room:
        settled: State = "unverified" if damage == "unverified" else "supported"
        out.append(Finding("room", s.room, room or settled))
    out += [Finding(q.kind, q.text, "unverified") for q in s.qualifiers]
    return tuple(out)


def _compare(s: Statement, photos: list[Shown], images: list[Observed]) -> Step:
    if s.fact not in ("visible", "leak"):
        document = DOCUMENTS.get(s.fact, "")
        action: Action = "suggest_document" if document else "handler_review"
        why = "No photo can show this."
        return Step(s.id, "not_visually_assessable", action, document, why)
    needed = ("object",) if s.fact == "leak" else ("object", "damage")
    if missing := [n for n in needed if getattr(s, n) is None]:
        why = "The claim does not say enough to compare it with a photo."
        return _open(s, "ask_clarification", why, ", ".join(missing))
    if "other" in (s.object, s.part, s.damage):
        why = "The object, the part or the damage is not in the vocabulary."
        return _open(s, "handler_review", why)
    images = _in_time(photos, images)
    good = [i for i in images if i.answer is not None]
    if images and not good:
        why = "No photo could be processed."
        return Step(s.id, None, "technical_follow_up", reason=why)
    blank = any(i.answer and not i.answer.parts and _ours(s, photos, i) for i in good)
    seen = _seen(s, photos, good)
    step = _leak(s, seen) if s.fact == "leak" else _judge(s, seen, blank)
    if len(good) == len(images):
        return step
    if step.comparison == "inconsistent" or s.damage == "none":
        why = "A photo could not be processed, and it may show the damage."
        step = _open(s, "technical_follow_up", why)
    why = f"A photo could not be processed. The others: {step.reason}"
    if step.action != "technical_follow_up":
        step = step._replace(action="technical_follow_up", detail="", reason=why)
    return step


def _leak(s: Statement, seen: list[_Seen]) -> Step:
    """Always open: the handler reads what is visible, and it settles nothing."""
    ours = [x for x in seen if x.ours and x.room != "another"]
    wet = [x for x in ours if "liquid" in x.part.damage]
    whole = [x for x in ours if x.part.object == s.object]
    pipe = [x for x in whole if x.part.view != "hidden"]
    if sure := [x for x in wet if x.part.condition == "damaged"]:
        names = [
            "another object" if o == "other" else f"the {o}" for o in _things(sure)
        ]
        why = f"Liquid is visible on {' and '.join(names)}. This is not the same as "
        why += "active dripping."
    elif not wet and pipe and all(x.part.condition != "uncertain" for x in pipe):
        why = f"No dripping is visible on the {s.object} in the photo. "
        why += (
            "" if all(x.clean for x in whole) else "Not all of it is clearly visible. "
        )
        why += "This does not show that it never leaks."
    else:
        why = f"No photo shows clearly if the {s.object} is wet."
    step = _open(s, "suggest_document", why, DOCUMENTS["leak"])
    return step._replace(evidence=_documents(wet or pipe))


def _things(seen: list[_Seen]) -> list[str]:
    return list(dict.fromkeys(x.part.object for x in seen))


def _open(s: Statement, action: Action, why: str, detail: str = "") -> Step:
    return Step(s.id, "inconclusive", action, detail, why)


def _in_time(photos: list[Shown], images: list[Observed]) -> list[Observed]:
    """Without the images that the customer dates to another time."""
    return [i for i in images if "other_time" not in _times(photos, i)]


def _times(photos: list[Shown], image: Observed) -> set[Taken]:
    """What the customer said about the time, in every upload of these bytes."""
    said = {p.taken for p in photos if p.document_id in image.document_ids}
    return said - {"unknown"}


def _ours(s: Statement, photos: list[Shown], image: Observed) -> bool:
    return any(s.id in p.shows for p in photos if p.document_id in image.document_ids)


def _seen(s: Statement, photos: list[Shown], images: list[Observed]) -> list[_Seen]:
    out = []
    for image in images:
        answer = image.answer
        for part in answer.parts if answer else []:
            assert answer is not None
            alike = [p for p in answer.parts if p.object == part.object]
            alone = not any(p.several for p in alike)
            twice = [p.part for p in alike].count(part.part) > 1
            sharp = answer.quality == "good" and part.view in ("full", "partial")
            whole = sharp and part.view == "full" and alone and not twice
            out.append(
                _Seen(
                    tuple(image.document_ids),
                    part,
                    sharp,
                    clean=whole and part.condition == "no_visible_damage",
                    ours=_ours(s, photos, image),
                    timely=_times(photos, image) == {"after_incident"},
                    room=_room(s, answer.room),
                )  # fmt: skip
            )
    return out


def _room(s: Statement, shown: Room) -> Literal["same", "unknown", "another"]:
    if s.room is None or (s.room == shown and shown not in ("other", "unclear")):
        return "same"
    return "unknown" if "unclear" in (shown, s.room) or shown == s.room else "another"


def _judge(s: Statement, seen: list[_Seen], blank: bool) -> Step:
    """`blank`: a photo of this statement shows nothing that anybody can judge."""
    same = [
        x
        for x in seen
        if x.part.object == s.object
        and x.room != "another"
        and (s.part is None or x.part.part == s.part)
    ]
    support = [x for x in same if _supports(s, x)]
    against = [x for x in same if _excludes(s, x)]
    signs = [x for x in seen if _may_be_it(s, x)]
    if s.damage == "none":
        open_ = bool(support and (signs or blank))
    elif support:  # a clear view of the damage settles a weaker view of the same part
        open_ = any(_clash(x, y) for x in support for y in same)
    else:
        open_ = bool(against and (signs or blank))
    if open_:
        why = "The observations do not agree, or one of them is in doubt."
        documents = _documents(support + against + signs)
        return _open(s, "handler_review", why)._replace(evidence=documents)
    if support:
        return _supported(s, support)
    if against:
        return _contradiction(s, against)
    better = _better_photo(same, signs)
    if better:
        return _open(s, "ask_photo", "No photo shows the part well enough.", better)
    why = "The photo does not settle it."
    if signs:
        why = "Another damage or a doubtful sign is visible, and it can be the same."
    elif s.damage != "none" and any(x.clean for x in same):
        why = "No such damage is visible, but a photo can miss this kind of damage."
    return _open(s, "handler_review", why)._replace(evidence=_documents(signs))


def _supports(s: Statement, x: _Seen) -> bool:
    if s.damage == "none":  # only a whole part can be free of damage
        return x.clean
    return x.sharp and x.part.condition == "damaged" and s.damage in x.part.damage


def _excludes(s: Statement, x: _Seen) -> bool:
    if s.damage == "none":
        damaged = x.part.condition == "damaged" and LASTING & set(x.part.damage)
        return x.sharp and not x.part.several and bool(damaged)
    return x.clean and s.damage in LASTING


def _may_be_it(s: Statement, x: _Seen) -> bool:
    """A sign of damage that can be the claimed one, in any room and under any name that
    a model could give it. Only a clearly different part is no sign."""
    if x.part.condition == "no_visible_damage" or x.part.view == "hidden":
        return False
    names = {x.part.object, s.object}
    thing = len(names) == 1 or "other" in names or any(names <= g for g in SAME_THING)
    part = s.part is None or x.part.part == s.part or OVERLAP & {x.part.part, s.part}
    return thing and bool(part)


def _clash(damaged: _Seen, other: _Seen) -> bool:
    """The same part, fully visible and without damage, in the same or another photo."""
    p = other.part
    whole = other.sharp and p.view == "full" and not p.several
    return p.part == damaged.part.part and whole and p.condition == "no_visible_damage"


def _supported(s: Statement, support: list[_Seen]) -> Step:
    documents = _documents(support)
    if s.damage == "none" and s.part is None:  # one clean part is not the whole object
        return _open(s, "ask_clarification", "Which part was not damaged?", "part")
    # one photo must answer everything: two halves of an answer are no whole one
    findings = min((_answered(s, x) for x in support), key=_unanswered)
    step = Step(s.id, "consistent", "proceed_to_usual_checks", "", "", documents)
    step = step._replace(findings=findings)
    if step.coverage == "complete":
        why = "A photo shows this state of this part. It proves no cause and no author."
        return step._replace(reason=why)
    why = "A photo shows this damage. Other parts of the statement were not compared."
    return step._replace(comparison="inconclusive", action="handler_review", reason=why)


def _answered(s: Statement, x: _Seen) -> tuple[Finding, ...]:
    out = _findings(s, "supported", "supported" if x.room == "same" else "unverified")
    if s.object in GROUPS:
        out += (Finding("which object", s.object, "unverified"),)
    if not x.ours:
        out += (Finding("photo subject", "", "unverified"),)
    if not x.timely:
        out += (Finding("photo time", "", "unverified"),)
    return out


def _unanswered(findings: tuple[Finding, ...]) -> int:
    return sum(f.state == "unverified" for f in findings)


def _contradiction(s: Statement, against: list[_Seen]) -> Step:
    """Before a person reads "contradiction", the photo must belong to the statement,
    it must show everything that the statement says, and the statement must be about
    the state at that time."""
    if s.part is None and s.damage != "none":
        return _open(s, "ask_clarification", "Which part was damaged?", "part")
    loose = (s.damage, s.part) == ("detached", "surface")  # a small piece, anywhere
    if s.qualifiers or s.object in GROUPS or loose:
        why = "No damage of this kind is visible, but the photo may miss what is meant."
        if s.damage == "none":
            why = "Damage is visible, but it may not be what the statement means."
        return _open(s, "handler_review", why)._replace(evidence=_documents(against))
    if s.describes != "state":
        why = "The whole part is visible without damage"
        why = "Damage is visible" if s.damage == "none" else why
        past = "it is not known if the statement is about the present state."
        if s.describes == "past_event":
            past = "the statement is about a past event."
        why += f", but {past}"
        return _open(s, "handler_review", why)._replace(evidence=_documents(against))
    linked = [x for x in against if x.ours]
    timely = [x for x in linked if x.timely]
    if not linked:
        why = "Nobody said that the photo shows this object."
        return _open(s, "ask_clarification", why, "photo subject")
    if not timely:
        why = "Nobody said when the photo was taken."
        return _open(s, "ask_clarification", why, "photo time")
    if not any(x.room == "same" for x in timely):
        why = "The photo does not show which room it is."
        return _open(s, "handler_review", why)
    why = "A clear view shows the opposite of the present state in the statement."
    evidence = _documents([x for x in timely if x.room == "same"])
    return Step(s.id, "inconsistent", "handler_assessment", "", why, evidence)


def _better_photo(same: list[_Seen], signs: list[_Seen]) -> str:
    """Which photo could settle it, or "" when no photo would."""
    if all(x.part.view == "hidden" for x in same):
        return "" if signs else "show_part"
    if any(x.clean or _clear_damage(x) for x in same):
        return ""
    if all(x.part.view == "partial" and x.sharp for x in same) and not signs:
        return "wider_view"
    return "close_up"


def _clear_damage(x: _Seen) -> bool:
    return x.sharp and x.part.view == "full" and x.part.condition == "damaged"


def _documents(seen: list[_Seen]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(d for x in seen for d in x.documents))
