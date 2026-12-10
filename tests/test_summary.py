from agent.summary import summarize_tool_result

TICKET_ID = "1a2b3c4d-0000-4000-8000-00000000abcd"


def test_ticket_and_access_confirmations_come_from_tool_output() -> None:
    assert summarize_tool_result("create_ticket", {"ticket_id": TICKET_ID, "status": "OPEN"}) == (
        "I created ticket TKT-1a2b3c4d for you. Its status is OPEN."
    )
    assert summarize_tool_result("request_access", {"system": "prod-db", "role": "read"}, "carol") == (
        "Your read access to prod-db was granted after carol approved it."
    )
    assert "couldn't find" in summarize_tool_result("get_ticket_status", {"found": False})


def test_found_ticket_status_and_unknown_tools_are_summarized() -> None:
    found = {"found": True, "ticket_id": TICKET_ID, "title": "Screen lock", "status": "OPEN"}
    assert summarize_tool_result("get_ticket_status", found) == "Ticket TKT-1a2b3c4d (Screen lock) is OPEN."
    assert summarize_tool_result("request_access", {"system": "vpn", "role": "user"}) == (
        "Your user access to vpn was granted."
    )
    assert summarize_tool_result("future_tool", {}) == "Done: future_tool finished."


def test_access_confirmations_say_when_the_access_ends() -> None:
    granted = {"system": "prod-db", "role": "read", "lease_seconds": 30 * 86400}
    assert summarize_tool_result("request_access", granted, "carol") == (
        "Your read access to prod-db was granted after carol approved it. It ends automatically in 30 days."
    )
    assert summarize_tool_result("request_access", {**granted, "lease_seconds": 86400}).endswith("in 1 day.")
    assert summarize_tool_result("request_access", {**granted, "lease_seconds": 7200}).endswith("in 2 hours.")
    assert summarize_tool_result("request_access", {**granted, "lease_seconds": 180}).endswith("in 3 minutes.")
    assert summarize_tool_result("request_access", {**granted, "lease_seconds": 45}).endswith("in 45 seconds.")


def test_incident_messages_use_a_short_reference_and_count_reporters_correctly() -> None:
    from agent.summary import incident_message
    from common.models import IncidentResult

    incident_id = "8dd1c866-210d-493a-a86d-ffe6afed6686"
    assert incident_message(IncidentResult(incident_id, "VPN is down", created=True, reporter_count=1)) == (
        "I opened incident INC-afed6686 for this. The on-call team will follow up."
    )
    assert incident_message(IncidentResult(incident_id, "VPN is down", created=False, reporter_count=1)) == (
        "You already reported this in incident INC-afed6686 (VPN is down). Updates will follow there."
    )
    assert incident_message(IncidentResult(incident_id, "VPN is down", created=False, reporter_count=2)) == (
        "This matches incident INC-afed6686 (VPN is down), which 1 other person has reported. "
        "Updates will follow there."
    )
    assert incident_message(IncidentResult(incident_id, "VPN is down", created=False, reporter_count=7)).startswith(
        "This matches incident INC-afed6686 (VPN is down), which 6 other people have reported."
    )


def test_a_reporter_joining_an_incident_sees_the_latest_service_desk_update() -> None:
    from agent.summary import incident_message
    from common.models import IncidentResult

    incident = IncidentResult(
        "8dd1c866-210d-493a-a86d-ffe6afed6686",
        "VPN is down",
        created=False,
        reporter_count=3,
        latest_update="Moving users to the west gateway.",
    )
    assert incident_message(incident) == (
        "This matches incident INC-afed6686 (VPN is down), which 2 other people have reported. "
        "Latest from the service desk: Moving users to the west gateway."
    )


def test_policy_grants_say_so() -> None:
    assert summarize_tool_result("request_access", {"system": "Jira", "role": "read"}, "policy") == (
        "Your read access to Jira was granted under the pre-approval policy."
    )


def test_a_live_kubernetes_grant_names_its_role_binding() -> None:
    output = {"system": "Kubernetes namespace antara", "role": "write", "binding": "antara-grant-g-1"}
    assert summarize_tool_result("request_access", output) == (
        "Your write access to Kubernetes namespace antara was granted. "
        "Kubernetes role binding antara-grant-g-1 now gives you that access."
    )


def test_a_seeded_ticket_is_named_by_the_end_of_its_id_because_every_seeded_id_starts_the_same() -> None:
    from agent.summary import ticket_reference

    assert ticket_reference("5eed5eed-0a1b-0c2d-8e3f-0123456789ab") == "TKT-456789ab"
    assert ticket_reference("1a2b3c4d-0000-4000-8000-000000000000") == "TKT-1a2b3c4d"
