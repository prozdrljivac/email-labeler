"""Pure rule evaluation (mirrors Engine/RuleEngine.cs)."""

from __future__ import annotations

from collections.abc import Iterable, Iterator

from email_labeler.domain import ActionConfig, Email, MatchCondition, Rule


def evaluate(email: Email, rules: Iterable[Rule]) -> Iterator[tuple[Rule, ActionConfig]]:
    """Yield every (rule, action) pair whose rule matches, in configuration order."""
    for rule in rules:
        if not _matches(email, rule.match):
            continue
        for action in rule.actions:
            yield rule, action


def _matches(email: Email, condition: MatchCondition) -> bool:
    if condition.from_ is not None:
        return condition.from_.casefold() in email.from_.casefold()
    return False
