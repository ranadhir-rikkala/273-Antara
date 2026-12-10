from typing import Any

from pydantic_settings import BaseSettings, SettingsConfigDict

from notify import services
from notify.channels import (
    TWILIO_API,
    EmailChannel,
    PreviewChannel,
    SlackChannel,
    SmsChannel,
    TeamsChannel,
    WebhookChannel,
)
from notify.models import EMAIL, PREVIEW, ROOMS, SLACK, SMS, TEAMS, WEBHOOK
from notify.ports import Channel


class ChannelSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    slack_webhook_url: str = ""
    slack_bot_token: str = ""
    slack_channel_security: str = ""
    slack_channel_ops: str = ""
    teams_webhook_url: str = ""
    teams_webhook_url_security: str = ""
    teams_webhook_url_ops: str = ""
    teams_dm_webhook_url: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    webhook_url: str = ""
    webhook_secret: str = ""
    sms_account_sid: str = ""
    sms_auth_token: str = ""
    sms_from_number: str = ""
    sms_api_url: str = TWILIO_API

    def env(self) -> dict[str, str]:
        return {name.upper(): str(value) for name, value in self.model_dump().items()}

    def described(self) -> dict[str, dict[str, Any]]:
        return services.describe(self.env())

    def channels(self) -> dict[str, Channel]:
        described = self.described()
        found: dict[str, Channel] = {PREVIEW: PreviewChannel()}
        if described[SLACK]["configured"]:
            rooms = {room: getattr(self, f"slack_channel_{room}") for room in ROOMS}
            found[SLACK] = SlackChannel(self.slack_webhook_url, self.slack_bot_token, rooms)
        if described[TEAMS]["configured"]:
            rooms = {room: getattr(self, f"teams_webhook_url_{room}") for room in ROOMS}
            found[TEAMS] = TeamsChannel(self.teams_webhook_url, rooms, self.teams_dm_webhook_url)
        if described[EMAIL]["configured"]:
            found[EMAIL] = EmailChannel(
                self.smtp_host, self.smtp_port, self.smtp_from, self.smtp_username, self.smtp_password
            )
        if described[SMS]["configured"]:
            found[SMS] = SmsChannel(self.sms_account_sid, self.sms_auth_token, self.sms_from_number, self.sms_api_url)
        if described[WEBHOOK]["configured"]:
            found[WEBHOOK] = WebhookChannel(self.webhook_url, self.webhook_secret)
        return found


class NotifierSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    antara_public_url: str = "http://localhost:8000"
    node_name: str = ""
    notify_poll_seconds: float = 1.0
    notify_heartbeat_seconds: float = 5.0
    notify_batch: int = 20
    notify_lease_seconds: float = 120.0
    notify_max_attempts: int = 8
