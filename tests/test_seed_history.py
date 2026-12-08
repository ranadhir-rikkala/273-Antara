from datetime import UTC, datetime

import pytest

from scripts import seed_history

END = datetime(2026, 12, 7, 18, 0, tzinfo=UTC)


def test_the_cli_explains_the_marker_and_needs_a_database(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        seed_history.parse(["--help"])
    assert "5eed5eed" in capsys.readouterr().out
    assert seed_history.run(["--dry-run", "--until", "2026-12-07T18:00:00+00:00"], {}) == 0
    assert "tickets" in capsys.readouterr().out
    assert seed_history.run(["--purge"], {}) == 2
    assert "DATABASE_URL" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        seed_history.parse(["--days", "20"])
    assert "at least 28" in capsys.readouterr().err


def test_the_history_ends_at_the_hour_it_was_asked_for() -> None:
    assert seed_history.anchor(datetime(2026, 12, 7, 18, 42, 9, tzinfo=UTC)) == END
    assert seed_history.anchor(datetime(2026, 12, 7, 18, 42)) == END
