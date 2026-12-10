import json
import re
from pathlib import Path

import pytest

from agent.triage import classify_by_rules, needs_model
from common.models import Intent

ROOT = Path(__file__).parents[1]
DATA = json.loads((ROOT / "api" / "static" / "suggestions.json").read_text())
NORTHWIND = (ROOT / "deploy" / "sql" / "014_northwind.sql").read_text()
PERSON_ROW = r"\('(\w+)', '[^']*', '[^']*', '[^']*', [^,]+, '\{([^}]*)\}'"
SEEDED = {user: set(groups.split(",")) for user, groups in re.findall(PERSON_ROW, NORTHWIND)}
CHIPS = [prompt["q"] for tier in DATA["tiers"] for prompt in tier["prompts"]]
GROUPS = {group["title"]: [item["q"] for item in group["questions"]] for group in DATA["browse"]}
QUESTIONS = CHIPS + [q for label, qs in GROUPS.items() if label != "Requests & incidents" for q in qs]


@pytest.mark.parametrize("question", QUESTIONS)
def test_a_suggested_question_is_answered_without_filing_anything(question: str) -> None:
    assert classify_by_rules(question) == Intent.QUESTION
    assert not needs_model(question, Intent.QUESTION)


def test_the_request_suggestions_take_their_action_paths() -> None:
    requests = GROUPS["Requests & incidents"]
    assert [classify_by_rules(q) for q in requests] == [Intent.ACTION, Intent.ACTION, Intent.INCIDENT, Intent.INCIDENT]


def test_there_are_fourteen_suggestions_and_twenty_one_browse_questions() -> None:
    assert len(CHIPS) == 14
    assert sum(len(qs) for qs in GROUPS.values()) == 21


def test_browse_questions_are_grouped_by_area() -> None:
    assert list(GROUPS) == ["IT support", "Security & compliance", "Engineering & operations", "Requests & incidents"]


def test_no_suggestion_asks_for_restricted_pay_data() -> None:
    assert not [q for q in QUESTIONS if "salary" in q.lower() or "pay band" in q.lower()]


def test_the_switcher_has_one_person_per_role_then_the_seeded_approvers_and_requesters() -> None:
    people = [person["user"] for person in DATA["people"]]
    roles = ["alice", "bob", "sam", "dave", "carol", "erin", "maya", "uma"]
    approvers = ["ravi", "grace", "fiona", "helen", "omar"]
    requesters = ["frank", "owen", "leo", "ivan"]
    assert people == roles + approvers + requesters


def test_every_demo_person_signs_in_with_groups_the_directory_gives_them() -> None:
    assert len(SEEDED) == 29
    for person in DATA["people"]:
        assert set(person["groups"]) <= SEEDED[person["user"]], person["user"]
    for person in DATA["people"][8:]:
        assert set(person["groups"]) == SEEDED[person["user"]], person["user"]
