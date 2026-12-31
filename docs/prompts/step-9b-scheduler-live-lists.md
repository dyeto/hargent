# Step 9b: Scheduler, live lists and Helm

Done when: a schedule made in the chat UI runs at its time and its chat shows in the sidebar without
reloading, on SQLite in one process and on Postgres + Redis with workers; the Helm chart passes `helm lint`
and renders with `helm template` with default and full values (scheduler, ingress, external Postgres and
Redis), checked against the Kubernetes schemas offline when a schema checker is available. No cluster is
installed or started for this step; the chart is installed on a real cluster only on request, on a cluster
the user names.

Builds on step 9a (Postgres, Redis, workers).

## Schedules

A schedule sends a task to an agent at set times; each time starts a new chat owned by the schedule's owner.

**What a schedule has** (`Schedule`, 5.5): `name`, `agent`, `task` (the first message), `cron`, `timezone`,
`status` (`active` | `paused`), `owner_id`, `paused_reason`, `last_run_at`, `next_run_at`, timestamps.
A name is unique per owner, ignoring case (unique index on owner and lowercased name): a second "Weekly
summary" is refused with "You already have a schedule named 'Weekly summary'". Different users may use the
same name. The API addresses schedules by id; the name is what users and the schedule tools refer to.
`ScheduleRun` (5.5): `schedule_id`, `scheduled_for`, `status` (`pending` | `triggered` | `skipped` |
`failed`), `thread_id`, `error`; one `pending` row per schedule.

**Who makes them**
- Every user makes their own schedules, for the agents they can use. Admins see and pause everyone's.
- `HARGENT_SCHEDULES_PER_USER` (default 20) and `HARGENT_SCHEDULES_MIN_INTERVAL_S` (default 300: at most one
  run every 5 minutes) cap them; a cron that fires more often is refused.
- `HARGENT_SCHEDULES_ENABLED` (default `true`; `schedules: {enabled: false}` in `hargent.yaml`) turns
  schedules off for an install: *Scheduled*, *Describe it* and Settings → Schedules are hidden, the
  `/schedules` endpoints answer `schedules_disabled`, no agent gets the `schedules` tools (the startup log
  says so for an agent that has them), and stored schedules do not run. Turned on again, they go on from
  their next time (missed times as below). The scheduler loop keeps running the timed jobs (skill sync,
  event retention).

**When they run**
- `cron` is a standard 5-field expression; the UI offers *Every hour*, *Every day at …*, *Weekdays at …*,
  *Every week on … at …* and *Custom* (a cron, with the next three times shown). Times are in the
  schedule's `timezone` (the browser's by default, IANA names), daylight saving included.
- Cron expressions are read with `croniter`.
- *Run now* starts a run at once, besides the planned ones (refused while a run is in progress, see below).
- Missed times (scheduler stopped): when it comes back, the latest missed time runs once, then the schedule
  goes on from now; older missed times are skipped.
- Resuming a paused schedule, or changing its cron or time zone, plans its next time from now: a paused
  schedule does not catch up on the times it missed.
- Deleting a schedule removes its pending time; its chats stay with the owner, with their clock icon.

**What a run does**
- A new thread for the schedule's agent, owned by the owner, titled `<schedule name> · <date> <time>`, with the task
  as its first message; the run has `source: schedule`. The thread keeps `schedule_id`.
- The run uses the owner's access, connections and approvals: a tool that asks for approval puts an item in
  the owner's inbox and the run waits, as in any chat.
- The owner can no longer use the agent, the agent is gone, or the owner is disabled: the run is not
  started, the `ScheduleRun` is `failed`, and the schedule is paused with the reason shown.
- One run in progress per schedule: while the run the schedule last started is still `pending`, `running` or
  waiting for an approval (`interrupted`), a due time does not start a run. Its `ScheduleRun` is `skipped`
  ("previous run still in progress") and the next time is planned as usual. *Run now* is refused with the
  same message. The owner unblocks it by answering the approval or stopping the run; with
  `HARGENT_INBOX_EXPIRY_S` set, a pending approval expires and the run ends on its own. The skipped times on
  the schedule's page say why no new chat started.
