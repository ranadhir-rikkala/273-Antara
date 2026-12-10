import json
from pathlib import Path

import pytest

from agent.triage import classify_by_rules, needs_model
from common.models import Intent

DATA = json.loads((Path(__file__).parents[1] / "api" / "static" / "suggestions.json").read_text())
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


def test_the_demo_has_one_person_per_role() -> None:
    people = [person["user"] for person in DATA["people"]]
    assert people == ["alice", "bob", "sam", "dave", "carol", "erin", "maya", "uma"]
