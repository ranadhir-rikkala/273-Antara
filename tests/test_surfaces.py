from api.surfaces import BASIC_CATALOG, find_request, request_surface

ACTIVE = {
    "kind": "access",
    "id": "a1",
    "title": "Read access to production database",
    "status": "Active",
    "detail": "Q4 reconciliation",
    "note": "Read only, please",
    "expires_at": "2026-12-04T12:00:00+00:00",
}


def test_an_access_request_becomes_one_card_built_only_from_harness_data() -> None:
    [message] = request_surface(ACTIVE)
    surface = message["createSurface"]
    assert (
        message["version"] == "1.0" and surface["catalogId"] == BASIC_CATALOG and surface["surfaceId"] == "request-a1"
    )
    components = {component["id"]: component for component in surface["components"]}
    assert components["root"] == {"id": "root", "component": "Card", "child": "body"}
    assert components["body"]["children"] == ["kind", "title", "status", "detail", "note", "expires"]
    assert all(components[child]["component"] == "Text" for child in components["body"]["children"])
    assert components["title"]["text"] == "Read access to production database"
    assert components["expires"]["text"].startswith("Ends 2026-12-04")
    assert {c["variant"] for c in surface["components"] if c["component"] == "Text"} <= {"caption", "body"}


def test_a_card_leaves_out_lines_it_has_no_data_for() -> None:
    waiting = {"kind": "ticket", "id": "t1", "title": "Dock", "status": "Waiting on the service desk"}
    components = request_surface(waiting)[0]["createSurface"]["components"]
    assert components[1]["children"] == ["kind", "title", "status"]
    assert components[2]["text"] == "Ticket"


def test_the_card_for_a_run_is_found_by_its_approval() -> None:
    assert find_request([ACTIVE], "a1") is ACTIVE
    assert find_request([ACTIVE], "a2") is None
    assert find_request([ACTIVE], None) is None


def _duration(seconds: int) -> dict[str, object]:
    components = request_surface({**ACTIVE, "requested_seconds": seconds})[0]["createSurface"]["components"]
    return {component["id"]: component for component in components}["duration"]


def test_an_access_card_says_how_long_the_access_was_asked_for() -> None:
    week = request_surface({**ACTIVE, "requested_seconds": 7 * 86400})[0]["createSurface"]["components"]
    assert week[1]["children"][:4] == ["kind", "title", "status", "duration"]
    assert _duration(7 * 86400) == {
        "id": "duration",
        "component": "Text",
        "text": "For 7 days",
        "variant": "caption",
        "seconds": 604800,
    }
    assert _duration(4 * 3600)["text"] == "For 4 hours"
    assert _duration(86400)["text"] == "For 1 day"
