"""Configuration: Gmail settings from the environment, Rules from YAML, watch renewal timings."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ValidationError

from email_labeler.domain import ActionType, Rule


class ConfigurationError(Exception):
    """Startup configuration is invalid; `errors` holds actionable messages."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__("Invalid configuration: " + " ".join(errors))


# ---------------------------------------------------------------- Gmail / Pub/Sub

_GMAIL_ENV: tuple[tuple[str, str], ...] = (
    ("client_id", "GMAIL_CLIENT_ID"),
    ("client_secret", "GMAIL_CLIENT_SECRET"),
    ("refresh_token", "GMAIL_REFRESH_TOKEN"),
    ("user_email", "GMAIL_USER_EMAIL"),
    ("topic_name", "PUBSUB_TOPIC_NAME"),
    ("service_account_email", "PUBSUB_SERVICE_ACCOUNT_EMAIL"),
)


@dataclass(frozen=True, slots=True)
class GmailConfig:
    """Gmail API and Pub/Sub settings, bound from environment variables."""

    client_id: str = ""
    client_secret: str = ""
    refresh_token: str = ""
    user_email: str = ""
    topic_name: str = ""
    service_account_email: str = ""

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> GmailConfig:
        source = os.environ if env is None else env
        return cls(**{field: source.get(var, "") for field, var in _GMAIL_ENV})


def validate_gmail_config(config: GmailConfig) -> list[str]:
    """Return one message per missing variable (mirrors GmailConfigValidator)."""
    return [
        f"{var} environment variable is not set."
        for field, var in _GMAIL_ENV
        if not str(getattr(config, field)).strip()
    ]


# ---------------------------------------------------------------- Rules


class RulesConfig(BaseModel):
    """The `rules:` list from config.yaml."""

    rules: list[Rule] = []


def validate_rules_config(config: RulesConfig) -> list[str]:
    """Return validation errors (mirrors RulesConfigValidator)."""
    if not config.rules:
        return ["At least one rule must be defined in config.yaml."]
    errors: list[str] = []
    for i, rule in enumerate(config.rules):
        if not rule.actions:
            errors.append(f"Rule[{i}]: At least one action must be defined.")
            continue
        errors.extend(
            f"Rule[{i}]: Label action must have a non-empty 'label' field."
            for action in rule.actions
            if action.type is ActionType.LABEL and not (action.label or "").strip()
        )
    return errors


def _lower_keys(value: Any) -> Any:
    # .NET configuration binding is case-insensitive; mirror that for YAML keys.
    if isinstance(value, dict):
        return {str(k).lower(): _lower_keys(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_lower_keys(v) for v in value]
    return value


def parse_rules_yaml(text: str) -> RulesConfig:
    """Parse and structurally validate rules YAML; raises ConfigurationError."""
    try:
        raw = yaml.safe_load(text) or {}
    except yaml.YAMLError as ex:
        raise ConfigurationError([f"config.yaml is not valid YAML: {ex}"]) from ex
    if not isinstance(raw, dict):
        raise ConfigurationError(["config.yaml must be a mapping with a 'rules' key."])
    raw = _lower_keys(raw)
    if raw.get("rules") is None:
        raw["rules"] = []
    try:
        return RulesConfig.model_validate(raw)
    except ValidationError as ex:
        raise ConfigurationError(
            [f"config.yaml: {'.'.join(map(str, e['loc']))}: {e['msg']}" for e in ex.errors()]
        ) from ex


def load_rules(path: Path) -> RulesConfig:
    """Load and fully validate rules from a file; raises ConfigurationError."""
    if not path.is_file():
        raise ConfigurationError(
            [f"The configuration file '{path}' was not found and is not optional."]
        )
    config = parse_rules_yaml(path.read_text(encoding="utf-8"))
    errors = validate_rules_config(config)
    if errors:
        raise ConfigurationError(errors)
    return config


class RulesProvider:
    """Returns the current Rules, re-reading config.yaml when it changes.

    Mirrors `IOptionsSnapshot` + `reloadOnChange`: each webhook request sees the latest
    file content. Like the C# app, reloaded content is not re-validated; a file that no
    longer parses keeps the previous good snapshot.
    """

    def __init__(self, path: Path, initial: RulesConfig) -> None:
        self._path = path
        self._current = initial
        self._mtime = self._stat()

    def _stat(self) -> int | None:
        try:
            return self._path.stat().st_mtime_ns
        except OSError:
            return None

    def current(self) -> RulesConfig:
        mtime = self._stat()
        if mtime is not None and mtime != self._mtime:
            try:
                self._current = parse_rules_yaml(self._path.read_text(encoding="utf-8"))
            except (OSError, ConfigurationError):
                return self._current
            self._mtime = mtime
        return self._current


class StaticRulesProvider:
    """Rules provider for tests and embedding."""

    def __init__(self, config: RulesConfig) -> None:
        self._config = config

    def current(self) -> RulesConfig:
        return self._config


# ---------------------------------------------------------------- Watch renewal


@dataclass(frozen=True, slots=True)
class WatchRenewalSettings:
    """`WatchRenewal:IntervalDays` / `WatchRenewal:HealthGraceHours` (defaults 6 days / 12 h)."""

    interval_days: float = 6.0
    health_grace_hours: float = 12.0

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> WatchRenewalSettings:
        source = os.environ if env is None else env

        def read(name: str, default: float) -> float:
            for key in (f"WatchRenewal__{name}", f"WATCHRENEWAL__{name.upper()}"):
                if source.get(key):
                    try:
                        return float(source[key])
                    except ValueError as ex:
                        raise ConfigurationError([f"{key} must be a number."]) from ex
            return default

        return cls(read("IntervalDays", 6.0), read("HealthGraceHours", 12.0))
