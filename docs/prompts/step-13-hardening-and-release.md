# Step 13: Hardening and release basics

Done when: Hargent refuses requests from unlisted origins, limits message sends and sign-in attempts, does not
reach private addresses through URLs an admin typed, reports readiness on `/readyz`, and the small fixes below
are in; every pull request runs the checks in GitHub Actions, and a version tag publishes the Python package,
`hargent-react` and the Docker image.

Three parts, one commit each, tests and lint green: 13a security and operations, 13b small fixes, 13c CI and
publishing.

## 13a: Security and operations

**CORS**
- `HARGENT_CORS_ORIGINS` (comma-separated, `cors_origins` in `hargent.yaml`): origins allowed to call the API
  with cookies, for custom front ends on another domain. Empty by default, since the UI is served by the same
  origin. Starlette's `CORSMiddleware`, with credentials, only the listed origins (no `*`).

**Rate limits**
- Message sends (new chat, new run, edit, regenerate): `HARGENT_RATE_LIMIT_MESSAGES`, per user, per minute;
  default 30.
- Sign-in attempts with a password: `HARGENT_RATE_LIMIT_LOGINS`, per email and client IP, per minute; default 5.
  `/setup` too.
- Over the limit: `429`, code `rate_limited`, with `Retry-After`. The chat shows the message.
- A fixed one-minute window: counted in memory with the local executor, in Redis (`INCR` with expiry) with
  workers, so every process shares the count. `0` turns a limit off.

**Safe HTTP client for URLs an admin typed**
- `hargent/net.py`: an httpx transport that resolves the host and refuses loopback, private, link-local
  (including the cloud metadata address `169.254.169.254`) and other reserved addresses, checked on every
  connection (redirects included).
- Used for MCP servers added in the admin console (connections, tool lists, OAuth discovery and tokens) and the
  *Test* of model providers added there. Servers and providers from code or `hargent.yaml` are trusted.
- `HARGENT_PRIVATE_HOSTS` lists host names that may resolve to private addresses (an internal MCP server such as
  `mcp.corp.internal`, a Compose service such as `demo-mcp`). With `HARGENT_ENV=development`, this machine
  (`localhost`, `127.0.0.1`, `::1`) is allowed too, so `hargent dev --demo-mcp` keeps working.
- The admin URL check stays as it is: it reads the URL (scheme, `HARGENT_MCP_ALLOWED_HOSTS`), the safe client
  checks the address the name resolves to.
- `examples/workers-docker`: `.env.example` and the README note that an MCP server added in the admin console by
  its Compose service name needs that name in `HARGENT_PRIVATE_HOSTS`; `docker-compose.yml` passes the variable.
- A refused address: the same error as an unreachable server, with the reason in the logs.

**Readiness**
- `/readyz`: `200` when the database and, with workers, Redis answer (the checks of `hargent health`), else
  `503` with what failed. `/healthz` stays a plain liveness check.
- The Helm chart's readiness probe uses `/readyz`; the Dockerfile's health check stays on `/healthz`.

**Tests**
- CORS: a listed origin gets the headers, another does not; nothing is allowed by default.
- Limits: the 31st send in a minute gets `429` with `Retry-After`; 6 wrong passwords for one email; with
  Postgres + Redis, two processes share the count.
- Safe client: a server added in the admin console at `127.0.0.1`, `10.0.0.5` or a name resolving to a private
  address is refused; allowed when listed in `HARGENT_PRIVATE_HOSTS`; a redirect to a private address is
  refused; a code-declared server on localhost works.
- `/readyz`: `200`, then `503` with the database unreachable.

## 13b: Small fixes

- Confirmations in an in-app dialog instead of the browser's `confirm()`: one `ConfirmDialog` on `Modal`
  (title, message, *Cancel*, a red button named for the action), for every delete, uninstall, stop sharing and
  edit of an older message (the 10 `confirm()` calls).
- Changing or resetting a password ends the user's other sessions (the current one stays after a change).
- The Share dialog says that a shared link copies tool results too.
- A chat whose agent the user can no longer use says so and turns off the message box.
- The send button stays off until the agent list is loaded.
- The MCP server form says that users signed in before the first OBO server sign in again with SSO.
- MCP OAuth *Scopes* hint: empty asks for every scope the server advertises.
- Deleting a group used in an agent's access is refused while an agent uses it, naming the agents.
- Tests: the password, agent and group changes over HTTP; vitest for `ConfirmDialog`; a browser check of the
  dialogs, the Share warning and the chat of an agent no longer available.

