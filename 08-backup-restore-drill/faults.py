"""A shop database with a backup job, and ways in which the backup goes wrong quietly.

Each function runs a server under load, takes a backup, loses the server, and returns what the
backup job reported together with a function that restores the backup.
"""

import random
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import drill
from server import PROGRAMS, Server, call

ACCOUNTS = 20_000
SCHEMA = f"""
    CREATE ROLE app LOGIN;
    CREATE TABLE heartbeat (at timestamptz NOT NULL);
    CREATE TABLE accounts (id int PRIMARY KEY, balance int NOT NULL, note text NOT NULL);
    INSERT INTO accounts SELECT n, 0, repeat('x', 100) FROM generate_series(1, {ACCOUNTS}) n;
    GRANT SELECT, UPDATE ON accounts TO app;
"""
# One transfer and one heartbeat in a single transaction. The sum of all balances stays 0.
TRANSFER = """
    BEGIN;
    UPDATE accounts SET balance = balance - 5 WHERE id = {giver};
    UPDATE accounts SET balance = balance + 5 WHERE id = {taker};
    INSERT INTO heartbeat VALUES (clock_timestamp());
    COMMIT;
    SELECT pg_sleep(0.1);
"""


@dataclass
class Case:
    job_ok: bool  # the exit code of the backup job
    disaster: datetime
    restore: Callable[[], Server]


def now() -> datetime:
    return datetime.now(UTC)


class Shop:
    """The live server, with one client that keeps writing until the server is lost."""

    def __init__(self, folder: Path, **settings: str):
        self.folder, self.archive = folder, folder / "archive"
        self.archive.mkdir(parents=True)
        self.server = Server(folder / "live").create()
        copy = f'test ! -f "{self.archive}/%f" && cp "%p" "{self.archive}/%f"'
        # A WAL file is archived when it is full, or after a second.
        defaults = {"archive_mode": "on", "archive_command": copy, "archive_timeout": "1"}
        self.server.configure(**(defaults | settings))
        self.server.start()
        self.server.sql("CREATE DATABASE shop", database="postgres")
        self.server.sql(SCHEMA)
        self.client = threading.Thread(target=self.write)
        self.client.start()

    def write(self) -> None:
        command = [str(PROGRAMS / "psql"), "-X", "-q", "-d", self.server.address()]
        client = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        try:
            while client.poll() is None:
                giver, taker = random.randint(1, 100), random.randint(ACCOUNTS - 100, ACCOUNTS)
                client.stdin.write(TRANSFER.format(giver=giver, taker=taker).encode())
                client.stdin.flush()
                time.sleep(0.05)
        except OSError:
            pass  # the server is gone, and psql with it

    def base_backup(self) -> Path:
        target = self.folder / "base"
        call("pg_basebackup", "-d", self.server.address("postgres"), "-D", target, "-c", "fast")
        return target

    def lose(self) -> datetime:
        """The moment after which nothing can be read from the live server any more."""
        moment = now()
        self.server.stop()
        self.client.join()
        return moment


def shell(script: str) -> bool:
    """Run a backup script the way cron does: only its exit code counts."""
    return subprocess.run(["sh", "-c", script], capture_output=True).returncode == 0


def from_files(shop: Shop, base: Path, job_ok: bool = True) -> Case:
    moment = shop.lose()
    target = shop.folder / "restored"
    return Case(job_ok, moment, lambda: drill.restore_files(base, shop.archive, target))


def from_dump(shop: Shop, dump: Path, job_ok: bool) -> Case:
    moment = shop.lose()
    return Case(job_ok, moment, lambda: drill.restore_dump(dump, shop.folder / "restored"))


def nothing(folder: Path) -> Case:
    shop = Shop(folder)
    base = shop.base_backup()
    time.sleep(8)
    return from_files(shop, base)


def archive_copy_fails(folder: Path) -> Case:
    """The copy fails after a while, and `|| true` tells PostgreSQL that all is well."""
    archive = folder / "archive"
    shop = Shop(folder, archive_command=f'cp "%p" "{archive}/%f" || true')
    base = shop.base_backup()
    time.sleep(2)
    archive.rename(folder / "full-disk")  # nothing can be written to the old path from here on
    time.sleep(8)
    (folder / "full-disk").rename(archive)
    return from_files(shop, base)


def one_wal_file_missing(folder: Path) -> Case:
    shop = Shop(folder)
    base = shop.base_backup()
    time.sleep(2)
    known = set(shop.archive.iterdir())
    time.sleep(8)
    case = from_files(shop, base)
    min(set(shop.archive.iterdir()) - known).unlink()
    return case


def damaged_block(folder: Path) -> Case:
    """A few bytes change on the way to the backup disk. Checksums only notice on a read."""
    shop = Shop(folder)
    path = shop.server.sql("SELECT pg_relation_filepath('accounts')")
    # Otherwise the log could hold a clean copy of the block, and the restore would repair it.
    shop.server.sql("VACUUM accounts")
    shop.server.sql("CHECKPOINT")
    base = shop.base_backup()
    with open(base / path, "r+b") as file:
        file.seek(100 * 8192 + 5000)  # block 100, which the client does not touch
        file.write(b"\0" * 16)
    time.sleep(2)
    return from_files(shop, base)


def dump_fails_in_a_pipe(folder: Path) -> Case:
    """The backup user cannot read a new table. The shell reports the exit code of gzip."""
    shop = Shop(folder)
    shop.server.sql(
        "CREATE ROLE backup LOGIN; GRANT pg_read_all_data TO backup;"
        "ALTER TABLE accounts ENABLE ROW LEVEL SECURITY;"
        "CREATE POLICY all_rows ON accounts TO app USING (true);"
    )
    dump = folder / "shop.sql.gz"
    source = shop.server.address(user="backup")
    ok = shell(f'"{PROGRAMS}/pg_dump" -d "{source}" | gzip > "{dump}"')
    return from_dump(shop, dump, ok)


def dump_without_roles(folder: Path) -> Case:
    """pg_dump saves one database. Users belong to the whole server, so they are not in it."""
    shop = Shop(folder)
    dump = folder / "shop.sql.gz"
    script = f'"{PROGRAMS}/pg_dump" -d "{shop.server.address()}" -f "{folder}/shop.sql"'
    ok = shell(f'set -e; {script}; gzip "{folder}/shop.sql"')
    return from_dump(shop, dump, ok)


FAULTS = {
    "none": nothing,
    "archive copy fails, error ignored": archive_copy_fails,
    "one archived WAL file is missing": one_wal_file_missing,
    "damaged block in the base backup": damaged_block,
    "pg_dump fails inside a pipe": dump_fails_in_a_pipe,
    "pg_dump without the roles": dump_without_roles,
}
