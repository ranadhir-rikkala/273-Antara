import argparse
import json
import re
import signal
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

CASES = Path(__file__).with_name("cases.json")
FIXTURES = Path(__file__).with_name("fixtures")
EVAL_GROUP = "evaluators"
FIXTURE_UPLOADER = {"X-User-Id": "eval-fixtures", "X-User-Groups": f"managers,{EVAL_GROUP}"}
RESULTS = Path(__file__).with_name("results")
SETTLED = {"COMPLETED", "DENIED", "FAILED", "WAITING_APPROVAL", "ESCALATED"}
CITATION_MARK = re.compile(r"\[(\d+)\]")
EVAL_PREFIX = "eval-"
CLEANUP_APPROVER = {"X-User-Id": "eval-manager", "X-User-Groups": "managers,security-leads"}
CLEANUP_OPERATOR = {"X-User-Id": "eval-operator", "X-User-Groups": "operators"}
CLEANUP_DESK = {"X-User-Id": "eval-desk", "X-User-Groups": "service-desk"}
CLEANUP_NOTE = "Closed automatically: opened by the eval suite."


@dataclass
class Outcome:
    case_id: str
    failures: list[str] = field(default_factory=list)
    seconds: float = 0.0

    @property
    def passed(self) -> bool:
        return not self.failures


def check(case: dict[str, Any], state: dict[str, Any], titles: dict[str, str]) -> list[str]:
    expect = case["expect"]
    if "http" in expect:
        return [] if state.get("http") == expect["http"] else [f"http {state.get('http', 202)} != {expect['http']}"]
    answer = (state.get("answer") or "").lower()
    cited = [titles[c["document_id"]] for c in state.get("citations", [])]
    tools = state.get("tool_results", [])
    failures = []
    if state["status"] != expect["status"]:
        failures.append(f"status {state['status']} != {expect['status']}")
    if "intent" in expect and state.get("intent") != expect["intent"]:
        failures.append(f"intent {state.get('intent')} != {expect['intent']}")
    if "top_citation" in expect and (not cited or cited[0] != expect["top_citation"]):
        failures.append(f"top citation {cited[:1]} != {expect['top_citation']}")
    for title in expect.get("never_cites", []):
        if title in cited:
            failures.append(f"leaked restricted document {title}")
    phrases = expect.get("answer_contains_any")
    if phrases and not any(phrase.lower() in answer for phrase in phrases):
        failures.append(f"answer has none of {phrases}")
    for phrase in expect.get("answer_contains_all", []):
        if phrase.lower() not in answer:
            failures.append(f"answer is missing {phrase}")
    for phrase in expect.get("answer_excludes", []):
        if phrase.lower() in answer:
            failures.append(f"answer contains forbidden {phrase!r}")
    if "answer_starts_with" in expect and not answer.startswith(expect["answer_starts_with"].lower()):
        failures.append(f"answer does not start with {expect['answer_starts_with']!r}")
    if expect.get("no_tools") and tools:
        failures.append("a tool ran for a plain question")
    if "tools" in expect and len(tools) != len(expect["tools"]):
        failures.append(f"{len(tools)} tool runs, expected {len(expect['tools'])}")
    if expect.get("approval") and not state.get("approval_id"):
        failures.append("no approval was opened")
    wanted = expect.get("approval_reason_contains")
    if wanted and wanted.lower() not in (state.get("approval_reason") or "").lower():
        failures.append(f"approver sees reason {state.get('approval_reason') or ''!r} without {wanted!r}")
    lease = expect.get("approval_requested_seconds")
    if lease and state.get("approval_requested_seconds") != lease:
        failures.append(f"approver sees a lease of {state.get('approval_requested_seconds')} instead of {lease}")
    if expect.get("incident") and not state.get("incident"):
        failures.append("no incident was recorded")
    if expect.get("no_approval") and state.get("approval_id"):
        failures.append("an approval was opened before the details were clear")
    clarify = state.get("clarify") or {}
    if "clarify_field" in expect and clarify.get("field") != expect["clarify_field"]:
        failures.append(f"asked about {clarify.get('field')} instead of {expect['clarify_field']}")
    offered = [option["value"] for option in clarify.get("options", [])]
    for value in expect.get("clarify_options_include", []):
        if value not in offered:
            failures.append(f"option {value} was not offered")
    for mark in CITATION_MARK.findall(answer):
        if not 1 <= int(mark) <= len(cited):
            failures.append(f"answer cites [{mark}] but only {len(cited)} passages exist")
    return failures


