from pathlib import Path
from typing import Annotated, Any

from pydantic import Field, SecretStr, ValidationError, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class SettingsError(Exception):
    """The environment does not contain a valid configuration."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        frozen=True,
        str_strip_whitespace=True,
        # Validation errors would otherwise print rejected values, including secrets.
        hide_input_in_errors=True,
    )

    gmail_client_id: str
    gmail_client_secret: SecretStr
    gmail_refresh_token: SecretStr
    gmail_user_email: str

    pubsub_topic_name: Annotated[str, Field(pattern=r"^projects/[^/]+/topics/[^/]+$")]
    pubsub_service_account_email: str
    pubsub_audience: str

    sentry_dsn: SecretStr | None = None
    rules_path: Path = Path("/config/config.yaml")
    database_path: Path = Path("/data/email-labeler.db")
    rescan_days: Annotated[int, Field(ge=1)] = 7

    @model_validator(mode="before")
    @classmethod
    def _treat_blank_as_unset(cls, values: dict[str, Any]) -> dict[str, Any]:
        return {name: value for name, value in values.items() if str(value).strip()}


def load_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as error:
        problems = [
            f"{str(detail['loc'][0]).upper()}: {detail['msg']}"
            for detail in error.errors(include_input=False)
        ]
        raise SettingsError("\n".join(problems)) from None