- The chat is the owner's like any other: they can write follow-ups in it once the run ends. Follow-up runs
  are not the schedule's: they never block its next time, and the next time starts its own chat.

**Scheduler** (8.4)
- One loop, run as a background task: every 30 s, the process holding the leader lock (a Postgres advisory
  lock; always held on SQLite, one process) claims due `ScheduleRun` rows. A process without the lock tries
  again at its next check, so another one takes over within 30 s when the holder stops. The check interval
  is a setting of the scheduler (`SchedulerTimings`, as `WorkerTimings` in 9a), so tests use a short one
  with a fake clock.
- `hargent scheduler` builds the same `Hargent(...)` as the API and the workers and follows admin changes
  like a worker: it checks `config_version` before each check of due rows, so agent access is current.
- Where it runs, set by `HARGENT_SCHEDULER_IN_API` (unset: follows the executor):

  | `HARGENT_EXECUTOR` | `HARGENT_SCHEDULER_IN_API` | Scheduler |
  |---|---|---|
  | `local` | unset or `true` | inside the API process |
  | `local` | `false` | refused at startup: with `local` the scheduler runs in the API process |
  | `worker` | unset or `false` | `hargent scheduler --app main:app`, a separate process (compose `standard`, Helm) |
  | `worker` | `true` | inside each API process; the lock lets one of them schedule |

  `hargent scheduler` with `local` is refused at startup, as `hargent worker` is. With `local`, runs go to
  the in-process executor; with `worker`, to the Redis queue.
- For each due row it creates the thread (idempotent on the `ScheduleRun` id), creates the run as the owner
  and inserts the next pending row, in one transaction; the run is submitted after the commit. With
  `worker`, a submission lost between the commit and the Redis push is pushed again by the reaper (an
  unclaimed `pending` run, 9a); with `local`, a process stopping there marks the run failed at its next
  start, as for any run.
- It also runs the timed jobs below: skill Git sync and event retention.