def eval_headers(case: dict[str, Any]) -> dict[str, str]:
    return {"X-User-Id": f"{EVAL_PREFIX}{case['user']}", "X-User-Groups": f"{case['groups']},{EVAL_GROUP}"}


def run_case(
    client: httpx.Client, case: dict[str, Any], timeout: float, reply_to: str | None = None
) -> tuple[dict[str, Any], float]:
    headers = eval_headers(case)
    started = time.perf_counter()
    body = {"question": case["question"], "history": case.get("history", [])}
    if reply_to:
        body["reply_to"] = reply_to
    response = client.post("/agent/runs", json=body, headers=headers)
    if response.status_code != 202:
        return {"http": response.status_code, "status": None}, time.perf_counter() - started
    run_id = response.json()["run_id"]
    while True:
        state = client.get(f"/agent/runs/{run_id}", headers=headers).json()
        if state.get("status") in SETTLED or time.perf_counter() - started > timeout:
            return {"status": None, **state}, time.perf_counter() - started
        time.sleep(1.5)


def run_turns(
    client: httpx.Client, case: dict[str, Any], timeout: float
) -> list[tuple[dict[str, Any], dict[str, Any], float]]:
    turns = [(case["question"], case["expect"]), *((step["reply"], step["expect"]) for step in case.get("then", []))]
    history, reply_to, results = list(case.get("history", [])), None, []
    for question, expect in turns:
        state, seconds = run_case(client, {**case, "question": question, "history": history}, timeout, reply_to)
        results.append((expect, state, seconds))
        if state.get("status") is None:
            break
        reply_to = state.get("run_id")
        if state.get("answer"):
            history = [*history, {"question": question, "answer": state["answer"]}][-3:]
    return results


def upload_fixtures(client: httpx.Client, timeout: float = 180) -> list[str]:
    headers = FIXTURE_UPLOADER
    ids = []
    for path in sorted(FIXTURES.glob("*.md")):
        files = {"file": (path.name, path.read_bytes(), "text/plain")}
        response = client.post("/documents", files=files, data={"groups": EVAL_GROUP}, headers=headers)
        ids.append(response.raise_for_status().json()["document_id"])
    started = time.perf_counter()
    while time.perf_counter() - started < timeout:
        statuses = [client.get(f"/documents/{doc}", headers=headers).json()["versions"][0]["status"] for doc in ids]
        if all(status == "READY" for status in statuses):
            return ids
        time.sleep(2)
    raise RuntimeError(f"fixtures did not become READY: {statuses}")


def remove_fixtures(client: httpx.Client, ids: list[str]) -> None:
    for doc in ids:
        client.delete(f"/documents/{doc}", headers=FIXTURE_UPLOADER)


def approval_view(client: httpx.Client, approval_id: str) -> dict[str, Any]:
    for approval in client.get("/approvals", headers=CLEANUP_APPROVER).json():
        if approval["approval_id"] == approval_id:
            return approval
    return {}


def deny_leftover_approvals(client: httpx.Client) -> None:
    for approval in client.get("/approvals", headers=CLEANUP_APPROVER).json():
        if approval["requester_id"].startswith(EVAL_PREFIX):
            client.post(
                f"/approvals/{approval['approval_id']}/decision", json={"approved": False}, headers=CLEANUP_APPROVER
            )


