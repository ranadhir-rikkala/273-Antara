import re
from pathlib import Path

DEPLOY = Path(__file__).resolve().parent.parent / "deploy"
DAY = 86400


def settings_in(overlay: str) -> dict[str, str]:
    text = (DEPLOY / overlay / "overlay" / "kustomization.yaml").read_text()
    return dict(re.findall(r'path: /data/([A-Z_]+), value: "([^"]*)"', text))


def test_gke_grants_realistic_leases_and_a_four_hour_approval_step() -> None:
    gke = settings_in("gke")
    assert int(gke["ACCESS_READ_SECONDS"]) == 30 * DAY
    assert int(gke["ACCESS_WRITE_SECONDS"]) == 7 * DAY
    assert int(gke["APPROVAL_STEP_SLA_SECONDS"]) == 4 * 3600


def test_local_keeps_short_demo_leases() -> None:
    local = settings_in("local")
    assert int(local["ACCESS_READ_SECONDS"]) < DAY
    assert int(local["ACCESS_WRITE_SECONDS"]) < DAY
