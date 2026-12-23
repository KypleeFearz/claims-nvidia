"""What a handler would read about one statement (issue #25, a prototype). Fixed
sentences from the findings of `photo_comparison`, no model. Never for the customer."""

from app.checks.photo_comparison import CLASSES, Fact, Finding, Kind, Statement, Step
from app.checks.photo_observation import DamageType

DAMAGE: dict[DamageType, str] = {
    "broken": "Visible breakage of the {}",
    "detached": "The visibly torn off or missing {}",
    "deformed": "A visible deformation of the {}",
    "marks": "A visible scratch or dent on the {}",
    "stain": "A visible stain on the {}",
    "liquid": "Visible liquid on the {}",
    "burnt": "Visible burn damage on the {}",
}
KINDS: dict[Kind, str] = {
    "colour": "colour",
    "position": "position",
    "size": "size",
    "number": "number",
    "cause": "cause",
    "time": "time or duration",
}
FACTS: dict[Fact, str] = {
    "event": "this event",
    "value": "the value",
    "ownership": "who owns it",
    "date": "the date",
    "cause": "the cause",
    "function": "whether it still works",
    "leak": "whether it leaks",
}
QUESTIONS = {  # open points that are not words of the customer
    "which object": "It is not known which {} the photo shows.",
    "photo subject": "Nobody said that the photo shows this object.",
    "photo time": "Nobody said when the photo was taken.",
}


def explain(s: Statement, step: Step) -> str:
    if step.comparison is None:
        return f"{step.reason} This says nothing about the statement."
    help_ = [f"A {step.detail} can help."] if step.action == "suggest_document" else []
    if step.comparison == "not_visually_assessable":
        return " ".join([f"No photo can show {FACTS[s.fact]}.", *help_])
    if s.fact == "leak":
        return " ".join([step.reason, *_unverified(s, step.findings), *help_])
    first = _result(s, step)
    rest = _unverified(s, step.findings)
    if step.coverage == "complete":
        rest = ["Everything in this statement was compared."]
    supported = step.findings[0].state == "supported"
    if step.action == "technical_follow_up" and supported:  # else `reason` says it
        rest.append("Another photo could not be processed.")
    return " ".join([first, *rest])


def _result(s: Statement, step: Step) -> str:
    if step.comparison == "inconsistent":
        shows = "the whole {} without visible damage"
        if s.damage == "none":
            shows = "damage on the {}"
        return (
            f"The photo shows {shows.format(_thing(s))}. The statement describes the "
            "present state, so this contradicts it, if the photo shows this object at "
            "that time. A person must assess it."
        )
    if step.findings[0].state == "supported":
        if s.damage == "none":
            shows = "A full view of the {} without visible damage"
        else:
            assert s.damage is not None  # `compare` asks for it first
            shows = DAMAGE[s.damage]
            if s.damage == "detached" and s.part in ("surface", None):
                shows = "A visibly torn off or missing piece of the {}"
        what = "statement" if s.damage == "none" else "reported damage"
        return f"{shows.format(_thing(s))} is consistent with the {what}."
    what = "statement" if s.damage == "none" else "reported damage"
    where = f" ({_thing(s)})" if s.object not in (None, "other") else ""
    return (
        f"The {what}{where} could not be verified. {step.reason} "
        "This is not a contradiction."
    )


def _unverified(s: Statement, findings: tuple[Finding, ...]) -> list[str]:
    """`Its colour (brown) and position (left) could not be verified.` What no single
    photo can ever show is said in stronger words."""
    never = [q for q in s.qualifiers if CLASSES.get(q.kind) in ("temporal", "causal")]
    names = [f"{KINDS[q.kind]} ({q.text})" for q in s.qualifiers if q not in never]
    if s.room and ("room", s.room, "unverified") in findings:
        names.append(f"room ({s.room.replace('_', ' ')})")
    out = []
    if names:
        listed = " and ".join(filter(None, [", ".join(names[:-1]), names[-1]]))
        out.append(f"Its {listed} could not be verified.")
    for q in never:
        what = f"{KINDS[q.kind]} ({q.text})"
        out.append(f"A single photo cannot establish the {what}.")
    open_ = [f.component for f in findings if f.component in QUESTIONS]
    return out + [QUESTIONS[c].format(s.object) for c in open_]


def _thing(s: Statement) -> str:
    """`ceiling`, `window handle`."""
    named = s.part not in ("surface", "other", None)
    return f"{s.object} {s.part}" if named else str(s.object)