**API**
- `GET/POST /api/v1/schedules`, `GET/PATCH/DELETE /api/v1/schedules/{id}` (the user's own), `POST
  /api/v1/schedules/{id}/run` (*Run now*), `GET /api/v1/schedules/{id}/runs` (recent runs with their threads).
- `GET /api/admin/schedules` (everyone's, with owner) and `PATCH /api/admin/schedules/{id}` (pause, resume).

**Chat UI**
- Sidebar: *Scheduled*, with a clock icon, at the top under *New chat* and *Search chats*. It opens the
  user's schedules in the main area (where the chat is): name, agent, when (in words, e.g. "Weekdays at
  08:00"), next run, active or paused, *Run now*, edit, delete. The schedule form and a schedule's page open
  there too.
- The schedule form: name, agent, task, when, time zone, active.
- A schedule's page lists its recent runs, skipped and failed times included with their reason; each run
  opens its chat. Chats started by a schedule show the same clock icon in the sidebar.
- Settings → Schedules (admins): everyone's schedules, owner, status; pause and resume.

**Schedules from the chat**
- A built-in tool entry `schedules` (`builtin_tools: {schedules: true}`), off by default like every built-in
  added after the first ones; admins turn it on per agent. Its tools act for the signed-in user, on their own
  schedules, with the same checks as the form (agent access, per-user limit, minimum interval):
  - `create_schedule(name, task, cron, timezone?, agent?)`: the time zone defaults to the user's and the
    agent to the current one. The chat sends the browser's time zone with each message (`timezone` on
    `POST /threads/{id}/runs`, an IANA name) and the run keeps it for the tools. It asks for approval: the
    card shows the schedule in words ("Weekly summary · Mondays at 09:00, Europe/Paris · next: Mon 5 Jan").
    Returns the schedule and its next three times.
  - `list_schedules()`: the user's schedules, with when in words, next run and status.
  - `update_schedule(name, cron?, task?, timezone?, agent?, active?, new_name?)`: changes one of the user's
    schedules (`active` pauses or resumes it, `new_name` renames it); it asks for approval, the card showing what changes.
- The user describes the schedule in the chat they are in ("every Monday at 9, summarise my tickets"); the
  agent asks for what is missing (day, time, task) as in any conversation, then calls the tool. An invalid
  schedule (too frequent, an agent the user cannot use, a name already taken) returns an error the agent
  explains. The new schedule appears in *Scheduled* like one made with the form.
- *Describe it* on the *Scheduled* page, next to *New schedule*: opens a new chat with an agent that has
  `schedules`, its message box filled with "Create a schedule: " and not sent. `GET /api/v1/agents` marks
  those agents (`schedules: true`); with several the button opens the first one, with none it is hidden. The
  composer accepts a draft text when a chat opens (starters still send at once).

## Skills: scheduled Git sync

- A skill imported from Git gets *Sync automatically*: off (default), every hour or every day. Skills get
  `sync_interval`, `last_synced_at` and `last_sync_error` (migration).
- The scheduler runs the due syncs (the same *Sync* as the button). The skill shows the last sync time and
  the last error; a failure leaves the skill as it was and tries again at the next time.

## Live lists: the user's stream

`GET /api/v1/me/stream` (SSE): list-level events for the signed-in user, so the sidebar and inbox stay current
when runs happen elsewhere (schedules, another tab, another device).
- Events: `thread.created`, `thread.updated` (title, status, archived), `thread.deleted`, `inbox.created`,
  `inbox.resolved`, `inbox.expired` (with the thread id), each with the thread's data the sidebar needs.
- No replay: after connecting or reconnecting, the UI reloads the thread list and the inbox once, then
  applies events. When an API process reconnects to Redis, it closes its open user streams, so the browsers
  reconnect and reload: events published while it was cut off are never silently lost.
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
  Ingress (host, TLS), probes (`/healthz` for the API; `hargent health` as an exec probe for workers and the
  scheduler).
- Worker pods get `terminationGracePeriodSeconds` longer than `HARGENT_WORKER_DRAIN_S` (45 s for the default
  30 s), as `stop_grace_period` in compose, so a stopping worker hands its runs back before it is killed.
- `hargent health` (new command): exits 0 when the database answers, and Redis too with `worker`; 1
  otherwise, with the reason on stderr.
- Compose profile `standard` and the `workers-docker` example get the `scheduler` service
  (`command: hargent scheduler`), so schedules run there.

## Tests

- Schedules: create, edit, pause, delete, per-user limit and minimum interval; another user's schedule is
  not visible; admins list and pause all.
- With a fake clock, a due schedule starts one run as its owner: the thread has the agent, title and task,
  and the next pending row is set; two schedulers running together start it once.
- Daylight saving: a daily 08:00 schedule in `Europe/Paris` runs at 08:00 local time on both sides of the
  change.
- Missed times run once; an owner who lost access pauses the schedule with the reason.
- A schedule resumed after its time passed runs at its next time, not at once; changing the cron plans the
  next time from the new one; a deleted schedule's chats stay.
- A due time while the previous scheduled run waits for an approval is `skipped` and starts no run; once the
  approval is answered, expires or the run is stopped, the next time runs; *Run now* is refused meanwhile.
  A follow-up in a scheduled chat does not block the next time.
- Names: a second schedule with the same name (any case) for the same user is refused, by the form, the API
  and `create_schedule`; another user may use it.
- Schedule tools: an agent with `schedules` creates a schedule after approval, for the signed-in user and the
  current agent, and it is listed in *Scheduled*; an invalid cron or a too frequent schedule returns an
  error; `list_schedules` shows only the user's; `update_schedule` changes, pauses and resumes it after approval; an agent without
  `schedules` has none of these tools.
- In the Postgres + Redis suite (`HARGENT_TEST_*`), the API processes run the scheduler
  (`HARGENT_SCHEDULER_IN_API=true`), with short `SchedulerTimings`.
- `HARGENT_SCHEDULES_ENABLED=false`: the endpoints answer `schedules_disabled`, agents get no schedule tools,
  a due schedule does not run while timed jobs still do; turned on again, it runs at its next time.
- A disabled owner pauses their schedules at the next due time, with the reason.
- The user's stream is closed after its API process reconnects to Redis.
- `hargent health` exits 0 with the backends up and 1 with the database unreachable.
- Where the scheduler runs: `local` runs it in the API process, `HARGENT_SCHEDULER_IN_API=false` with `local`
  and `hargent scheduler` with `local` are refused; with `worker` and `HARGENT_SCHEDULER_IN_API=true`, two
  API processes trigger a due schedule once, and the other one takes over when the lock holder stops.
- An approval in a scheduled run puts an item in the owner's inbox; answering it finishes the run.
- Skill sync: a due hourly sync updates a skill from a new commit; a failing one keeps the skill and records
  the error.
- The user's stream: a scheduled run's new thread, a title change and a new inbox item reach the owner's
  stream and no other user's; on memory and on Redis.
- Retention: events of older runs are deleted, the history is unchanged, a stream from an old cursor
  starts at the oldest kept event.
- Helm: `helm lint` and `helm template` with default and full values; the rendered manifests checked against
  the Kubernetes schemas offline (when a schema checker is available).
- Browser check: make a schedule with *Every day at …*, *Run now*, the chat appears in the sidebar with the
  clock icon without reloading; ask an agent with `schedules` for "every Monday at 9, summarise my tickets",
  approve the card, the schedule is listed in *Scheduled*; *Describe it* opens a new chat with the draft
  in the box, and is hidden when no agent has `schedules`.

## Parts

Done in five parts, one commit each, on one branch and pull request, without stopping between parts: each
part is committed once its checks pass (tests, lint, typecheck), and the review comes at the end:
1. Schedules: tables, scheduler, API, chat UI, `HARGENT_SCHEDULER_IN_API`, `HARGENT_SCHEDULES_ENABLED`.
2. Schedule tools and *Describe it*.
3. Live lists (`GET /api/v1/me/stream`).
4. Skill Git sync and event retention.
5. Helm chart, `hargent health`, compose `standard` and the `workers-docker` example.

## Changes to ARCHITECTURE.md

- 5.2: the `schedules` built-in tool entry (`create_schedule`, `list_schedules`, `update_schedule`).
- 5.5: `Schedule` (`paused_reason`, `last_run_at`, `next_run_at`) and `ScheduleRun` (`error`) as above;
  threads keep `schedule_id`.
- 6.2: `EventBus.publish_user` and `subscribe_user`.
- 8.4: leader lock, missed times, the timed jobs (skill sync, event retention), where the scheduler runs
  (`HARGENT_SCHEDULER_IN_API`).
- 9.3: retention by runs per thread.
- 12: *Sync automatically* for Git skills.
- 14.1: `/schedules` endpoints, `schedules` on agents in `GET /agents`, `timezone` on `POST
  /threads/{id}/runs`, and `GET /me/stream` (added first, as PLAN.md says). 14.2: admin schedules.
- 16: the schedule settings (`HARGENT_SCHEDULES_ENABLED`, per-user limit, minimum interval),
  `HARGENT_SCHEDULER_IN_API` and retention.
- 18: the scheduler in compose `standard`; *Combinations*: a *Scheduler* column (in the API with `local`
  and with "one container that can grow", `hargent scheduler` in production); the Helm chart's parts;
  `hargent health`.

## Changes to PLAN.md

- Step 9b: as above.
