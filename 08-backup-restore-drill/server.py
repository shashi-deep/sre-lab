"""Start and stop private PostgreSQL servers in a temporary folder. Needs the server programs.

They are searched in PG_BIN, then in PATH, then where Debian and Ubuntu install them.
"""

import glob
import os
import shutil
import socket
import subprocess
from pathlib import Path


def find_programs() -> Path | None:
    if folder := os.environ.get("PG_BIN"):
        return Path(folder)
    if found := shutil.which("pg_ctl"):
        return Path(found).parent
    folders = glob.glob("/usr/lib/postgresql/*/bin")
    return Path(max(folders, key=lambda f: int(f.split("/")[4]))) if folders else None


PROGRAMS = find_programs()


class CommandError(RuntimeError):
    pass


def call(program: str, *args: object) -> str:
    command = [str(PROGRAMS / program), *map(str, args)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=120)
    if result.returncode:
        raise CommandError(f"{program}: {(result.stderr or result.stdout).strip()}")
    return result.stdout


def free_port() -> int:
    with socket.create_server(("127.0.0.1", 0)) as probe:
        return probe.getsockname()[1]


class Server:
    """One data folder, listening on a socket file next to it and on 127.0.0.1."""

    def __init__(self, folder: Path):
        self.folder, self.port = folder, free_port()

    def create(self) -> "Server":
        # Small WAL files, so that a busy second fills several. Checksums find damaged blocks.
        call("initdb", "-D", self.folder, "-U", "postgres", "-A", "trust", "-k", "--wal-segsize=1")
        return self

    def configure(self, **settings: str) -> None:
        with open(self.folder / "postgresql.auto.conf", "a", encoding="utf-8") as file:
            for name, value in settings.items():
                file.write(f"{name} = '{value.replace(chr(39), chr(39) * 2)}'\n")

    def start(self) -> None:
        self.folder.chmod(0o700)
        options = f"-p {self.port} -k {self.folder.parent} -c listen_addresses=127.0.0.1"
        log = self.folder.with_suffix(".log")
        call("pg_ctl", "-D", self.folder, "-l", log, "-o", options, "-w", "-t", "60", "start")

    def stop(self, mode: str = "immediate") -> None:
        call("pg_ctl", "-D", self.folder, "-m", mode, "-w", "stop")

    def address(self, database: str = "shop", user: str = "postgres") -> str:
        return f"host=127.0.0.1 port={self.port} dbname={database} user={user}"

    def sql(self, query: str, database: str = "shop", user: str = "postgres") -> str:
        options = ("-X", "-A", "-t", "-v", "ON_ERROR_STOP=1", "-c", query)
        return call("psql", "-d", self.address(database, user), *options).strip()
