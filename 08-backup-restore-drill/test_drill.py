import subprocess
import time
from datetime import UTC, datetime, timedelta

import drill
import faults
import pytest
from server import PROGRAMS, CommandError, call

needs_postgres = pytest.mark.skipif(not PROGRAMS, reason="needs the PostgreSQL server programs")
NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


class Restored:
    """A restored server that answers each check from a dictionary."""

    def __init__(self, **answers):
        good = {"heartbeat": str(NOW - timedelta(seconds=1)), "sum": "0", "count": "20000"}
        self.answers, self.stopped = good | {"app": "20000"} | answers, False

    def sql(self, query: str, user: str = "postgres") -> str:
        names = ("heartbeat", "sum", "count")
        name = "app" if user == "app" else next(word for word in names if word in query)
        if isinstance(self.answers[name], Exception):
            raise self.answers[name]
        return self.answers[name]

    def stop(self):
        self.stopped = True


def test_a_good_restore_passes():
    result = drill.run(Restored, NOW)
    assert result.passed
    assert result.lost_seconds == 1


@pytest.mark.parametrize(
    ("answers", "problem"),
    [
        ({"heartbeat": str(NOW - timedelta(seconds=9))}, "lost 9.0 s of data, limit 5 s"),
        ({"heartbeat": ""}, "the heartbeat table is empty"),
        ({"sum": "-5"}, "accounts do not balance, the sum is -5"),
        ({"count": "0"}, "the accounts table is empty"),
        ({"sum": CommandError("psql: WARNING:  bad sum\nERROR:  invalid page")}, "invalid page"),
        ({"app": CommandError('psql: FATAL:  role "app" does not exist')}, 'role "app" does not'),
    ],
)
def test_each_check_finds_its_problem_and_the_server_is_stopped(answers, problem):
    server = Restored(**answers)
    result = drill.run(lambda: server, NOW)
    assert not result.passed
    assert len(result.problems) == 1
    assert problem in result.problems[0]
    assert server.stopped


@needs_postgres
def test_transfers_keep_the_live_books_balanced(tmp_path):
    shop = faults.Shop(tmp_path / "shop")
    time.sleep(2)
    totals = shop.server.sql(
        "SELECT sum(balance), count(*) FILTER (WHERE balance <> 0) FROM accounts"
    )
    shop.lose()
    total, moved = totals.split("|")
    assert total == "0"
    assert int(moved) > 0


def test_a_restore_that_takes_too_long_fails():
    def slow():
        time.sleep(0.05)
        return Restored()

    result = drill.run(slow, NOW, drill.Limits(restore_seconds=0.01))
    assert "the restore took" in result.problems[0]


def test_a_server_that_does_not_start_is_a_result_and_not_a_crash():
    def broken():
        raise CommandError("pg_ctl: could not start server")

    result = drill.run(broken, NOW)
    assert not result.starts
    assert not result.passed


@needs_postgres
@pytest.mark.parametrize(
    ("fault", "problem"),
    [
        ("archive copy fails, error ignored", "s of data, limit 5 s"),
        ("one archived WAL file is missing", "s of data, limit 5 s"),
        ("damaged block in the base backup", "invalid page in block 100"),
        ("pg_dump fails inside a pipe", "the accounts table is empty"),
        ("pg_dump without the roles", 'role "app" does not exist'),
    ],
)
def test_the_job_reports_success_the_server_starts_and_the_drill_fails(tmp_path, fault, problem):
    case = faults.FAULTS[fault](tmp_path / "shop")
    result = drill.run(case.restore, case.disaster)
    assert case.job_ok
    assert result.starts
    assert problem in "; ".join(result.problems)


@needs_postgres
def test_a_working_backup_passes_although_it_is_older_than_the_limit(tmp_path):
    case = faults.nothing(tmp_path / "shop")
    result = drill.run(case.restore, case.disaster)
    assert result.problems == []


@needs_postgres
def test_the_restore_is_finished_before_anything_is_checked(tmp_path):
    case = faults.nothing(tmp_path / "shop")
    server = case.restore()
    recovering = server.sql("SELECT pg_is_in_recovery()")
    server.stop()
    assert recovering == "f"


@needs_postgres
def test_pg_verifybackup_finds_the_damaged_block_without_a_restore(tmp_path):
    faults.damaged_block(tmp_path / "shop")
    with pytest.raises(CommandError, match="checksum mismatch"):
        call("pg_verifybackup", "--no-parse-wal", tmp_path / "shop" / "base")


@needs_postgres
def test_the_shell_reports_the_failed_dump_with_pipefail(tmp_path):
    """The usual fix for the pipe, in bash."""
    script = f'set -o pipefail; "{PROGRAMS}/pg_dump" -d "host=127.0.0.1 port=1" | gzip > /dev/null'
    assert subprocess.run(["bash", "-c", script], capture_output=True).returncode != 0
