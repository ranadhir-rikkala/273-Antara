import asyncio
import smtplib
import ssl
import time
from collections.abc import Callable, Mapping
from email.message import EmailMessage
from email.utils import formatdate
from typing import Any

import httpx

from notify import render
from notify.models import ChannelError, ChannelReceipt, Outgoing

SLACK_API = "https://slack.com/api"
HTTP_TIMEOUT = 10.0
SMTP_TIMEOUT = 15.0
USER_AGENT = "Antara-Notifier/1.0"
UNREACHABLE = frozenset({"users_not_found", "user_not_found", "user_disabled", "account_inactive", "cannot_dm_bot"})
PERMANENT = frozenset(
    {
        "invalid_auth",
        "not_authed",
        "invalid_token",
        "token_revoked",
        "token_expired",
        "missing_scope",
        "channel_not_found",
        "not_in_channel",
        "is_archived",
        "invalid_blocks",
        "invalid_arguments",
        "msg_too_long",
        "no_text",
        "restricted_action",
    }
)

TWILIO_API = "https://api.twilio.com"
SMS_UNREACHABLE = frozenset({21211, 21214, 21217, 21408, 21610, 21612, 21614})

ClientFactory = Callable[[], httpx.AsyncClient]


def _json(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=HTTP_TIMEOUT, headers={"User-Agent": USER_AGENT})


def _retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get("retry-after", "")
    try:
        return float(value)
    except ValueError:
        return None


async def _post(client: ClientFactory, service: str, url: str, **request: Any) -> httpx.Response:
    try:
        async with client() as http:
            response = await http.post(url, **request)
    except httpx.HTTPError as error:
        raise ChannelError(f"{service} could not be reached ({type(error).__name__})") from error
    if response.status_code >= 400:
        retryable = response.status_code in (408, 429) or response.status_code >= 500
        detail = response.text.strip()[:200]
        raise ChannelError(
            f"{service} answered HTTP {response.status_code}: {detail}",
            retryable=retryable,
            retry_after=_retry_after(response),
        )
    return response


class SlackChannel:
    def __init__(
        self,
        webhook_url: str = "",
        bot_token: str = "",
        rooms: Mapping[str, str] | None = None,
        client: ClientFactory = http_client,
    ) -> None:
        self._webhook_url = webhook_url
        self._bot_token = bot_token
        self._rooms = dict(rooms or {})
        self._client = client

    async def _call(self, method: str, **request: Any) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self._bot_token}"}
        response = await _post(self._client, "Slack", f"{SLACK_API}/{method}", headers=headers, **request)
        body = response.json()
        if body.get("ok"):
            return body
        error = str(body.get("error") or "unknown_error")
        raise ChannelError(
            f"Slack {method} failed: {error}",
            retryable=error not in PERMANENT and error not in UNREACHABLE,
            unreachable=error in UNREACHABLE,
        )

    async def _post_message(self, channel: str, payload: dict[str, Any]) -> ChannelReceipt:
        body = await self._call("chat.postMessage", json={"channel": channel, **payload})
        return ChannelReceipt(
            {"via": "chat.postMessage", "channel": body.get("channel", channel), "ts": body.get("ts")}
        )

    async def _room(self, room: str, payload: dict[str, Any]) -> ChannelReceipt:
        channel = self._rooms.get(room)
        if self._bot_token and channel:
            return await self._post_message(channel, payload)
        if self._webhook_url:
            await _post(self._client, "Slack", self._webhook_url, json=payload)
            return ChannelReceipt({"via": "incoming-webhook", "room": room})
        raise ChannelError(f"Slack has no channel for #{room}", retryable=False, unreachable=True)

    async def send(self, message: Outgoing) -> ChannelReceipt:
        if message.target.startswith("#"):
            return await self._room(message.target[1:], message.payload)
        if not self._bot_token:
            raise ChannelError("Direct messages need SLACK_BOT_TOKEN", retryable=False, unreachable=True)
        found = await self._call("users.lookupByEmail", data={"email": message.target})
        opened = await self._call("conversations.open", data={"users": found["user"]["id"]})
        return await self._post_message(opened["channel"]["id"], message.payload)


class TeamsChannel:
    def __init__(
        self,
        default_url: str = "",
        room_urls: Mapping[str, str] | None = None,
        dm_url: str = "",
        client: ClientFactory = http_client,
    ) -> None:
        self._default_url = default_url
        self._room_urls = {room: url for room, url in (room_urls or {}).items() if url}
        self._dm_url = dm_url
        self._client = client

    def _url(self, target: str) -> str:
        if target.startswith("#"):
            url = self._room_urls.get(target[1:]) or self._default_url
            missing = f"Teams has no workflow for {target}"
        else:
            url, missing = self._dm_url, "Direct messages need TEAMS_DM_WEBHOOK_URL"
        if not url:
            raise ChannelError(missing, retryable=False, unreachable=True)
        return url

    async def send(self, message: Outgoing) -> ChannelReceipt:
        response = await _post(self._client, "Teams", self._url(message.target), json=message.payload)
        return ChannelReceipt({"via": "workflow", "status": response.status_code, "target": message.target})


