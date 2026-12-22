from pathlib import Path
from typing import Annotated

from pydantic import Field, SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

type NonEmptyStr = Annotated[str, Field(min_length=1)]
type NonEmptySecret = Annotated[SecretStr, Field(min_length=1)]


class SettingsError(Exception):
    """The environment does not contain a valid configuration."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_ignore_empty=True,
        frozen=True,
        str_strip_whitespace=True,
        # Validation errors would otherwise print rejected values, including secrets.
        hide_input_in_errors=True,
    )

    gmail_client_id: NonEmptyStr
    gmail_client_secret: NonEmptySecret
    gmail_refresh_token: NonEmptySecret
    gmail_user_email: NonEmptyStr

    pubsub_topic_name: Annotated[str, Field(pattern=r"^projects/[^/]+/topics/[^/]+$")]
    pubsub_service_account_email: NonEmptyStr
    pubsub_audience: NonEmptyStr

    sentry_dsn: SecretStr | None = None
    rules_path: Path = Path("/config/config.yaml")
    database_path: Path = Path("/data/email-labeler.db")
    rescan_days: Annotated[int, Field(ge=1)] = 7


def load_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as error:
        problems = [
            f"{str(detail['loc'][0]).upper()}: {detail['msg']}"
            for detail in error.errors(include_input=False)
        ]
        raise SettingsError("\n".join(problems)) from None
