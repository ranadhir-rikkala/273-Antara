from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from agent import clarify
from api.mcp.ports import People
from common.models import DirectoryEntry, Resource, UserContext


class Clarify(Exception):
    pass


def described(value: str, kind: str = "string", **extra: Any) -> dict[str, Any]:
    return {"type": kind, "description": value, **extra}


@dataclass(frozen=True)
class McpTool:
    name: str
    title: str
    description: str
    properties: dict[str, Any] = field(default_factory=dict)
    required: tuple[str, ...] = ()
    read_only: bool = True
    destructive: bool = False
    hints: dict[str, str] = field(default_factory=dict)

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": {"type": "object", "properties": self.properties, "required": list(self.required)},
            "annotations": {"readOnlyHint": self.read_only, "destructiveHint": self.destructive, "title": self.title},
        }


def first_name(name: str) -> str:
    return name.split()[0]


def plural(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def text_of(arguments: Mapping[str, Any], key: str) -> str:
    value = arguments.get(key)
    return "" if value is None or value == [] else str(value).strip()


def flag(arguments: Mapping[str, Any], key: str) -> bool:
    value = arguments.get(key)
    return value is True or str(value).strip().lower() == "true"


def short(identifier: str) -> str:
    return identifier[:8]


def pick(given: str, known: list[str], what: str) -> str:
    key = given.strip().lower()
    if key in known:
        return key
    found = list(dict.fromkeys(item for item in known if item.startswith(key)))
    if not found:
        raise Clarify(f"I could not find {what} {given}.")
    if len(found) > 1:
        raise Clarify(f"Which {what}? " + ", ".join(short(item) for item in found))
    return found[0]


def whole_number(arguments: Mapping[str, Any], key: str, default: int) -> int:
    value = text_of(arguments, key)
    if not value:
        return default
    try:
        return int(value)
    except ValueError as error:
        raise Clarify(f"{key} must be a whole number.") from error


def resolve_person(query: str, people: list[DirectoryEntry]) -> DirectoryEntry:
    found = clarify.find_people(query, people)
    if not found:
        raise Clarify(f"I could not find {query} in the directory.")
    if len(found) > 1:
        raise Clarify(f"Which {query}? " + ", ".join(f"{entry.display_name} ({entry.user_id})" for entry in found))
    return found[0]


def resolve_resource(query: str, resources: list[Resource]) -> Resource:
    exact, found = clarify.find_resources(query, resources)
    if exact:
        return exact
    if found:
        raise Clarify(f"Which {query}? " + ", ".join(item.resource_id for item in found))
    raise Clarify(f"I could not find {query}. Resources: " + ", ".join(item.resource_id for item in resources))


async def person_or_me(arguments: Mapping[str, Any], actor: UserContext, ops: People) -> DirectoryEntry:
    people = await ops.people()
    query = text_of(arguments, "person")
    if query:
        return resolve_person(query, people)
    return next(
        (entry for entry in people if entry.user_id == actor.user_id), DirectoryEntry(actor.user_id, actor.user_id)
    )