class WebhookChannel:
    def __init__(
        self, url: str, secret: str, client: ClientFactory = http_client, clock: Callable[[], float] = time.time
    ) -> None:
        self._url = url
        self._secret = secret
        self._client = client
        self._clock = clock

    async def send(self, message: Outgoing) -> ChannelReceipt:
        body = render.canonical(message.payload)
        headers = {
            "Content-Type": "application/json",
            render.SIGNATURE_HEADER: render.signature(self._secret, int(self._clock()), body),
            render.DELIVERY_HEADER: str(message.delivery_id),
        }
        response = await _post(self._client, "Webhook", self._url, content=body, headers=headers)
        return ChannelReceipt({"via": "webhook", "status": response.status_code})


def email_message(payload: dict[str, Any], sender: str, delivery_id: int) -> EmailMessage:
    mail = EmailMessage()
    mail["From"] = sender
    mail["To"] = payload["to"]
    mail["Subject"] = payload["subject"]
    mail["Date"] = formatdate(usegmt=True)
    mail["Message-ID"] = f"<antara-delivery-{delivery_id}@{sender.partition('@')[2] or 'antara.local'}>"
    mail.set_content(payload["text"])
    mail.add_alternative(payload["html"], subtype="html")
    return mail


class EmailChannel:
    def __init__(
        self,
        host: str,
        port: int,
        sender: str,
        username: str = "",
        password: str = "",
        smtp: Callable[..., smtplib.SMTP] = smtplib.SMTP,
    ) -> None:
        self._host = host
        self._port = port
        self._sender = sender
        self._username = username
        self._password = password
        self._smtp = smtp

    def _deliver(self, mail: EmailMessage) -> None:
        with self._smtp(self._host, self._port, timeout=SMTP_TIMEOUT) as server:
            server.ehlo()
            server.starttls(context=ssl.create_default_context())
            server.ehlo()
            if self._username:
                server.login(self._username, self._password)
            server.send_message(mail)

    async def send(self, message: Outgoing) -> ChannelReceipt:
        mail = email_message(message.payload, self._sender, message.delivery_id)
        try:
            await asyncio.to_thread(self._deliver, mail)
        except smtplib.SMTPRecipientsRefused as error:
            raise ChannelError(
                f"The mail server refused {message.target}", retryable=False, unreachable=True
            ) from error
        except smtplib.SMTPAuthenticationError as error:
            raise ChannelError("The mail server rejected SMTP_USERNAME and SMTP_PASSWORD", retryable=False) from error
        except smtplib.SMTPResponseException as error:
            raise ChannelError(
                f"The mail server answered {error.smtp_code}", retryable=400 <= error.smtp_code < 500
            ) from error
        except (smtplib.SMTPException, OSError) as error:
            raise ChannelError(f"The mail server could not be reached ({type(error).__name__})") from error
        return ChannelReceipt({"via": "smtp", "host": self._host, "message_id": mail["Message-ID"]})


class SmsChannel:
    def __init__(
        self,
        account_sid: str,
        auth_token: str,
        sender: str,
        api_url: str = TWILIO_API,
        client: ClientFactory = http_client,
    ) -> None:
        self._account_sid = account_sid
        self._auth_token = auth_token
        self._sender = sender
        self._url = f"{api_url.rstrip('/')}/2010-04-01/Accounts/{account_sid}/Messages.json"
        self._client = client

    async def send(self, message: Outgoing) -> ChannelReceipt:
        form = {"To": message.payload["to"], "From": self._sender, "Body": message.payload["body"]}
        try:
            async with self._client() as http:
                response = await http.post(self._url, data=form, auth=(self._account_sid, self._auth_token))
        except httpx.HTTPError as error:
            raise ChannelError(f"The SMS provider could not be reached ({type(error).__name__})") from error
        body = _json(response)
        if response.status_code >= 400:
            code = body.get("code")
            detail = str(body.get("message") or response.text.strip())[:200]
            raise ChannelError(
                f"The SMS provider answered HTTP {response.status_code}: {detail}",
                retryable=response.status_code in (408, 429) or response.status_code >= 500,
                retry_after=_retry_after(response),
                unreachable=code in SMS_UNREACHABLE,
            )
        return ChannelReceipt({"via": "sms", "sid": body.get("sid"), "status": body.get("status")})


class PreviewChannel:
    async def send(self, message: Outgoing) -> ChannelReceipt:
        return ChannelReceipt({"via": "preview", "intent": message.payload.get("intent", "")})
