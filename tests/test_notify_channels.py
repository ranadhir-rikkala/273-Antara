import json
import smtplib
from email import message_from_bytes
from urllib.parse import parse_qs

import httpx
import pytest

from notify import channels, render
from notify.models import ChannelError, Outgoing

HOOK = "https://hooks.slack.com/services/T000/B000/secret"
FLOW = "https://prod-01.westus.logic.azure.com/workflows/abc/triggers/manual/paths/invoke"
SLACK_BODY = {"text": "Escalated", "blocks": [{"type": "header"}]}


class Recorder:
    def __init__(self, *answers: httpx.Response) -> None:
        self.answers = list(answers)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.answers.pop(0) if self.answers else httpx.Response(200, json={"ok": True})

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self))


def outgoing(target: str, payload: dict | None = None, delivery_id: int = 41) -> Outgoing:
    return Outgoing(delivery_id, "x", target, 1, payload or SLACK_BODY)


def slack_api(**body) -> httpx.Response:
    return httpx.Response(200, json=body)


async def test_slack_rooms_use_the_bot_and_their_channel_when_both_are_set() -> None:
    api = Recorder(slack_api(ok=True, channel="C0SEC", ts="1.2"))
    slack = channels.SlackChannel(HOOK, "xoxb-token", {"security": "C0SEC"}, api.client)
    receipt = await slack.send(outgoing("#security"))
    [request] = api.requests
    assert str(request.url) == "https://slack.com/api/chat.postMessage"
    assert request.headers["authorization"] == "Bearer xoxb-token"
    assert json.loads(request.content) == {"channel": "C0SEC", **SLACK_BODY}
    assert receipt.detail == {"via": "chat.postMessage", "channel": "C0SEC", "ts": "1.2"}


async def test_slack_rooms_without_a_bot_channel_go_through_the_incoming_webhook() -> None:
    hook = Recorder(httpx.Response(200, text="ok"))
    slack = channels.SlackChannel(HOOK, "xoxb-token", {}, hook.client)
    receipt = await slack.send(outgoing("#ops"))
    assert str(hook.requests[0].url) == HOOK and json.loads(hook.requests[0].content) == SLACK_BODY
    assert receipt.detail == {"via": "incoming-webhook", "room": "ops"}


async def test_slack_direct_messages_look_the_person_up_by_email_and_open_a_dm() -> None:
    api = Recorder(
        slack_api(ok=True, user={"id": "U123"}),
        slack_api(ok=True, channel={"id": "D456"}),
        slack_api(ok=True, channel="D456", ts="9.9"),
    )
    slack = channels.SlackChannel(bot_token="xoxb-token", client=api.client)
    receipt = await slack.send(outgoing("dave@northwind.example"))
    methods = [request.url.path.rsplit("/", 1)[1] for request in api.requests]
    assert methods == ["users.lookupByEmail", "conversations.open", "chat.postMessage"]
    assert parse_qs(api.requests[0].content.decode()) == {"email": ["dave@northwind.example"]}
    assert parse_qs(api.requests[1].content.decode()) == {"users": ["U123"]}
    assert json.loads(api.requests[2].content)["channel"] == "D456"
    assert receipt.detail["ts"] == "9.9"


async def test_slack_people_who_are_not_in_the_workspace_are_unreachable() -> None:
    api = Recorder(slack_api(ok=False, error="users_not_found"))
    with pytest.raises(ChannelError) as raised:
        await channels.SlackChannel(bot_token="xoxb", client=api.client).send(outgoing("zed@x"))
    assert (raised.value.unreachable, raised.value.retryable) == (True, False)
    assert "users_not_found" in str(raised.value)


@pytest.mark.parametrize(("error", "retryable"), [("invalid_auth", False), ("internal_error", True), (None, True)])
async def test_slack_api_errors_are_retried_only_when_they_might_pass(error: str | None, retryable: bool) -> None:
    api = Recorder(slack_api(ok=False, error=error))
    with pytest.raises(ChannelError) as raised:
        await channels.SlackChannel(bot_token="xoxb", rooms={"ops": "C1"}, client=api.client).send(outgoing("#ops"))
    assert raised.value.retryable is retryable and raised.value.unreachable is False


async def test_slack_rate_limits_carry_retry_after() -> None:
    api = Recorder(httpx.Response(429, headers={"Retry-After": "30"}, text="ratelimited"))
    with pytest.raises(ChannelError) as raised:
        await channels.SlackChannel(HOOK, client=api.client).send(outgoing("#ops"))
    assert (raised.value.retryable, raised.value.retry_after) == (True, 30.0)


async def test_slack_without_a_way_to_reach_the_target_says_so() -> None:
    with pytest.raises(ChannelError, match="SLACK_BOT_TOKEN"):
        await channels.SlackChannel(HOOK).send(outgoing("dave@x"))
    with pytest.raises(ChannelError, match="#ops") as raised:
        await channels.SlackChannel(bot_token="xoxb").send(outgoing("#ops"))
    assert raised.value.unreachable


