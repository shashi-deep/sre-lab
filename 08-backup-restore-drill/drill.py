"""Restore a backup to a scratch server and decide whether it would have saved the service.

A server that starts proves little. The drill checks four things a user would notice: how old the
newest data is, whether every row can be read, whether the books balance, and whether the
application can log in.
"""

import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from server import PROGRAMS, CommandError, Server


@dataclass
class Limits:
    lost_seconds: float = 5.0
    restore_seconds: float = 60.0


@dataclass
class Result:
    starts: bool = False
    restore_seconds: float = 0.0
    lost_seconds: float | None = None
    problems: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return self.starts and not self.problems


def restore_files(backup: Path, archive: Path, target: Path, until: str = "") -> Server:
    """A base backup plus the archived WAL, up to the end or up to the time `until`."""
    subprocess.run(["cp", "-R", str(backup), str(target)], check=True)
    server = Server(target)
    settings = {"archive_mode": "off", "restore_command": f'cp "{archive}/%f" "%p"'}
    if until:
        settings |= {"recovery_target_time": until, "recovery_target_action": "promote"}
    server.configure(**settings)
    (target / "recovery.signal").touch()
    server.start()
    # It accepts connections while it is still replaying. A check at that point sees old data.
    while server.sql("SELECT pg_is_in_recovery()", database="postgres") == "t":
        time.sleep(0.05)
    return server


def restore_dump(dump: Path, target: Path) -> Server:
    """A plain SQL dump, loaded the way most runbooks do it: without stopping at an error."""
    server = Server(target).create()
    server.start()
    server.sql("CREATE DATABASE shop", database="postgres")
    unpacked = subprocess.Popen(["gunzip", "-c", str(dump)], stdout=subprocess.PIPE)
    psql = [str(PROGRAMS / "psql"), "-X", "-q", "-d", server.address()]
    subprocess.run(psql, stdin=unpacked.stdout, capture_output=True, check=True)
    unpacked.wait()
    return server


def reason(text: str) -> str:
    """The line that says why a psql command failed. Warnings can come before it."""
    for mark in ("ERROR:", "FATAL:"):
        if mark in text:
            return text.split(mark, 1)[1].splitlines()[0].strip()
    return text.splitlines()[0]


def inspect(server: Server, disaster: datetime, limits: Limits, result: Result) -> None:
    """Fill in `result` with what is wrong. Every check runs, whatever the others found."""

    def check(query: str, user: str = "postgres") -> str | None:
        try:
            return server.sql(query, user=user)
        except CommandError as error:
            result.problems.append(reason(str(error)))
            return None

    newest = check("SELECT max(at) FROM heartbeat")
    if newest:
        lost = (disaster - datetime.fromisoformat(newest)).total_seconds()
        result.lost_seconds = lost
        if lost > limits.lost_seconds:
            result.problems.append(f"lost {lost:.1f} s of data, limit {limits.lost_seconds:.0f} s")
    elif newest == "":
        result.problems.append("the heartbeat table is empty")
    # Adding up a column reads every block, so a damaged one is found. A row count may use an index.
    total = check("SELECT coalesce(sum(balance), 0) FROM accounts")
    if total is not None and total != "0":
        result.problems.append(f"accounts do not balance, the sum is {total}")
    rows = check("SELECT count(*) FROM accounts")
    if rows == "0":
        result.problems.append("the accounts table is empty")
    check("SELECT count(*) FROM accounts", user="app")


def run(restore, disaster: datetime, limits: Limits | None = None) -> Result:
    """`restore` is a function that returns a running server."""
    limits, result = limits or Limits(), Result()
    start = time.monotonic()
    try:
        server = restore()
    except (CommandError, subprocess.CalledProcessError) as error:
        result.problems.append(f"the server does not start: {str(error).splitlines()[0]}")
        return result
    result.starts, result.restore_seconds = True, time.monotonic() - start
    try:
        if result.restore_seconds > limits.restore_seconds:
            result.problems.append(f"the restore took {result.restore_seconds:.0f} s")
        inspect(server, disaster, limits, result)
    finally:
        server.stop()
    return result
