"""Processing orchestration for one message (mirrors Engine/EmailProcessor.cs)."""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from typing import Protocol

from email_labeler.config import RulesConfig
from email_labeler.domain import ActionType
from email_labeler.engine import rule_engine
from email_labeler.ports import EmailAction, EmailRepository

logger = logging.getLogger("EmailLabeler.Engine.EmailProcessor")


class RulesSource(Protocol):
    def current(self) -> RulesConfig: ...


class EmailProcessor:
    """Fetches an email, evaluates Rules, and runs matched Actions with failure isolation."""

    def __init__(
        self, repo: EmailRepository, rules: RulesSource, actions: Iterable[EmailAction]
    ) -> None:
        self._repo = repo
        self._rules = rules
        self._actions: Mapping[ActionType, EmailAction] = {}
        handlers: dict[ActionType, EmailAction] = {}
        for action in actions:
            handlers.setdefault(action.type, action)
        self._actions = handlers

    async def process(self, message_id: str) -> None:
        email = await self._repo.get_email(message_id)
        if email is None:
            logger.info("Email %s no longer exists; nothing to process", message_id)
            return

        matches = list(rule_engine.evaluate(email, self._rules.current().rules))
        if not matches:
            logger.info("No rules matched for email %s from %s", message_id, email.from_)
            return

        for _rule, action_config in matches:
            logger.info(
                "Rule matched for email %s: from=%s, action=%s",
                message_id,
                email.from_,
                action_config.type.value,
            )
            handler = self._actions.get(action_config.type)
            if handler is None:
                logger.warning("No handler for action type %s", action_config.type.value)
                continue
            try:
                await handler.execute(email, action_config, self._repo)
                logger.info("Action %s executed for email %s", action_config.type.value, message_id)
            except Exception:
                logger.exception(
                    "Action %s failed for email %s", action_config.type.value, message_id
                )
