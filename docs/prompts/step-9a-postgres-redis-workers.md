# Step 9a: Postgres, Redis and workers

Done when: the end-to-end suite passes on Postgres + Redis with two workers; a worker stopped in the middle of
a run (killed or shut down) has its run finished by another worker; `docker compose --profile standard up`
serves chats with the API, two workers, Postgres and Redis.

Hargent keeps running as one process on SQLite (`hargent dev`, compose profile `lite`) exactly as today.
Step 9a adds the production setup: several API processes and workers sharing Postgres and Redis.

## Choosing the backends

| Setting | Values | Default |
|---|---|---|
| `HARGENT_DATABASE_URL` | `postgresql://user:pass@host/db` (Postgres, through psycopg) or `sqlite+aiosqlite:///…` | SQLite file in the data folder |
| `HARGENT_REDIS_URL` | `redis://host:6379/0` (`rediss://` for TLS); used with `worker` | none |
| `HARGENT_REDIS_PREFIX` | prefix of every Redis key and channel (several Hargents can share a Redis) | `hargent` |
| `HARGENT_EXECUTOR` | `local` (runs inside the API process) or `worker` (runs in `hargent worker` processes) | `local` |
| `HARGENT_WORKER_CONCURRENCY` | runs one worker process executes at once | `10` |
| `HARGENT_WORKER_IN_API` | with `worker`: the API process also runs a worker | `false` |
| `HARGENT_WORKER_DRAIN_S` | on shutdown, how long a worker waits for its runs to end before handing them back | `30` |

- The database URL picks the storage: SQLite or Postgres. The same URL gives the LangGraph checkpoints and
  store, so Postgres holds everything; there is no separate checkpoint setting.
- Postgres uses **psycopg 3** for both SQLAlchemy and the LangGraph checkpointer: one driver.
  `postgresql://`, `postgres://` and `postgresql+psycopg://` are accepted; another driver
  (`postgresql+asyncpg://`) is refused at startup with the URL to use.
- `hargent.yaml` sets the executor under `executor: {provider: worker, concurrency: 10, in_api: false}`;
  environment variables win, as for other settings.
- With Postgres or the worker executor, `HARGENT_SECRET_KEY` is required: startup stops without it (no
  generated key file).
- Optional extras: `hargent[postgres]` (psycopg, psycopg-pool, `langgraph-checkpoint-postgres`) and
  `hargent[redis]` (`redis`). The Docker image installs both.

## Combinations

| Setup | `HARGENT_EXECUTOR` | Database | Redis | API processes | Workers |
|---|---|---|---|---|---|
| Development, trying Hargent (`hargent dev`, compose `lite`) | `local` | SQLite | no | 1 | none: runs in the API |
| One server on Postgres | `local` | Postgres | no | 1 | none: runs in the API |
| One container that can grow | `worker` + `HARGENT_WORKER_IN_API=true` | Postgres | yes | 1 or more | in each API process, more with `hargent worker` |
| Production (compose `standard`, Helm) | `worker` | Postgres | yes | 1, or 2+ for no downtime and many users | `hargent worker`, as many as the load needs |

Rules, checked at startup:
- **`local`**: the API process runs the runs itself, so there is **one API process**. A second API process
  on the same database would mark the first one's runs failed when it starts, and the stop button would only
  reach runs of the process it hits. `local` uses SQLite or Postgres; it does not use Redis: with
  `HARGENT_REDIS_URL` set, the log warns that Redis is not used.
- **`worker`**: runs go through the Redis queue and are claimed in the database, so any number of API
  processes and workers share them. It requires Postgres and Redis; startup stops with a clear message
  otherwise (SQLite is not shared between processes).
- **`HARGENT_WORKER_IN_API=true`**: only with `worker`; the API process also runs one worker, which takes runs
  from the same queue as separate workers. With `local` it is refused at startup.
- **`HARGENT_WORKER_CONCURRENCY`**: runs at once in each worker, separate or inside an API process. Two
  workers at 10 run up to 20 runs together.
- **`HARGENT_SECRET_KEY`**: required with Postgres or `worker` (every process seals secrets and signs
  sessions with the same key).
- `hargent worker` with `local` is refused: there is no queue to take runs from.

## Postgres

**Repositories**
- `SqlRepositories` runs on Postgres unchanged where it can. Differences found by running the suite on
  Postgres are fixed in the SQL layer, for example: timestamps stored with their time zone, case-insensitive
  email lookups, text search, JSON comparisons.
- `threads.get(for_update=True)` already locks the row on Postgres; `next_seq` (`UPDATE … RETURNING`) gives
  each event its `seq` atomically for every writer.
- The existing migrations run on Postgres; the suite checks `upgrade` from empty and that the models match the
  migrations (no pending autogenerate diff) on both databases.