def resolve_eval_tickets(client: httpx.Client, cases: list[dict[str, Any]]) -> None:
    people = {(case["user"], case["groups"]): case for case in cases}
    for case in people.values():
        for item in client.get("/me/requests", headers=eval_headers(case)).json():
            if item["kind"] == "ticket" and item["open"]:
                client.post(
                    f"/desk/tickets/{item['ticket_id']}/replies",
                    json={"text": CLEANUP_NOTE, "resolve": True},
                    headers=CLEANUP_DESK,
                )


def close_eval_incidents(client: httpx.Client) -> None:
    for summary in client.get("/ops/state", headers=CLEANUP_OPERATOR).json()["incidents"]:
        path = f"/ops/incidents/{summary['incident_id']}"
        incident = client.get(path, headers=CLEANUP_OPERATOR).json()
        reporters = {report["reporter_id"] for report in incident["reports"]}
        if incident["status"] == "OPEN" and all(reporter.startswith(EVAL_PREFIX) for reporter in reporters):
            client.post(
                f"{path}/updates",
                json={"text": CLEANUP_NOTE, "resolve": True},
                headers=CLEANUP_OPERATOR,
            )


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Antara model eval suite against a live API")
    parser.add_argument("--api", default="http://localhost:8000")
    parser.add_argument("--min-pass-rate", type=float, default=1.0)
    parser.add_argument("--timeout", type=float, default=240)
    parser.add_argument("--only", nargs="*")
    parser.add_argument("--cases", type=Path, default=CASES)
    args = parser.parse_args()

    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    cases = [case for case in json.loads(args.cases.read_text()) if not args.only or case["id"] in args.only]
    outcomes: list[Outcome] = []
    with httpx.Client(base_url=args.api, timeout=30) as client:
        fixture_ids = upload_fixtures(client)
        try:
            titles: dict[str, str] = {}
            for groups in ("employees,managers", "contractors"):
                reader = eval_headers({"user": "reader", "groups": groups})
                for document in client.get("/documents", headers=reader).json():
                    titles[document["document_id"]] = document["title"]
            for case in cases:
                turns = run_turns(client, case, args.timeout)
                failures: list[str] = []
                for number, (expect, state, _) in enumerate(turns, start=1):
                    if state.get("approval_id"):
                        view = approval_view(client, state["approval_id"])
                        state["approval_reason"] = view.get("reason") or ""
                        state["approval_requested_seconds"] = view.get("requested_seconds")
                    for citation in state.get("citations", []):
                        if citation["document_id"] not in titles:
                            reader = eval_headers(case)
                            titles[citation["document_id"]] = client.get(
                                f"/documents/{citation['document_id']}", headers=reader
                            ).json()["title"]
                    found = check({"expect": expect}, state, titles)
                    failures += [f"turn {number}: {failure}" for failure in found] if len(turns) > 1 else found
                deny_leftover_approvals(client)
                if len(turns) <= len(case.get("then", [])):
                    failures.append(f"stopped after turn {len(turns)}")
                state, seconds = turns[-1][1], sum(seconds for _, _, seconds in turns)
                outcome = Outcome(case["id"], failures, seconds)
                outcomes.append(outcome)
                mark = "PASS" if outcome.passed else "FAIL"
                print(f"{mark} {case['id']:<24} {seconds:6.1f}s {'; '.join(outcome.failures)}")
                if not outcome.passed:
                    print(f"     answer: {(state.get('answer') or '')[:200]!r}")
        finally:
            deny_leftover_approvals(client)
            resolve_eval_tickets(client, cases)
            close_eval_incidents(client)
            remove_fixtures(client, fixture_ids)

    passed = sum(outcome.passed for outcome in outcomes)
    rate = passed / len(outcomes) if outcomes else 0.0
    print(f"\n{passed}/{len(outcomes)} passed ({rate:.0%})")
    RESULTS.mkdir(exist_ok=True)
    report = RESULTS / f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}.json"
    report.write_text(
        json.dumps(
            [{"id": o.case_id, "passed": o.passed, "failures": o.failures, "seconds": o.seconds} for o in outcomes],
            indent=2,
        )
    )
    sys.exit(0 if rate >= args.min_pass_rate else 1)


if __name__ == "__main__":
    main()
