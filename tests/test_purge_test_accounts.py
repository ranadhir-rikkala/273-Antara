import pytest

from common.names import is_test_account
from scripts import purge_test_accounts


def test_the_cleanup_needs_a_database(capsys: pytest.CaptureFixture[str]) -> None:
    assert purge_test_accounts.run([], {}) == 2
    assert "DATABASE_URL" in capsys.readouterr().err


def test_the_report_lists_each_table() -> None:
    assert purge_test_accounts.table("Removed:", {"tickets": 3}) == "Removed:\n  tickets                 3"


def test_only_eval_and_warm_accounts_are_test_accounts() -> None:
    assert [is_test_account(user) for user in ("eval-alice", "warm-bob", "alice", "evaluator", None)] == [
        True,
        True,
        False,
        False,
        False,
    ]
