# Step 9b: Scheduler, queued messages, live lists and Helm

Done when: a schedule made in the chat UI runs at its time and its chat shows in the sidebar without
reloading, on SQLite in one process and on Postgres + Redis with workers; a message sent during a run starts
when the run ends; the Helm chart installs on a local Kubernetes cluster and serves chats.

Builds on step 9a (Postgres, Redis, workers).

## Schedules

A schedule sends a task to an agent at set times; each time starts a new chat owned by the schedule's owner.

**What a schedule has** (`Schedule`, 5.5): `name`, `agent`, `task` (the first message), `cron`, `timezone`,
`status` (`active` | `paused`), `owner_id`, `paused_reason`, `last_run_at`, `next_run_at`, timestamps.
`ScheduleRun` (5.5): `schedule_id`, `scheduled_for`, `status` (`pending` | `triggered` | `failed`),
`thread_id`, `error`; one `pending` row per schedule.

**Who makes them**
- Every user makes their own schedules, for the agents they can use. Admins see and pause everyone's.
- `HARGENT_SCHEDULES_PER_USER` (default 20) and `HARGENT_SCHEDULE_MIN_INTERVAL_S` (default 300: at most one
  run every 5 minutes) cap them; a cron that fires more often is refused.

**When they run**
- `cron` is a standard 5-field expression; the UI offers *Every hour*, *Every day at …*, *Weekdays at …*,
  *Every week on … at …* and *Custom* (a cron, with the next three times shown). Times are in the schedule's
  `timezone` (the browser's by default, IANA names), daylight saving included.
- Cron expressions are read with `croniter`.
- *Run now* starts a run at once, besides the planned ones.
- Missed times (scheduler stopped): when it comes back, the latest missed time runs once, then the schedule
  goes on from now; older missed times are skipped.

**What a run does**
- A new thread for the schedule's agent, owned by the owner, titled `<schedule name> · <date>`, with the task
  as its first message; the run has `source: schedule`. The thread keeps `schedule_id`.
- The run uses the owner's access, connections and approvals: a tool that asks for approval puts an item in
  the owner's inbox and the run waits, as in any chat.
- The owner can no longer use the agent, or the agent is gone: the run is not started, the `ScheduleRun` is
  `failed`, and the schedule is paused with the reason shown.

**Scheduler** (8.4)
- `hargent scheduler --app main:app` runs it, one at a time: it holds a leader lock (a Postgres advisory
  lock) and a second scheduler waits for the lock. With the local executor (`hargent dev`, `lite`) the
  scheduler runs inside the API process.
- Every 30 s it claims due `ScheduleRun` rows, creates the thread (idempotent on the `ScheduleRun` id), starts
  the run as the owner and inserts the next pending row, in one transaction.
- It also runs the timed jobs below: skill Git sync and event retention.

**API**
- `GET/POST /api/v1/schedules`, `GET/PATCH/DELETE /api/v1/schedules/{id}` (the user's own), `POST
  /api/v1/schedules/{id}/run` (*Run now*), `GET /api/v1/schedules/{id}/runs` (recent runs with their threads).
- `GET /api/admin/schedules` (everyone's, with owner) and `PATCH /api/admin/schedules/{id}` (pause, resume).

**Chat UI**
- Sidebar: *Scheduled* opens the user's schedules: name, agent, when (in words, e.g. "Weekdays at 08:00"),
  next run, active or paused, *Run now*, edit, delete.
- The schedule form: name, agent, task, when, time zone, active.
- A schedule's page lists its recent runs; each opens its chat. Chats started by a schedule show a clock
  icon in the sidebar.
- Settings → Schedules (admins): everyone's schedules, owner, status; pause and resume.

## Skills: scheduled Git sync

- A skill imported from Git gets *Sync automatically*: off (default), every hour or every day.
- The scheduler runs the due syncs (the same *Sync* as the button). The skill shows the last sync time and
  the last error; a failure leaves the skill as it was and tries again at the next time.

## Queued messages

`POST /threads/{id}/runs` with `multitask: enqueue` (8.2) queues the message instead of refusing it.
- A queued run has status `queued` (8.1: `queued ──active run ends──► pending`). One queued run per thread; a
  second one is refused (`409 message_queued`).
- When the active run ends `completed`, `failed` or `cancelled`, the queued run becomes `pending` and is
  submitted, in the same transaction as the end of the active run. While the thread is `interrupted` the
  queued run waits; it starts when the inbox is resolved and the resumed run ends.
- The queued run can be cancelled like any run. Regenerate and edit are refused while a run is queued.
- Chat UI: during a run the box stays usable; sending shows the message as **Queued** under the answer, with
  a button to remove it. When it starts it becomes a normal message. The box says when a message is already
  queued.

## Live lists: the user's stream

`GET /api/v1/me/stream` (SSE): list-level events for the signed-in user, so the sidebar and inbox stay current
when runs happen elsewhere (schedules, another tab, another device).
- Events: `thread.created`, `thread.updated` (title, status, archived), `thread.deleted`, `inbox.created`,
  `inbox.resolved`, `inbox.expired` (with the thread id), each with the thread's data the sidebar needs.
- No replay: after connecting or reconnecting, the UI reloads the thread list and the inbox once, then
  applies events.
- `EventBus` gets `publish_user(user_id, event)` and `subscribe_user(user_id)`: in memory a fan-out, in Redis
  a pub/sub channel per user (`{prefix}:user:{user_id}`).
- The chat UI opens it once per tab, replaces its own refreshes after sending with it, and shows a new
  scheduled chat at the top of the sidebar as it starts.

## Event retention (9.3)

- Durable events of the last `HARGENT_EVENT_RETENTION_RUNS` runs per thread (default 20) are kept; older
  events are deleted once a day by the scheduler. Messages are read from checkpoints, so the history is
  complete.
- A stream asked `since` a cursor older than what is kept starts from the oldest kept event; the UI already
  reloads the messages on connect.

## Helm chart

`deploy/helm/hargent`:
- Deployments: `api` (HPA on CPU), `worker` (HPA on CPU; optional KEDA `ScaledObject` on the Redis queue
  length), `scheduler` (1 replica).
- A migration `Job` (Helm hook, `hargent db upgrade`); pods run with `HARGENT_AUTO_MIGRATE=false`.
- Postgres and Redis are external (values give their URLs as secret references); no database in the chart.
- Values: image, replicas, resources, `env` and `existingSecret` for secrets, `hargent.yaml` as a ConfigMap,
  Ingress (host, TLS), probes (`/healthz`; workers and the scheduler answer `hargent health` as an exec
  probe).
- Compose profile `standard` gets the `scheduler` service.

## Tests

- Schedules: create, edit, pause, delete, per-user limit and minimum interval; another user's schedule is
  not visible; admins list and pause all.
- With a fake clock, a due schedule starts one run as its owner: the thread has the agent, title and task,
  and the next pending row is set; two schedulers running together start it once.
- Daylight saving: a daily 08:00 schedule in `Europe/Paris` runs at 08:00 local time on both sides of the
  change.
- Missed times run once; an owner who lost access pauses the schedule with the reason.
- An approval in a scheduled run puts an item in the owner's inbox; answering it finishes the run.
- Skill sync: a due hourly sync updates a skill from a new commit; a failing one keeps the skill and records
  the error.
- Queued message: sent during a run, it starts when the run ends and appears in the history after the
  answer; a second one is refused; a cancelled queued run does not start; it waits while the thread is
  interrupted.
- The user's stream: a scheduled run's new thread, a title change and a new inbox item reach the owner's
  stream and no other user's; on memory and on Redis.
- Retention: events of older runs are deleted, the history is unchanged, a stream from an old cursor
  starts at the oldest kept event.
- Helm: `helm lint` and `helm template` with default and full values.
- Browser check: make a schedule with *Every day at …*, *Run now*, the chat appears in the sidebar with the
  clock icon without reloading; a queued message during an answer.

## Changes to ARCHITECTURE.md

- 5.5: `Schedule` (`paused_reason`, `last_run_at`, `next_run_at`) and `ScheduleRun` (`error`) as above;
  threads keep `schedule_id`.
- 6.2: `EventBus.publish_user` and `subscribe_user`.
- 8.1: the `queued` status. 8.2: one queued run per thread, started when the active run ends.
- 8.4: leader lock, missed times, the timed jobs (skill sync, event retention), in-process with the local
  executor.
- 9.3: retention by runs per thread.
- 14.1: `/schedules` endpoints and `GET /me/stream` (added first, as PLAN.md says). 14.2: admin schedules.
- 16: the schedule and retention settings.
- 18: the scheduler in compose `standard`; the Helm chart's parts.

## Changes to PLAN.md

- Step 9b: as above.