- Several processes starting together: migrations run under a Postgres advisory lock, so one process migrates
  and the others wait, then find nothing to do.

**Checkpoints**
- `PostgresCheckpointStore`: `AsyncPostgresSaver` and `AsyncPostgresStore` on one psycopg connection pool
  (`autocommit`, `dict_row`, no prepared statements so it works behind PgBouncer), `setup()` at start under
  the same advisory lock.

**Shared state kept in the database**
- A `system_values` table (`key`, `value`, `updated_at`) holds:
  - `setup_token`: the first-run setup token, sealed. The first process to start creates it and prints it;
    the others use the same one, so `/setup` works whichever API process answers.
  - `config_version`: see *Admin changes reach every process*.

## Redis event bus

`RedisEventBus` implements `EventBus` with the same behaviour as `InMemoryEventBus`:
- One Redis stream per thread (`{prefix}:events:{thread_id}`) holds the replay buffer: every published event,
  token deltas included, at most 5,000 entries, kept one hour after the thread's last event.
- `recent` reads the stream; `subscribe` replays the stream after the cursor, then reads new entries: no gap
  and no duplicate, filtered by `(seq, sub)` and channels as in memory.
- One reading connection per process serves all its open streams (one blocking read over the threads
  being watched, fanned out in the process), whatever the number of open SSE connections.
- A slow subscriber is dropped as in memory; the client reconnects and replays.

## Worker executor

`WorkerExecutor` implements `Executor`.

One rule for everything between processes: **Redis wakes processes up; the database holds the truth.**
Cancel and admin changes are sent as Redis pub/sub messages, for speed. A message missed while a process
reconnects to Redis only delays it, because each process also checks the database: at start, after
reconnecting to Redis, and (workers) before each run and at each lease renewal.

**Runs table** (migration `0016`): `claimed_by` (worker id), `lease_expires_at`, `attempts`,
`cancel_requested_at`.

**Queue and claim**
- `submit` pushes the run id on a Redis list (`{prefix}:runs`).
- A worker takes ids from the list while it has free slots and claims the run in the database:
  `pending → running` with `claimed_by`, `lease_expires_at = now + 30 s`, `attempts + 1`. A run already
  claimed or cancelled is skipped, so a duplicate id in the queue is harmless.
- While the run executes, the worker renews the lease every 10 s.

**Cancel**
- `cancel` sets `cancel_requested_at` on the run and publishes the run id on `{prefix}:cancel`; the worker
  running it cancels the task and the run ends `cancelled` as with the local executor. The worker also checks
  `cancel_requested_at` when it renews the lease, so a cancel whose message was missed still stops the run
  within 10 s. A run still `pending` is cancelled in the database, as today.

**Lease reaper** (in every worker, every 15 s; each update is conditional, so workers never act twice)
- A `running` run whose lease expired (its worker died): back to `pending` and pushed again while `attempts`
  is below 3; then `failed` with "The worker running this run stopped".
- A `pending` run not claimed for 60 s (its queue entry was lost): pushed again.
- The lease (30 s), renewal (10 s), reaper (15 s) and unclaimed (60 s) times are settings of the executor, so
  tests use short ones.

**Shutdown** (`SIGTERM`)
- The worker stops taking runs and waits up to `HARGENT_WORKER_DRAIN_S` for its runs to end.
- Runs still going are cancelled inside the worker, set back to `pending` without counting the attempt, and
  pushed again.

**Running a run again**
- A run that runs again continues from its last checkpoint: when the thread's latest checkpoint belongs to
  this run, the graph is resumed without input instead of adding the user message a second time.
- Work done after that checkpoint is done again: a tool call that was running when the worker stopped runs
  again. The docs say so (tool calls are at least once across worker failures).
- `run.started` carries `attempt`. When a run starts again, the chat drops the message the earlier worker
  left unfinished (streamed but never completed).
- The run's time limit counts from its first start (`started_at` is set once), not from each attempt.

**Inbox expiry** runs in every worker (and in the API process with the local executor). Expiring an item is a
conditional update (`pending → expired`); only the process that expired the run's last item resumes the run.

**Start-up recovery**: with the local executor (one API process), runs left `pending` or `running` are
marked failed at start, as today. With workers, the reaper handles them instead; API processes never touch
runs at start.

## Admin changes reach every process

Agents, MCP servers, model providers, skills, plugins and agent additions are loaded into each process's
memory. A change made through one API process must reach the other API processes and the workers.
- After each successful admin change, the process that made it increments `config_version` in the database
  and publishes the new version on `{prefix}:config`; every process that sees a newer version reloads that
  configuration from the database (`AdminService.reload()`: agents, servers, providers, skills, additions;
  removed ones disappear; caches keyed by version are dropped).
- A worker also checks `config_version` before each run, and every process checks it after reconnecting to
  Redis, so a missed message never leaves a process on an old configuration.