## 13c: CI and publishing

**Checks on every pull request and push to `main`** (`.github/workflows/ci.yml`)
- Python: `ruff check`, `ruff format --check`, pytest on SQLite, and pytest on Postgres + Redis
  (`deploy/compose.test.yml`, as for local runs: the suite needs Postgres with `max_connections=500`, which
  service containers cannot set; `HARGENT_TEST_DATABASE_URL` and `HARGENT_TEST_REDIS_URL`).
- UI: `pnpm install --frozen-lockfile`, typecheck, vitest (the chat app's too), build, and the `hargent-react`
  build.
- Docker: the image builds (not pushed).
- The Postgres + Redis suite passes reliably:
  - User streams and cross-process signals say they are ready once Redis confirms the subscription
    (`subscribe` only sends the command; a message published meanwhile could reach Redis first).
  - A worker whose lease renewal finds the run ended lets it write its last events (`run.completed` was
    sometimes cancelled as a hand-off, and the chat waited); a contract test covers it.
  - The user-stream contract test publishes once both streams are ready.

**First version: 0.1.0**
- `pyproject.toml` and `__version__` in `src/hargent/__init__.py`: `0.1.0.dev0` → `0.1.0` (`uv lock` follows).
- `ui/packages/react/package.json` and `ui/apps/chat/package.json`: `0.1.0`.

**Release on a `v*` tag** (`.github/workflows/release.yml`)
- The version comes from the tag (`v0.1.0` → `0.1.0`), checked against `pyproject.toml` and
  `ui/packages/react/package.json`.
- Python: the UI is built into `src/hargent/static`, then the wheel and sdist, published to PyPI with trusted
  publishing (no token in the repository). `pyproject.toml` lists `src/hargent/static` as an artifact of the
  sdist too, so both carry the UI.
- npm: `hargent-react` built to `dist/` (JavaScript and types; `publishConfig` points `main`, `types` and
  `exports` there, while the workspace keeps using `src`; relative imports end in `.js` for bundlers that
  need full paths), packed with `pnpm pack` (which applies `publishConfig`) and published by `npm publish`
  through a trusted publisher, with provenance (`repository` in `package.json`); a version already on npm
  is skipped.
- Docker: `ghcr.io/dyeto/hargent:<version>` and `:latest`, linux/amd64 and arm64.
- A GitHub release with the tag's notes.
- Before the first release, set up once: PyPI's trusted publisher for the repository; on npm, the first version
  of `hargent-react` published by hand (a trusted publisher needs an existing package), then its trusted
  publisher with `npm publish` allowed.
- README (also the PyPI page, so links and images are absolute GitHub URLs): a quick start with
  `docker run ghcr.io/dyeto/hargent` or `pip install hargent`, then a model, an MCP server and an agent added
  in Settings; `hargent-react` gets its own README for npm.
- `deploy/compose/` replaces the root `docker-compose.yml` and its profiles: one folder per setup (`sqlite`,
  `postgres`, `postgres-redis`, `workers`, `workers-scheduler`), each a `compose.yml` and a `.env.example`,
  on the published image at a fixed `HARGENT_VERSION`, without the demo MCP server. CI validates them with
  `docker compose config`; the release checks their version, and the Helm chart's, against the tag. The Helm
  chart's image defaults to `ghcr.io/dyeto/hargent`.

## Changes to ARCHITECTURE.md

- 19.3: CORS allow-list, the two rate limits and their store, the safe HTTP client and where it is used,
  `HARGENT_PRIVATE_HOSTS`.
- 5.5 Operations / the routes table: `/readyz`.
- Settings tables: `HARGENT_CORS_ORIGINS`, `HARGENT_RATE_LIMIT_MESSAGES`, `HARGENT_RATE_LIMIT_LOGINS`,
  `HARGENT_PRIVATE_HOSTS`.

## Changes to PLAN.md

- Step 13 *Hardening and release basics* points to this plan; *Then* becomes step 14, without the items done
  here. `/metrics` moves to the telemetry item (infrastructure spans and metrics).
- README: the settings above, `/readyz`, and installing from PyPI and ghcr.io.
