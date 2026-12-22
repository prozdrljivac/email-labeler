import logging
from collections.abc import Hashable
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

logger = logging.getLogger(__name__)

type NonEmptyStr = Annotated[str, Field(min_length=1)]


class RulesError(Exception):
    """The rules file cannot be used."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class LabelAction(_Strict):
    type: Literal["label"]
    label: NonEmptyStr


class ArchiveAction(_Strict):
    type: Literal["archive"]


type Action = LabelAction | ArchiveAction


class Match(_Strict):
    sender: NonEmptyStr = Field(alias="from")


class Rule(_Strict):
    match: Match
    actions: Annotated[
        tuple[Annotated[LabelAction | ArchiveAction, Field(discriminator="type")], ...],
        Field(min_length=1),
    ]

    def matches(self, sender: str) -> bool:
        return self.match.sender.casefold() in sender.casefold()


class RuleSet(_Strict):
    rules: Annotated[tuple[Rule, ...], Field(min_length=1)]

    def actions_for(self, sender: str) -> dict[Action, int]:
        """Map each distinct action to the index of the first rule that asks for it."""
        actions: dict[Action, int] = {}
        for index, rule in enumerate(self.rules):
            if rule.matches(sender):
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
            self._version = version
            try:
                self._rules = _load(self._path)
            except RulesError as error:
                logger.error("Rules file rejected, keeping the last good rules: %s", error)
            else:
                logger.info("Rules reloaded")
        return self._rules

    def _file_version(self) -> tuple[int, int, int] | None:
        try:
            stat = self._path.stat()
        except OSError:
            return None
        return stat.st_ino, stat.st_mtime_ns, stat.st_size


class _UniqueKeyLoader(yaml.SafeLoader):
    """Rejects repeated keys, which YAML would otherwise silently drop."""

    def construct_mapping(
        self, node: yaml.MappingNode, deep: bool = False
    ) -> dict[Hashable, object]:
        mapping: dict[Hashable, object] = super().construct_mapping(node, deep=deep)
        if len(mapping) != len(node.value):
            raise yaml.constructor.ConstructorError(
                problem="repeated key", problem_mark=node.start_mark
            )
        return mapping


def _load(path: Path) -> RuleSet:
    # Messages name the location only: the file's values contain people's addresses.
    try:
        content = yaml.load(path.read_text("utf-8"), _UniqueKeyLoader)  # noqa: S506
        return RuleSet.model_validate(content)
    except OSError as error:
        raise RulesError(f"cannot read {path}: {error.strerror}") from None
    except UnicodeDecodeError:
        raise RulesError(f"{path} is not UTF-8 text") from None
    except yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        where = f" at line {mark.line + 1}" if mark else ""
        problem = getattr(error, "problem", None) or "invalid YAML"
        raise RulesError(f"{path}: {problem}{where}") from None
    except ValidationError as error:
        problems = [
            f"{'.'.join(map(str, detail['loc'])) or 'file'}: {detail['msg']}"
            for detail in error.errors(include_input=False)
        ]
        raise RulesError(f"{path}: {'; '.join(problems)}") from None
