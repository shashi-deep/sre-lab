"""Six backups whose job reported success, and what a restore drill says about them.

python demo.py
"""

import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import drill
from faults import ACCOUNTS, FAULTS, Shop
from server import PROGRAMS, call


def examine(folder: Path, make) -> tuple[bool, drill.Result]:
    case = make(folder)
    return case.job_ok, drill.run(case.restore, case.disaster)


def undo_a_mistake(folder: Path) -> tuple[int, drill.Result]:
    """Somebody drops a table on the wrong server. Restore to the moment before it."""
    shop = Shop(folder)
    base = shop.base_backup()
    time.sleep(3)
    before = shop.server.sql("SELECT clock_timestamp()")
    time.sleep(0.5)
    shop.server.sql("DROP TABLE accounts")
    time.sleep(3)
    shop.lose()
    rows = []

    def restore():
        server = drill.restore_files(base, shop.archive, folder / "restored", until=before)
        rows.append(int(server.sql("SELECT count(*) FROM accounts")))
        return server

    result = drill.run(restore, datetime.fromisoformat(before))
    return rows[0], result


def main() -> None:
    print(call("postgres", "--version").strip())
    with tempfile.TemporaryDirectory() as root, ThreadPoolExecutor(3) as pool:
        folders = [Path(root) / str(number) for number in range(len(FAULTS))]
        print("\n=== 1. The backup job, the restored server, and the drill")
        print(f"{'fault':<35}{'job':<5}{'starts':<8}drill")
        for fault, (job_ok, result) in zip(
            FAULTS, pool.map(examine, folders, FAULTS.values()), strict=True
        ):
            verdict = "PASS" if result.passed else "FAIL"
            job, starts = "ok" if job_ok else "error", "yes" if result.starts else "no"
            detail = "; ".join(result.problems)
            if result.passed:
                detail = f"lost {result.lost_seconds:.1f} s, up in {result.restore_seconds:.1f} s"
            print(f"{fault:<35}{job:<5}{starts:<8}{verdict}  {detail}")

        back, result = undo_a_mistake(Path(root) / "mistake")
        print("\n=== 2. DROP TABLE accounts, undone with point-in-time recovery")
        print(f"rows in the restored table      {back} of {ACCOUNTS}")
        print(f"time lost before the mistake    {result.lost_seconds:.1f} s")


if __name__ == "__main__":
    sys.exit("PostgreSQL server programs not found, set PG_BIN") if not PROGRAMS else main()
