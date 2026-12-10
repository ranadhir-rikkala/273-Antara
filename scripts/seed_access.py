import argparse
import asyncio
import os
import time
from typing import Any

import httpx

from scripts.access_plan import DECIDE, DONE, LEAVE, PLAN, REQUEST, REVIEW, Ask, next_action, review_open, summary

DESCRIPTION = """Give the Northwind people real access through the normal request and approval flow.

Every step goes through the API as the person who would do it: the requester asks in the catalog, and each
approver in the chain decides in their own inbox. Grants on BigQuery, Cloud Storage, Pub/Sub, Compute and
Kubernetes therefore create real IAM and RBAC bindings. A few requests are left waiting on real approvers,
a Finance access review is started and the governance agent is asked to scan.

Rerunnable: an ask is skipped when the person already holds that access, and a request already in flight
is picked up where it stopped.
"""
SECURITY_LEAD = "dave"
PAUSE_SECONDS = 1.0


def headers(user: str) -> dict[str, str]:
    sent = {"X-User-Id": user, "X-User-Groups": "employees"}
    if token := os.environ.get("ANTARA_SERVICE_TOKEN") or os.environ.get("SERVICE_TOKEN"):
        sent["Authorization"] = f"Bearer {token}"
    return sent


async def get(client: httpx.AsyncClient, path: str, user: str) -> Any:
    return (await client.get(path, headers=headers(user))).raise_for_status().json()


def detail(response: httpx.Response) -> str:
    try:
        return str(response.json().get("detail", response.text))
    except ValueError:
        return response.text


async def drive(client: httpx.AsyncClient, ask: Ask, timeout: float, pause: float) -> str:
    catalog = await get(client, "/catalog", ask.persona)
    name = next((item["name"] for item in catalog["resources"] if item["resource_id"] == ask.resource_id), None)
    if name is None:
        return f"skipped: {ask.resource_id} is not in {ask.persona}'s catalog"
    requested, decided = False, set[int]()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        grants = await get(client, "/catalog/grants", ask.persona)
        items = await get(client, "/me/requests", ask.persona)
        action = next_action(ask, name, grants, items, requested, decided)
        if action.kind in (DONE, LEAVE):
            return action.text
        if action.kind == REQUEST:
            body = {"role": ask.role, "reason": ask.reason, "lease_seconds": ask.lease_seconds}
            response = await client.post(
                f"/catalog/resources/{ask.resource_id}/requests", json=body, headers=headers(ask.persona)
            )
            if response.status_code != 202:
                return f"refused ({response.status_code}): {detail(response)}"
            requested = True
            continue
        if action.kind == DECIDE:
            body = {"approved": True, "comment": ask.note or "Approved"}
            response = await client.post(
                f"/approvals/{action.approval_id}/decision", json=body, headers=headers(action.approver)
            )
            if response.status_code != 202:
                return f"{action.approver} could not decide ({response.status_code}): {detail(response)}"
            decided.add(action.position)
            continue
        await asyncio.sleep(pause)
    return "timed out: check the request in the Approvals page"


async def start_review(client: httpx.AsyncClient) -> str:
    if review_open(await get(client, "/governance/reviews", SECURITY_LEAD)):
        return f"access review '{REVIEW['name']}' is already open"
    response = await client.post("/governance/reviews", json=REVIEW, headers=headers(SECURITY_LEAD))
    if response.status_code != 201:
        return f"access review not started ({response.status_code}): {detail(response)}"
    return f"access review '{REVIEW['name']}' started with {response.json()['items']} grants to certify"


async def scan(client: httpx.AsyncClient) -> str:
    response = await client.post("/governance/scan", headers=headers(SECURITY_LEAD))
    if response.status_code != 202:
        return f"governance scan not started ({response.status_code}): {detail(response)}"
    return f"governance scan {response.json()['status']}"


async def seed(api: str, timeout: float, pause: float, review: bool, scanning: bool) -> list[str]:
    async with httpx.AsyncClient(base_url=api, timeout=60) as client:
        results = []
        for ask in PLAN:
            outcome = await drive(client, ask, timeout, pause)
            print(f"{ask.persona} {ask.role} {ask.resource_id}: {outcome}", flush=True)
            results.append((ask, outcome))
        lines = summary(results)
        if review:
            lines.append(await start_review(client))
        if scanning:
            lines.append(await scan(client))
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--api", default="http://localhost:8000")
    parser.add_argument("--timeout", type=float, default=120, help="seconds to drive one request")
    parser.add_argument("--no-review", action="store_true", help="do not start the Finance access review")
    parser.add_argument("--no-scan", action="store_true", help="do not ask the governance agent to scan")
    args = parser.parse_args()
    lines = asyncio.run(seed(args.api, args.timeout, PAUSE_SECONDS, not args.no_review, not args.no_scan))
    print("\n" + "\n".join(lines))


if __name__ == "__main__":
    main()