- With one process (local executor, no Redis) nothing changes: the change applies in memory as today.

## Processes and commands

- `hargent serve --app main:app`: the API and UI. With `HARGENT_EXECUTOR=worker` it submits runs to Redis
  and runs no runs itself (unless `HARGENT_WORKER_IN_API=true`).
- `hargent worker --app main:app [--concurrency N]`: runs runs. It builds the same `Hargent(...)` as the API
  (same code agents and LangGraph graphs) without serving HTTP; `--app` and `hargent.yaml` work as for
  `serve`. Logs say which worker id it uses.
- `hargent dev`: unchanged (SQLite, in-process).

## Docker Compose

- Profile `standard`: `api` (API + UI), `worker` (2 replicas), `postgres` (17, with a volume), `redis`
  (7); health checks; the API and workers wait for healthy Postgres and Redis. Workers get a
  `stop_grace_period` longer than `HARGENT_WORKER_DRAIN_S` (Docker's default 10 s would kill them first).
- `.env` gives `HARGENT_SECRET_KEY` and `POSTGRES_PASSWORD` (`hargent init` writes both); `deploy/hargent.yaml`
  as in `lite`.
- `deploy/compose.test.yml`: Postgres and Redis only, on `127.0.0.1:55432` and `127.0.0.1:56379`, without
  volumes, for the tests and local development.

## Contract suites

`hargent.testing.contracts` holds one suite per interface, run on every implementation:
- `Repositories`: SQLite and Postgres (active-run index, `transition`, `next_seq` under concurrent writers,
  `for_update`, the oauth flows, skills files).
- `EventBus`: memory and Redis (replay after a cursor, no gap between replay and live, channel filter,
  slow subscriber dropped, several subscribers).
- `Executor`: local and worker (submit, cancel pending, cancel running, drain on stop).
- `CheckpointStore`: SQLite and Postgres.

Custom implementations can run the same suites in their own tests.

## Tests

- The backend tests are chosen by environment: `HARGENT_TEST_DATABASE_URL` and `HARGENT_TEST_REDIS_URL`
  set (e.g. with `deploy/compose.test.yml`) run the whole end-to-end suite on Postgres + Redis with the
  worker executor and two workers; unset, the suite runs on SQLite in one process as today. The Postgres and
  Redis contract suites are skipped when the URLs are unset.
- Each test gets a fresh database (created from a migrated template database, so it is fast) and its own
  Redis prefix.
- Two workers share the runs of several threads; each run is executed once.
- A worker process killed during a run (`kill -9` on a real `hargent worker`): the reaper puts the run back,
  the other worker finishes it from the last checkpoint, the user message is in the history once, and the
  chat shows one answer.
- A worker shut down during a run: the run goes back to the queue at once and another worker finishes it.
- A run whose worker dies three times ends `failed`.
- Cancel from the API reaches the worker running the run; with the cancel message lost, the run still stops
  at the next lease renewal.
- An SSE stream on one API process gets the events of a run executed by a worker, token deltas included;
  reconnecting with `Last-Event-ID` resumes without gap.
- An agent changed through one API process is used by the next run on a worker, and listed by the other API
  process; a deleted MCP server disappears everywhere. A process that was disconnected from Redis during the
  change has it after reconnecting.
- `/setup` with the printed token works on a second API process.
- Two processes starting together on an empty Postgres database: migrations run once.
- Inbox expiry with two workers: each expired item resumes its run once.
- Startup refuses the worker executor without Postgres or Redis, Postgres without `HARGENT_SECRET_KEY`,
  `HARGENT_WORKER_IN_API` with `local`, and `hargent worker` with `local`; `local` with a Redis URL logs a
  warning.

## Changes to ARCHITECTURE.md

- 2: Postgres through psycopg 3 for SQLAlchemy and the checkpointer.
- 6.1: storage chosen by the database URL, executor by `HARGENT_EXECUTOR` or `executor` in `hargent.yaml`
  (`concurrency`, `in_api`); the Redis event bus comes with `worker`.
- 8.3: "Redis wakes processes up; the database holds the truth"; the claim, lease, reaper, cancel, shutdown
  and running-again rules above; tool calls are at least once across worker failures.
- 9.3: the Redis stream per thread, its limits and the one reading connection per process.
- 16: the settings above; `HARGENT_SECRET_KEY` required with Postgres or workers; the `.env` example uses
  `postgresql://` and `HARGENT_EXECUTOR`.
- 18: the *Combinations* table and rules above; compose profile `standard` without the scheduler yet (step
  9b); the test compose file; admin changes reaching every process (`config_version`).
- 19.4: tests on Postgres + Redis chosen by `HARGENT_TEST_*` variables.

## Changes to PLAN.md

- Step 9 in two parts: 9a (this plan) and 9b (scheduler, queued messages, live lists, retention, Helm).