async def test_teams_posts_the_card_to_the_rooms_own_workflow_or_the_default_one() -> None:
    flows = Recorder(httpx.Response(202), httpx.Response(202))
    teams = channels.TeamsChannel(FLOW, {"security": FLOW + "/security", "ops": ""}, client=flows.client)
    card = {"type": "message", "attachments": []}
    receipt = await teams.send(outgoing("#security", card))
    await teams.send(outgoing("#ops", card))
    assert [str(request.url) for request in flows.requests] == [FLOW + "/security", FLOW]
    assert json.loads(flows.requests[0].content) == card
    assert receipt.detail == {"via": "workflow", "status": 202, "target": "#security"}


async def test_teams_direct_messages_need_their_own_workflow() -> None:
    flows = Recorder(httpx.Response(202))
    await channels.TeamsChannel(dm_url=FLOW + "/dm", client=flows.client).send(
        outgoing("dave@x", {"recipient": "dave@x"})
    )
    assert str(flows.requests[0].url) == FLOW + "/dm"
    with pytest.raises(ChannelError, match="TEAMS_DM_WEBHOOK_URL"):
        await channels.TeamsChannel(FLOW).send(outgoing("dave@x"))
    with pytest.raises(ChannelError, match="#ops"):
        await channels.TeamsChannel(dm_url=FLOW).send(outgoing("#ops"))


@pytest.mark.parametrize(("status", "retryable"), [(400, False), (404, False), (408, True), (500, True), (503, True)])
async def test_http_failures_are_retried_only_for_timeouts_limits_and_server_errors(
    status: int, retryable: bool
) -> None:
    flows = Recorder(httpx.Response(status, text="nope"))
    with pytest.raises(ChannelError) as raised:
        await channels.TeamsChannel(FLOW, client=flows.client).send(outgoing("#ops"))
    assert raised.value.retryable is retryable
    assert f"HTTP {status}" in str(raised.value) and raised.value.retry_after is None


async def test_a_network_failure_is_retryable() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    def client() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(down))

    with pytest.raises(ChannelError, match="could not be reached") as raised:
        await channels.TeamsChannel(FLOW, client=client).send(outgoing("#ops"))
    assert raised.value.retryable


async def test_the_webhook_signs_the_exact_body_it_sends() -> None:
    receiver = Recorder(httpx.Response(204))
    webhook = channels.WebhookChannel(
        "https://siem.example/in", "s3cret", receiver.client, clock=lambda: 1_800_000_000.7
    )
    event = {"id": "b:abc", "title": "Escalated"}
    receipt = await webhook.send(outgoing("events", event, delivery_id=77))
    [request] = receiver.requests
    signature = request.headers[render.SIGNATURE_HEADER]
    assert render.verify("s3cret", signature, request.content, 1_800_000_010)
    assert json.loads(request.content) == event
    assert request.headers[render.DELIVERY_HEADER] == "77"
    assert request.headers["content-type"] == "application/json"
    assert receipt.detail == {"via": "webhook", "status": 204}


def test_the_default_http_client_has_a_timeout_and_names_itself() -> None:
    client = channels.http_client()
    assert client.timeout.read == channels.HTTP_TIMEOUT
    assert client.headers["user-agent"] == channels.USER_AGENT


class FakeSmtp:
    instances: list["FakeSmtp"] = []
    failure: Exception | None = None

    def __init__(self, host: str, port: int, timeout: float) -> None:
        self.address, self.timeout = (host, port), timeout
        self.calls: list[str] = []
        self.sent: list = []
        FakeSmtp.instances.append(self)

    def __enter__(self) -> "FakeSmtp":
        return self

    def __exit__(self, *exc: object) -> None:
        self.calls.append("quit")

    def ehlo(self) -> None:
        self.calls.append("ehlo")

    def starttls(self, context: object) -> None:
        self.calls.append("starttls")

    def login(self, user: str, password: str) -> None:
        self.calls.append(f"login:{user}")

    def send_message(self, mail) -> None:
        if FakeSmtp.failure:
            raise FakeSmtp.failure
        self.sent.append(mail)


@pytest.fixture
def smtp():
    FakeSmtp.instances, FakeSmtp.failure = [], None
    yield FakeSmtp
    FakeSmtp.failure = None


EMAIL = {"to": "dave@northwind.example", "subject": "[Antara] Escalated", "text": "plain words", "html": "<p>rich</p>"}


async def test_email_goes_out_over_starttls_with_html_and_a_plain_text_part(smtp) -> None:
    mailer = channels.EmailChannel("smtp.example", 587, "it@northwind.example", "it@northwind.example", "pw", smtp)
    receipt = await mailer.send(outgoing("dave@northwind.example", EMAIL, delivery_id=9))
    [server] = smtp.instances
    assert server.address == ("smtp.example", 587) and server.timeout == channels.SMTP_TIMEOUT
    assert server.calls == ["ehlo", "starttls", "ehlo", "login:it@northwind.example", "quit"]
    [mail] = server.sent
    parsed = message_from_bytes(mail.as_bytes())
    assert (parsed["From"], parsed["To"], parsed["Subject"]) == (
        "it@northwind.example",
        "dave@northwind.example",
        "[Antara] Escalated",
    )
    assert parsed["Message-ID"] == "<antara-delivery-9@northwind.example>"
    assert [part.get_content_type() for part in parsed.walk()][1:] == ["text/plain", "text/html"]
    assert receipt.detail == {
        "via": "smtp",
        "host": "smtp.example",
        "message_id": "<antara-delivery-9@northwind.example>",
    }


