"""What is visible in one damage photo, part by part (issue #25, a prototype).

The contract for the answer of a vision model that gets the image and nothing of the
claim. Nothing in the application calls it, and no model has been measured with it.
docs/DAMAGE-PHOTO-REVIEW.md
"""

from typing import Literal, NamedTuple

from pydantic import Field, model_validator

from app.docintel.schemas import _Schema

Object = Literal[
    "floor", "wall", "ceiling", "cabinet", "door", "window", "pipe", "appliance",
    "furniture", "other",
]  # fmt: skip
Part = Literal[
    "surface",  # what one sees of a floor, wall, ceiling, cabinet, pipe or appliance
    "leaf",  # the moving panel of a door
    "pane",  # the glass
    "frame",  # with the strike plate
    "lock",  # the cylinder and the bolt
    "handle",
    "connection",  # where a pipe, a hose or an appliance is joined
    "other",  # not in this list, or nobody can say which part
]
Condition = Literal["no_visible_damage", "damaged", "uncertain"]
DamageType = Literal[
    "broken", "detached", "deformed", "marks", "stain", "liquid", "burnt", "other"
]
View = Literal["full", "partial", "unclear", "hidden"]
Room = Literal[
    "kitchen", "bathroom", "living_room", "bedroom", "hallway", "outside", "other",
    "unclear",
]  # fmt: skip


class PartObservation(_Schema):
    object: Object
    part: Part
    condition: Condition
    damage: list[DamageType] = Field(max_length=4)  # seen, or possible if `uncertain`
    view: View
    several: bool  # more than one object of this kind is in the picture
    # for a person: no code reads it. Empty is allowed, or it would cost the answer
    note: str = Field(min_length=0, max_length=120)

    @model_validator(mode="after")
    def _says_one_thing(self) -> "PartObservation":
        if self.condition == "damaged" and not self.damage:
            raise ValueError("a damaged part names its damage")
        if self.condition == "no_visible_damage" and self.damage:
            raise ValueError("damage on a part without visible damage")
        if self.view == "hidden" and (self.condition != "uncertain" or self.damage):
            raise ValueError("nobody can judge a hidden part")
        return self


class PhotoObservation(_Schema):
    image_kind: Literal["object_or_building", "document_page", "other"]
    quality: Literal["good", "limited", "unusable"]
    room: Room
    parts: list[PartObservation] = Field(max_length=12)

    @model_validator(mode="after")
    def _only_a_visible_scene_has_parts(self) -> "PhotoObservation":
        scene = self.image_kind == "object_or_building" and self.quality != "unusable"
        if self.parts and not scene:
            raise ValueError("parts of an image that shows no object")
        return self


class Observed(NamedTuple):
    """One different image. `answer` is None when it could not be processed: that is a
    technical failure, and never a statement about the damage."""

    document_ids: list[str]  # every uploaded document with these bytes
    answer: PhotoObservation | None
