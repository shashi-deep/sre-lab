# 08 Backup restore drill

A drill that restores a PostgreSQL backup to a scratch server and decides whether it would have saved the
service. A backup job can report success for months while it stores nothing useful, and a restored server that
starts can still be missing data. In the
[GitLab outage of 2017](https://about.gitlab.com/blog/postmortem-of-database-outage-of-january-31/) the
`pg_dump` backups had been failing because of a version mismatch, and nobody knew until they were needed.

The demo runs a live server under load, breaks the backup in five quiet ways, loses the server and restores.

## Run it

You need [uv](https://docs.astral.sh/uv/) and the PostgreSQL server programs, on Linux or macOS. On Ubuntu they
come with `apt install postgresql`. If they are not in the usual place, set `PG_BIN` to their folder. The
servers run in a temporary folder and do not touch an existing database.

```
uv run python 08-backup-restore-drill/demo.py      # about a minute
uv run pytest 08-backup-restore-drill
```

## Result

From CI, with PostgreSQL 16:

```
=== 1. The backup job, the restored server, and the drill
fault                              job  starts  drill
none                               ok   yes     PASS  lost 0.3 s, up in 0.3 s
archive copy fails, error ignored  ok   yes     FAIL  lost 8.4 s of data, limit 5 s
one archived WAL file is missing   ok   yes     FAIL  lost 8.4 s of data, limit 5 s
damaged block in the base backup   ok   yes     FAIL  invalid page in block 100 of relation base/16384/16389
pg_dump fails inside a pipe        ok   yes     FAIL  the heartbeat table is empty; the accounts table is empty; role "app" does not exist
pg_dump without the roles          ok   yes     FAIL  role "app" does not exist

=== 2. DROP TABLE accounts, undone with point-in-time recovery
rows in the restored table      20000 of 20000
time lost before the mistake    0.0 s
```

The column `job` is the exit code of the backup, and `starts` says whether the restored server came up. Neither
tells the good backup from the five bad ones.

## What goes wrong

- **Archive copy fails.** The `archive_command` ends in `|| true`. PostgreSQL then believes that the file is safe
  and removes its own copy.
- **One WAL file is missing.** Without a recovery target, the replay stops at the gap and the server opens with
  old data. The only trace is a line in the log.
- **Damaged block.** The server starts, because nothing has read that block yet. `pg_verifybackup` also finds
  this one, and a test shows it.
- **Failure in a pipe.** In `pg_dump | gzip`, the shell reports the exit code of `gzip`. Here the backup user may
  not read a table with row-level security, so the dump stops at the first table. In bash, `set -o pipefail`
  reports it.
- **No roles.** `pg_dump` saves one database, and users belong to the whole server. `pg_dumpall --globals-only`
  saves them.

## How the drill works

- A client writes a heartbeat row with every transaction. The age of the newest one after the restore is the
  data that was lost.
- Transfers between accounts keep the total at 0, so a half-restored state shows up as a wrong sum. Adding up the
  column also reads every block.
- It logs in as the application and not only as the administrator.
- It waits until `pg_is_in_recovery()` is false. PostgreSQL already accepts connections during the replay, and a
  check at that point sees old data. Before this was added, a good backup sometimes appeared to have lost 3 to 5
  seconds.

## Limits

- The database is small and the restore is local, so the restore time says nothing about a large one.
- The faults and the checks were designed together. The drill covers these cases and does not promise to find
  others.
- The heartbeat has to be written by the application, or by a job on the primary. A service without writes at
  night would otherwise look like lost data.
- One schema is built in. For another database, replace the queries in `drill.inspect`.

## Sources and other tools

- [Continuous archiving and point-in-time recovery](https://www.postgresql.org/docs/18/continuous-archiving.html),
  [pg_verifybackup](https://www.postgresql.org/docs/18/app-pgverifybackup.html)
- [pgBackRest](https://pgbackrest.org/) and [Barman](https://pgbarman.org/) take, check and restore backups. They
  are the better choice for a real server, and still need a drill like this one.