async def test_an_open_relay_needs_no_sign_in(smtp) -> None:
    await channels.EmailChannel("relay", 587, "it@x", smtp=smtp).send(outgoing("dave@x", EMAIL))
    assert "login" not in " ".join(smtp.instances[0].calls)


@pytest.mark.parametrize(
    ("failure", "retryable", "unreachable"),
    [
        (smtplib.SMTPRecipientsRefused({"dave@x": (550, b"no such user")}), False, True),
        (smtplib.SMTPAuthenticationError(535, b"bad credentials"), False, False),
        (smtplib.SMTPDataError(451, b"try later"), True, False),
        (smtplib.SMTPDataError(554, b"rejected"), False, False),
        (smtplib.SMTPServerDisconnected("gone"), True, False),
        (ConnectionRefusedError("refused"), True, False),
    ],
)
async def test_mail_server_answers_decide_whether_to_retry(smtp, failure, retryable: bool, unreachable: bool) -> None:
    smtp.failure = failure
    with pytest.raises(ChannelError) as raised:
        await channels.EmailChannel("relay", 587, "it@x", smtp=smtp).send(outgoing("dave@x", EMAIL))
    assert (raised.value.retryable, raised.value.unreachable) == (retryable, unreachable)


def test_a_sender_without_a_domain_still_gets_a_message_id() -> None:
    assert channels.email_message(EMAIL, "antara", 3)["Message-ID"] == "<antara-delivery-3@antara.local>"


async def test_the_preview_sink_accepts_everything() -> None:
    receipt = await channels.PreviewChannel().send(outgoing("dm:dave@x", {"intent": "dm"}))
    assert receipt.detail == {"via": "preview", "intent": "dm"}


SMS_API = "https://api.twilio.com/2010-04-01/Accounts/AC123/Messages.json"
SMS_BODY = {"to": "+14155550100", "body": "[Antara] Queue backlog high"}


def sms(api: Recorder, url: str = "https://api.twilio.com/") -> channels.SmsChannel:
    return channels.SmsChannel("AC123", "auth-token", "+14155550199", url, api.client)


async def test_sms_posts_a_form_to_the_twilio_messages_resource_with_basic_auth() -> None:
    api = Recorder(httpx.Response(201, json={"sid": "SM1", "status": "queued"}))
    receipt = await sms(api).send(outgoing("+14155550100", SMS_BODY))
    [request] = api.requests
    assert str(request.url) == SMS_API
    assert request.headers["authorization"].startswith("Basic ")
    assert parse_qs(request.content.decode()) == {
        "To": ["+14155550100"],
        "From": ["+14155550199"],
        "Body": ["[Antara] Queue backlog high"],
    }
    assert receipt.detail == {"via": "sms", "sid": "SM1", "status": "queued"}


@pytest.mark.parametrize(
    ("answer", "retryable", "unreachable"),
    [
        (httpx.Response(400, json={"code": 21211, "message": "Invalid 'To' Phone Number"}), False, True),
        (httpx.Response(400, json={"code": 21610, "message": "Unsubscribed recipient"}), False, True),
        (httpx.Response(401, json={"code": 20003, "message": "Authenticate"}), False, False),
        (httpx.Response(429, json={"code": 20429, "message": "Too Many Requests"}), True, False),
        (httpx.Response(503, text="unavailable"), True, False),
    ],
)
async def test_sms_provider_answers_decide_whether_to_retry(
    answer: httpx.Response, retryable: bool, unreachable: bool
) -> None:
    with pytest.raises(ChannelError) as raised:
        await sms(Recorder(answer)).send(outgoing("+14155550100", SMS_BODY))
    assert (raised.value.retryable, raised.value.unreachable) == (retryable, unreachable)
    assert f"HTTP {answer.status_code}" in str(raised.value)


async def test_sms_carries_retry_after_and_retries_network_failures() -> None:
    limited = Recorder(httpx.Response(429, headers={"retry-after": "7"}, json={"code": 20429}))
    with pytest.raises(ChannelError) as raised:
        await sms(limited).send(outgoing("+14155550100", SMS_BODY))
    assert raised.value.retry_after == 7.0

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    def client() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(down))

    with pytest.raises(ChannelError) as failed:
        await channels.SmsChannel("AC123", "t", "+1", client=client).send(outgoing("+14155550100", SMS_BODY))
    assert failed.value.retryable is True and "could not be reached" in str(failed.value)


async def test_sms_works_with_any_twilio_compatible_base_url() -> None:
    api = Recorder(httpx.Response(200, json={"sid": "SM2"}))
    await sms(api, "https://example.signalwire.com/api/laml").send(outgoing("+14155550100", SMS_BODY))
    assert str(api.requests[0].url) == "https://example.signalwire.com/api/laml/2010-04-01/Accounts/AC123/Messages.json"
