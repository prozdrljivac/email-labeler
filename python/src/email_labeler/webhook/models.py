"""Pub/Sub push envelope and Gmail notification payloads (mirrors Endpoints/PubSubMessage.cs)."""

from __future__ import annotations

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, StrictInt


class PubSubMessagePayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    data: str = Field(validation_alias=AliasChoices("data", "Data"))
    message_id: str = Field(
        default="", validation_alias=AliasChoices("messageId", "MessageId", "message_id")
    )
    publish_time: str = Field(
        default="", validation_alias=AliasChoices("publishTime", "PublishTime", "publish_time")
    )


class PubSubPushEnvelope(BaseModel):
    model_config = ConfigDict(extra="ignore")

    message: PubSubMessagePayload = Field(validation_alias=AliasChoices("message", "Message"))
    subscription: str = Field(
        default="", validation_alias=AliasChoices("subscription", "Subscription")
    )


class GmailNotification(BaseModel):
    """Decoded `message.data`. `historyId` must be a JSON number, as in System.Text.Json."""

    model_config = ConfigDict(extra="ignore")

    email_address: str = ""
    history_id: StrictInt = Field(default=0, ge=0)

    @classmethod
    def from_json_object(cls, obj: dict[str, object]) -> GmailNotification:
        lowered = {k.lower(): v for k, v in obj.items()}
        return cls(
            email_address=lowered.get("emailaddress") or "",
            history_id=lowered.get("historyid", 0),
        )
