import argparse
import asyncio
import json
import os
import time
from pathlib import Path

import httpx

from agent.triage import classify_by_rules, needs_model
from common.models import Intent
from common.names import TestAccounts

CATALOG = Path(__file__).resolve().parent.parent / "api" / "static" / "suggestions.json"
WARM_LIST = CATALOG.with_name("warm-questions.json")
WARM_PREFIX = TestAccounts.PREFIXES[1]
DONE = {"COMPLETED", "DENIED", "FAILED", "WAITING_APPROVAL", "ESCALATED"}


class Samples:
    """The demo people and suggested questions the helpdesk shows, from api/static/suggestions.json."""

    def __init__(self, catalog: dict, extra: dict[str, list[str]] | None = None) -> None:
        self.extra = extra or {}
        self.users = [(person["user"], ",".join(person["groups"])) for person in catalog["people"]]
        self.chips = [(prompt["q"], set(prompt["groups"])) for tier in catalog["tiers"] for prompt in tier["prompts"]]
        self.browse = [item["q"] for group in catalog["browse"] for item in group["questions"]]


def plain_question(question: str) -> bool:
    intent = classify_by_rules(question)
    return intent == Intent.QUESTION and not needs_model(question, intent)


def plan(samples: Samples, browse: bool) -> list[tuple[str, str, str]]:
    jobs = []
    for user, groups in samples.users:
        mine = set(groups.split(","))
        questions = [question for question, allowed in samples.chips if allowed & mine]
        questions += samples.browse if browse else []
        questions += samples.extra.get(user, [])
        jobs += [
            (f"{WARM_PREFIX}{user}", groups, question)
            for question in dict.fromkeys(questions)
            if plain_question(question)
        ]
    return jobs


async def ask(client: httpx.AsyncClient, user: str, groups: str, question: str, timeout: float) -> tuple[str, bool]:
    headers = {"X-User-Id": user, "X-User-Groups": groups}
    if token := os.environ.get("ANTARA_SERVICE_TOKEN") or os.environ.get("SERVICE_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    run_id = (await client.post("/agent/runs", json={"question": question}, headers=headers)).json()["run_id"]
    started = time.perf_counter()
    while time.perf_counter() - started < timeout:
        response = await client.get(f"/agent/runs/{run_id}", headers=headers)
        if response.status_code == 200 and (state := response.json())["status"] in DONE:
            return state["status"], bool(state.get("cached"))
        await asyncio.sleep(0.5)
    return "TIMEOUT", False


async def wait_for_api(client: httpx.AsyncClient, attempts: int = 30, pause: float = 2.0) -> int:
    for attempt in range(1, attempts + 1):
        try:
            await client.get("/healthz")
            return attempt
        except httpx.TransportError:
            if attempt == attempts:
                raise
            await asyncio.sleep(pause)
    return attempts


async def warm(api: str, concurrency: int, timeout: float, browse: bool) -> None:
    samples = Samples(json.loads(CATALOG.read_text()), json.loads(WARM_LIST.read_text())["questions"])
    jobs = plan(samples, browse)
    gate = asyncio.Semaphore(concurrency)
    tally: dict[str, list[int]] = {f"{WARM_PREFIX}{user}": [0, 0, 0] for user, _ in samples.users}
    started = time.perf_counter()

    async def one(client: httpx.AsyncClient, user: str, groups: str, question: str) -> None:
        async with gate:
            status, cached = await ask(client, user, groups, question, timeout)
        tally[user][0 if cached else 1 if status == "COMPLETED" else 2] += 1
        print(f"{'cached' if cached else status.lower():<10} {user:<11} {question}")

    async with httpx.AsyncClient(base_url=api, timeout=30) as client:
        await wait_for_api(client)
        await asyncio.gather(*(one(client, *job) for job in jobs))
    print(f"\n{len(jobs)} questions in {time.perf_counter() - started:.0f}s")
    for user, (cached, fresh, other) in tally.items():
        print(f"  {user:<11} already cached {cached}, answered now {fresh}, other {other}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Ask every suggested question once per demo user to fill the cache")
    parser.add_argument("--api", default="http://localhost:8000")
    parser.add_argument("--concurrency", type=int, default=3)
    parser.add_argument("--timeout", type=float, default=180)
    parser.add_argument("--browse", action="store_true", help="also warm the Browse panel questions")
    args = parser.parse_args()
    asyncio.run(warm(args.api, args.concurrency, args.timeout, args.browse))


if __name__ == "__main__":
    main()
