import logging
import re
from collections.abc import Hashable
from email.utils import parseaddr
from pathlib import Path
from typing import Annotated, Literal, Self

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)
from pydantic_core import ErrorDetails

logger = logging.getLogger(__name__)


class RulesError(Exception):
    """The rules file cannot be used."""


class _UnreadableError(RulesError):
    pass


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class LabelAction(_Strict):
    type: Literal["label"]
    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class ArchiveAction(_Strict):
    type: Literal["archive"]


type Action = LabelAction | ArchiveAction


class Match(_Strict):
    # Not trimmed: "Ann " must not start matching "Annette".
    sender: str | None = Field(default=None, alias="from", pattern=r"\S")
    address: str | None = Field(default=None, pattern=r"^[^@\s]*@[^@\s]+$")

    @model_validator(mode="after")
    def _has_a_condition(self) -> Self:
        if self.sender is None and self.address is None:
            raise ValueError("needs from or address")
        return self

    def accepts(self, sender: str) -> bool:
        if self.sender is not None and self.sender.casefold() not in sender.casefold():
            return False
        return self.address is None or _has_address(sender, self.address)


def _has_address(sender: str, wanted: str) -> bool:
    # Empty when the line is ambiguous, so a doubtful sender never matches.
    address = parseaddr(sender)[1].lower()
    # Not casefolded: that would make straße.de and strasse.de the same domain.
    wanted = wanted.lower()
    return address.endswith(wanted) if wanted.startswith("@") else address == wanted


class Rule(_Strict):
    match: Match
    actions: Annotated[
        list[Annotated[LabelAction | ArchiveAction, Field(discriminator="type")]],
        Field(min_length=1),
    ]


class RuleSet(_Strict):
    rules: Annotated[list[Rule], Field(min_length=1)]

    def actions_for(self, sender: str) -> dict[Action, int]:
        """Map each distinct action to the index of the first rule that asks for it."""
        actions: dict[Action, int] = {}
        for index, rule in enumerate(self.rules):
            if rule.match.accepts(sender):
                for action in rule.actions:
                    actions.setdefault(action, index)
        return actions


class RuleBook:
    """The rules file, reread whenever it changes."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._version = self._file_version()
        self._rules = _load(path)

    def current(self) -> RuleSet:
        # Read before the content, so an edit made during the load is picked up next time.
        version = self._file_version()
        if version != self._version:
            try:
                self._rules = _load(self._path)
                logger.info("Rules reloaded")
            except _UnreadableError as error:
                # The new content was never seen, so the next call has to try again.
                version = self._version
                logger.error("Keeping the last good rules: %s", error)
            except RulesError as error:
                logger.error("Keeping the last good rules: %s", error)
            self._version = version
        return self._rules

    def _file_version(self) -> tuple[int, int, int] | None:
        try:
            stat = self._path.stat()
        except OSError:
            return None
        return stat.st_ino, stat.st_mtime_ns, stat.st_size


class _RepeatedKeyError(yaml.MarkedYAMLError):
    pass


class _Loader(yaml.BaseLoader):
    """Keeps every value as text and rejects repeated keys, which YAML would silently drop."""

    def construct_mapping(
        self, node: yaml.MappingNode, deep: bool = False
    ) -> dict[Hashable, object]:
        mapping: dict[Hashable, object] = super().construct_mapping(node, deep=deep)
        if len(mapping) != len(node.value):
            raise _RepeatedKeyError(problem_mark=node.start_mark)
        return mapping


def _load(path: Path) -> RuleSet:
    # The file contains people's addresses, and library errors quote parts of it.
    # Only fixed texts, line numbers and plain key names may end up in a message.
    try:
        content = yaml.load(path.read_text("utf-8"), _Loader)  # noqa: S506
        return RuleSet.model_validate(content)
    except OSError as error:
        raise _UnreadableError(f"cannot read {path}: {error.strerror}") from None
    except UnicodeDecodeError:
        raise RulesError(f"{path} is not UTF-8 text") from None
    except yaml.MarkedYAMLError as error:
        problem = "repeated key" if isinstance(error, _RepeatedKeyError) else "invalid YAML"
        line = f" near line {error.problem_mark.line + 1}" if error.problem_mark else ""
        raise RulesError(f"{path}: {problem}{line}") from None
    except yaml.YAMLError, RecursionError:
        raise RulesError(f"{path}: invalid YAML") from None
    except ValidationError as error:
        problems = [
            _describe(detail) for detail in error.errors(include_input=False, include_url=False)
        ]
        raise RulesError(f"{path}: {'; '.join(problems)}") from None
    except ValueError:  # PyYAML lets this escape for impossible character escapes.
        raise RulesError(f"{path}: invalid YAML") from None


def _describe(detail: ErrorDetails) -> str:
    location = ".".join(
        str(part) if isinstance(part, int) or re.fullmatch(r"[A-Za-z0-9_-]+", part) else "<key>"
        for part in detail["loc"]
    )
    message = (
        "Unknown action type, use label or archive"
        if detail["type"] == "union_tag_invalid"
        else detail["msg"]
    )
    return f"{location or 'file'}: {message}"
