# Workers in Docker: Postgres, Redis and two workers

The `hargent:dev` image as in production: one API process (API and UI), two workers that run the runs, the
scheduler, Postgres for the data and checkpoints, Redis for the run queue and the event streams, and the demo MCP
server. The agent uses an OpenRouter model (`OPENROUTER_MODEL`, default `openrouter/free`).

```bash
docker build -f deploy/Dockerfile -t hargent:dev .   # once, from the repository root

cd examples/workers-docker
cp .env.example .env                                  # set HARGENT_SECRET_KEY, POSTGRES_PASSWORD, OPENROUTER_API_KEY
docker compose up -d
docker compose logs api | grep -A4 "first-run setup"  # the setup token
```

Open http://localhost:8000, enter the setup token and create the admin account, then chat with
*Assistant*: ask what time it is or for the open tickets (tools of the demo MCP server).

Postgres and Redis are published on this machine only: `127.0.0.1:55433` (user and database `hargent`,
password `POSTGRES_PASSWORD` from `.env`) and `127.0.0.1:56380`, for a database viewer; `POSTGRES_PORT` and
`REDIS_PORT` change them.

## What to try

**Which worker ran each run**

```bash
docker compose exec postgres psql -U hargent -c \
  "select claimed_by, status, attempts, started_at from runs order by started_at desc limit 10"
```

`claimed_by` is the worker id (`<container id>:<pid>:<random>`). Each worker logs its id at start:
`docker compose logs worker | grep "takes up to"`.

**More workers**

```bash
docker compose up -d --scale worker=4
```

Each worker runs up to 10 runs at once (`HARGENT_WORKER_CONCURRENCY`).

**A worker that dies in the middle of an answer.** Ask for a long answer (a 1,000-word story, say), then
kill the worker running it:

```bash
docker kill $(docker compose ps -q worker | head -1)
```

Within about 45 s (its 30 s lease expires, then the next check of another worker), another worker takes
the run and continues from the last checkpoint: the chat drops the unfinished answer and shows the new one.
`attempts` is 2. A tool call that was running when the worker died runs again.

**A worker stopped cleanly** (`docker compose stop worker`, or a new deployment): it waits up to 30 s
(`HARGENT_WORKER_DRAIN_S`) for its runs to end, then hands the rest back to the queue for another worker.

**Cancel**: the stop button reaches the worker running the run, whichever it is.

**Schedules**: the `scheduler` service starts them. Create one under *Scheduled* in the chat (or *Describe it*)
and use *Run now*: a worker runs it. `docker compose logs scheduler` shows each start. A second scheduler
(`--scale scheduler=2`) waits, and takes over within about 30 s if the first one stops.

Workers and the scheduler check with `hargent health` that Postgres and Redis answer (`docker compose ps`).

Data lives in the `postgres-data` and `redis-data` volumes; `docker compose down -v` removes them.
