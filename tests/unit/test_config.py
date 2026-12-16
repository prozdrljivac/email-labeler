import os
import time
from pathlib import Path

import pytest

from email_labeler.config import (
    ConfigurationError,
    GmailConfig,
    RulesConfig,
    RulesProvider,
    WatchRenewalSettings,
    load_rules,
    parse_rules_yaml,
    validate_gmail_config,
    validate_rules_config,
)
from email_labeler.domain import ActionType
from tests.fakes import archive, label, rule

FULL_ENV = {
    "GMAIL_CLIENT_ID": "client-id",
    "GMAIL_CLIENT_SECRET": "client-secret",
    "GMAIL_REFRESH_TOKEN": "refresh-token",
    "GMAIL_USER_EMAIL": "user@example.com",
    "PUBSUB_TOPIC_NAME": "projects/test/topics/gmail",
    "PUBSUB_SERVICE_ACCOUNT_EMAIL": "push@test.iam.gserviceaccount.com",
}


# --- Gmail config (GmailConfigValidatorTests) ---


def test_gmail_config_binds_environment() -> None:
    config = GmailConfig.from_env(FULL_ENV)
    assert config.client_id == "client-id"
    assert config.topic_name == "projects/test/topics/gmail"
    assert config.service_account_email == "push@test.iam.gserviceaccount.com"
    assert validate_gmail_config(config) == []


@pytest.mark.parametrize("missing", sorted(FULL_ENV))
def test_each_missing_variable_reported(missing: str) -> None:
    env = {k: v for k, v in FULL_ENV.items() if k != missing}
    assert validate_gmail_config(GmailConfig.from_env(env)) == [
        f"{missing} environment variable is not set."
    ]


def test_whitespace_counts_as_missing_and_all_errors_reported() -> None:
    errors = validate_gmail_config(GmailConfig.from_env({"GMAIL_CLIENT_ID": "  "}))
    assert len(errors) == 6


# --- Rules deserialization ---


def test_single_rule_with_label_action_binds() -> None:
    result = parse_rules_yaml(
        'rules:\n  - match:\n      from: "@newsletter.com"\n    actions:\n'
        '      - type: label\n        label: "Newsletters"\n'
    )
    assert result.rules[0].match.from_ == "@newsletter.com"
    assert result.rules[0].actions[0].type is ActionType.LABEL
    assert result.rules[0].actions[0].label == "Newsletters"


def test_multiple_rules_bind() -> None:
    result = parse_rules_yaml(
        "rules:\n"
        '  - match: {from: "@newsletter.com"}\n    actions: [{type: label, label: Newsletters}]\n'
        '  - match: {from: "@alerts.example.com"}\n'
        "    actions: [{type: Label, label: Alerts}, {type: ARCHIVE}]\n"
    )
    assert len(result.rules) == 2
    assert [a.type for a in result.rules[1].actions] == [ActionType.LABEL, ActionType.ARCHIVE]


def test_archive_action_has_null_label() -> None:
    result = parse_rules_yaml(
        'rules:\n  - match: {from: "@spam.com"}\n    actions: [{type: archive}]\n'
    )
    assert result.rules[0].actions[0].label is None


@pytest.mark.parametrize(
    "text",
    [
        "Rules:\n  - match: {from: x}\n    actions: [{type: archive}]\n",
        "rules:\n  - Match: {from: x}\n    actions: [{type: archive}]\n",
        "rules:\n  - match: {From: x}\n    actions: [{type: archive}]\n",
        "rules:\n  - match: {subject: x}\n    actions: [{type: archive}]\n",
    ],
)
def test_unknown_or_wrongly_cased_keys_are_rejected(tmp_path: Path, text: str) -> None:
    path = tmp_path / "config.yaml"
    path.write_text(text)
    with pytest.raises(ConfigurationError):
        load_rules(path)


def test_unknown_action_type_is_a_configuration_error() -> None:
    with pytest.raises(ConfigurationError):
        parse_rules_yaml("rules:\n  - match: {from: x}\n    actions: [{type: delete}]\n")


def test_invalid_yaml_is_a_configuration_error() -> None:
    with pytest.raises(ConfigurationError, match="not valid YAML"):
        parse_rules_yaml("rules: [")


def test_non_mapping_is_a_configuration_error() -> None:
    with pytest.raises(ConfigurationError):
        parse_rules_yaml("- a\n- b\n")


# --- Rules validation ---


def test_empty_rules_fail() -> None:
    assert validate_rules_config(RulesConfig()) == [
        "At least one rule must be defined in config.yaml."
    ]


def test_rule_with_zero_actions_fails() -> None:
    assert validate_rules_config(RulesConfig(rules=[rule("@test.com")])) == [
        "Rule[0]: At least one action must be defined."
    ]


def test_label_action_with_empty_label_fails() -> None:
    errors = validate_rules_config(RulesConfig(rules=[rule("@test.com", label(""))]))
    assert errors == ["Rule[0]: Label action must have a non-empty 'label' field."]


def test_valid_config_succeeds() -> None:
    config = RulesConfig(rules=[rule("@n.com", label("N")), rule("@spam.com", archive())])
    assert validate_rules_config(config) == []


# --- Startup loading and reload ---


def test_load_rules_rejects_empty_rules(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text("rules:\n")
    with pytest.raises(ConfigurationError, match="At least one rule must be defined"):
        load_rules(path)


def test_load_rules_requires_file(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="not found"):
        load_rules(tmp_path / "missing.yaml")


def _write_rules(path: Path, from_: str) -> None:
    path.write_text(f"rules:\n  - match: {{from: '{from_}'}}\n    actions: [{{type: archive}}]\n")


def test_rules_provider_sees_edited_file(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    _write_rules(path, "@first.com")
    provider = RulesProvider(path, load_rules(path))
    assert provider.current().rules[0].match.from_ == "@first.com"

    _write_rules(path, "@second.com")
    future = time.time() + 5
    os.utime(path, (future, future))
    assert provider.current().rules[0].match.from_ == "@second.com"


def test_rules_provider_keeps_previous_snapshot_on_broken_file(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    _write_rules(path, "@first.com")
    provider = RulesProvider(path, load_rules(path))
    path.write_text("rules: [")
    future = time.time() + 5
    os.utime(path, (future, future))
    assert provider.current().rules[0].match.from_ == "@first.com"


# --- Watch renewal settings ---


def test_watch_renewal_defaults() -> None:
    assert WatchRenewalSettings.from_env({}) == WatchRenewalSettings(6.0, 12.0)


def test_watch_renewal_reads_dotnet_style_env() -> None:
    settings = WatchRenewalSettings.from_env(
        {"WatchRenewal__IntervalDays": "3", "WatchRenewal__HealthGraceHours": "1.5"}
    )
    assert settings == WatchRenewalSettings(3.0, 1.5)


def test_watch_renewal_rejects_non_numbers() -> None:
    with pytest.raises(ConfigurationError):
        WatchRenewalSettings.from_env({"WatchRenewal__IntervalDays": "soon"})
