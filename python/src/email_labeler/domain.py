"""Domain model: emails, rules, conditions and actions (mirrors EmailLabeler.Domain)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ActionType(StrEnum):
    """Supported Action kinds. YAML values are matched case-insensitively."""

    LABEL = "Label"
    ARCHIVE = "Archive"


class _Model(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="ignore", frozen=True)


class MatchCondition(_Model):
    """Conditions of a Rule. Only the sender (`from`) Condition is implemented."""

    from_: str | None = Field(default=None, alias="from")


class ActionConfig(_Model):
    """One Action requested by a Rule."""

    type: ActionType
    label: str | None = None

    @field_validator("type", mode="before")
    @classmethod
    def _parse_type(cls, value: object) -> object:
        if isinstance(value, str):
            for member in ActionType:
                if member.value.lower() == value.strip().lower():
                    return member
        return value


class Rule(_Model):
    """A user-defined pairing of Conditions with Actions."""

    match: MatchCondition = MatchCondition()
    actions: tuple[ActionConfig, ...] = ()


@dataclass(frozen=True, slots=True)
class Email:
    """The parts of a Gmail message the service needs."""

    id: str
    from_: str
    subject: str
    label_ids: tuple[str, ...] = ()
