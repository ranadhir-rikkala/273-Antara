import re

from agent.routing import ROLES, eligible_roles, match_resource, route_access
from agent.summary import describe_duration
from agent.tools import ACCESS_TARGET
from common.models import ClarifyOption, DirectoryEntry, Resource

HOUR = 3600
DAY = 86400
MAX_OPTIONS = 6
DURATION_CHOICES = (HOUR, DAY, 7 * DAY, 30 * DAY)
UNITS = {"hour": 3600, "day": DAY, "week": 7 * DAY, "month": 30 * DAY}
COUNTS = {"a": 1, "an": 1, "one": 1}
DURATION = re.compile(r"\b(a|an|one|\d{1,3})\s+(hour|day|week|month)s?\b", re.IGNORECASE)
TODAY = re.compile(r"\b(today|for the day)\b", re.IGNORECASE)
SPOKEN_DURATION = re.compile(
    r"\b(?:for\s+)?(?:(?:a|an|one|\d{1,3})\s+(?:hour|day|week|month)s?|today|the day)\b", re.IGNORECASE
)
REASON_AFTER_TARGET = re.compile(r"\s*(?:for|so|because|since|to|as)\b\W*\w+\W+\w+", re.IGNORECASE)
REASON_ANYWHERE = re.compile(
    r"\b(?:because|since|so that|so i can|in order to|for (?:the|my|our|a|an))\s+\w+", re.IGNORECASE
)
CANCEL = re.compile(
    r"^\s*(cancel|never ?mind|nevermind|forget (?:it|that|about it)|stop|no thanks|don't bother)\b", re.IGNORECASE
)
AFFIRM = re.compile(r"^\s*(yes|yep|yeah|yup|sure|correct|right|that one|ok|okay)\b", re.IGNORECASE)
NEW_SUBJECT_WORDS = 6
LEADING_ARTICLE = re.compile(r"^(?:the|our|my|a|an)\s+")
TOKEN = re.compile(r"[a-z0-9]+")
GENERIC = frozenset(
    TOKEN.findall(
        """
    the our my a an to for of on in and or with access need want get give me i we please can could would like
    read write edit view rights role permission permissions some any one that this it is system systems tool
    """
    )
)
KIND_NOUNS = {
    "database": "database",
    "file-share": "file share",
    "vm": "VM",
    "saas": "app",
    "cloud": "cloud account",
    "kubernetes": "namespace",
    "messaging": "topic",
}


def _stem(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def words(text: str) -> set[str]:
    return {_stem(word) for word in TOKEN.findall(text.lower()) if len(word) >= 2 and word not in GENERIC}


def _resource_words(resource: Resource) -> set[str]:
    return words(" ".join((resource.resource_id, resource.name, resource.kind, *resource.aliases)))


def find_resources(text: str, catalog: list[Resource]) -> tuple[Resource | None, list[Resource]]:
    asked = text.strip().lower()
    if not words(asked):
        return None, []
    exact = next((item for item in catalog if item.resource_id == asked), None) or match_resource(asked, catalog)
    if exact:
        return exact, [exact]
    bare = LEADING_ARTICLE.sub("", asked)
    partial = [
        item for item in catalog if any(bare in alias.lower() for alias in (item.resource_id, item.name, *item.aliases))
    ]
    if len(partial) == 1:
        return partial[0], partial
    loose = [item for item in catalog if item in partial or words(asked) & _resource_words(item)]
    return None, loose


def find_people(query: str, people: list[DirectoryEntry]) -> list[DirectoryEntry]:
    text = query.strip().lower()
    exact = [entry for entry in people if text in (entry.user_id.lower(), entry.display_name.lower())]
    return exact or [entry for entry in people if text in entry.user_id.lower() or text in entry.display_name.lower()]


def noun(resources: list[Resource]) -> str:
    kinds = {resource.kind for resource in resources}
    return KIND_NOUNS.get(kinds.pop(), "system") if len(kinds) == 1 else "system"


def resource_options(resources: list[Resource]) -> list[ClarifyOption]:
    return [ClarifyOption(item.name, item.resource_id, item.description, item.risk) for item in resources]


def catalog_choices(catalog: list[Resource], person: DirectoryEntry | None) -> list[Resource]:
    allowed = [item for item in catalog if eligible_roles(person, item)]
    return (allowed or catalog)[:MAX_OPTIONS]


def _approver(resource: Resource, person: DirectoryEntry | None, manager: DirectoryEntry | None, role: str) -> str:
    route = route_access(person, manager, resource, role)
    if route.auto_approve:
        return "Pre-approved"
    if route.approver_id and manager:
        return f"{manager.display_name} approves"
    return "A security lead approves"


def role_options(
    resource: Resource, person: DirectoryEntry | None, manager: DirectoryEntry | None, caps: dict[str, int]
) -> list[ClarifyOption]:
    return [
        ClarifyOption(
            role.capitalize(),
            role,
            f"{_approver(resource, person, manager, role)}, up to {describe_duration(caps[role])}",
        )
        for role in eligible_roles(person, resource) or ROLES
    ]


def duration_options(cap: int) -> list[ClarifyOption]:
    choices = [seconds for seconds in DURATION_CHOICES if seconds <= cap] or [cap]
    return [ClarifyOption(describe_duration(seconds), str(seconds)) for seconds in choices]


def lease_in(text: str) -> int | None:
    found = DURATION.search(text)
    if found:
        count = COUNTS.get(found.group(1).lower()) or int(found.group(1))
        return count * UNITS[found.group(2).lower()]
    return DAY if TODAY.search(text) else None


def justified(text: str) -> bool:
    spoken = SPOKEN_DURATION.sub("", text)
    target = ACCESS_TARGET.search(spoken)
    if target:
        return bool(REASON_AFTER_TARGET.match(spoken[target.end(1) :]))
    return bool(REASON_ANYWHERE.search(spoken))


def cancels(text: str) -> bool:
    return bool(CANCEL.match(text))


def affirms(text: str) -> bool:
    return bool(AFFIRM.match(text))


def changes_subject(text: str) -> bool:
    return text.strip().endswith("?") or len(text.split()) >= NEW_SUBJECT_WORDS
