"""Build A2UI v1.0 surfaces from data the harness already computed. The model never writes UI."""

from typing import Any

A2UI_VERSION = "1.0"
BASIC_CATALOG = "https://a2ui.org/specification/v1_0/catalogs/basic/catalog.json"
# The basic catalog's Text renderer accepts only these variants (checked against @a2ui/web_core 0.16.1).
TEXT_VARIANTS = ("caption", "body")
KIND_NAMES = {"access": "Access request", "ticket": "Ticket", "incident": "Incident"}


def _text(component_id: str, text: str, variant: str) -> dict[str, Any]:
    return {"id": component_id, "component": "Text", "text": text, "variant": variant}


def _spoken(seconds: int) -> str:
    size, unit = (86400, "day") if seconds >= 86400 else (3600, "hour")
    count = max(1, round(seconds / size))
    return f"{count} {unit}{'' if count == 1 else 's'}"


def request_surface(item: dict[str, Any]) -> list[dict[str, Any]]:
    lines = [
        _text("kind", KIND_NAMES.get(item["kind"], item["kind"]), "caption"),
        _text("title", item["title"], "body"),
        _text("status", item["status"], "body"),
    ]
    if item.get("requested_seconds"):
        seconds = int(item["requested_seconds"])
        lines.append({**_text("duration", f"For {_spoken(seconds)}", "caption"), "seconds": seconds})
    if item.get("detail"):
        lines.append(_text("detail", f"Reason: {item['detail']}", "caption"))
    if item.get("note"):
        lines.append(_text("note", f"Approver's note: {item['note']}", "caption"))
    if item.get("expires_at"):
        lines.append(_text("expires", f"Ends {item['expires_at'][:10]}, then removed automatically", "caption"))
    components = [
        {"id": "root", "component": "Card", "child": "body"},
        {"id": "body", "component": "Column", "children": [line["id"] for line in lines]},
        *lines,
    ]
    return [
        {
            "version": A2UI_VERSION,
            "createSurface": {
                "surfaceId": f"request-{item['id']}",
                "catalogId": BASIC_CATALOG,
                "components": components,
            },
        }
    ]


def find_request(items: list[dict[str, Any]], request_id: str | None) -> dict[str, Any] | None:
    return next((item for item in items if request_id and item["id"] == request_id), None)
