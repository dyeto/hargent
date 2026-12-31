# Step 10: Toolsets: tools loaded when needed

Done when: an agent with 10 MCP servers of 50 tools each starts a chat with only its built-in tools,
`load_toolset` and a *Toolsets* list in its prompt; after `load_toolset` it answers with one server's tools;
an agent with few tools works as today; Gmail's tools are available right after a user connects, without a
restart, on SQLite in one process and on Postgres + Redis with workers.

Builds on step 9 (scheduler, workers). The design follows the comparison made before this plan: groups of
tools described up front and loaded on demand (as OpenAI's namespaces and GitHub Copilot's virtual tools),
loaded tools sent as real tools with their schemas, a few pinned tools loaded from the start.

## What the model sees

An agent's MCP servers are its **toolsets**. Each one is either direct (its tools are sent with every model
call, as today) or deferred (listed by name and description; its tools are sent once the agent loads them).

- **Always sent**: the built-in tools, code tools, `ask_user`, the `schedules` tools, the agent's pinned MCP
  tools (`always_load`), the tools of its direct toolsets and, when it has deferred toolsets, `load_toolset`.
- **Deferred toolsets** appear in the system prompt, after the agent's instructions:

  ```
  Toolsets (call load_toolset to use one):
  - gmail: read, search and send your email
  - jira: issues and projects in Jira
  ```

  The line is the server's `description` (admin console or `hargent.yaml`), else the first sentence of the
  `instructions` the server sent when it connected (at most 150 characters), else its `title`, else its name.
  The list is written at each model call, so an added or removed server, a new description or a tool list
  that becomes known reaches running chats from their next model call.
- **Loaded tools** are sent with their full schemas, as real tools, from the model call after
  `load_toolset` until the end of the chat (follow-up runs included). An edited message or a regenerated
  answer starts from the checkpoint it forks from, with what was loaded at that point.
- **Tools a chat has called** stay sent for the rest of the chat, even when their toolset becomes deferred
  (with `auto`, a new tool list can take the agent over the threshold). A loaded tool its server no longer
  lists is no longer sent.

## Which toolsets are deferred

A per-agent setting, `toolsets: auto | on | off` in `AgentSpec` (default `auto`; admin console: *Load tools
when needed*: Automatic, Always, Never):

- `off`: every toolset is direct, as today.
- `on`: every toolset is deferred.
- `auto`: the toolsets are direct while the definitions of all the agent's MCP tools (names, descriptions and
  schemas, after `include`/`exclude`) take at most `HARGENT_TOOLSETS_THRESHOLD_TOKENS` (default 5000,
  estimated as characters / 4); above it, every toolset is deferred.
- With `auto` and `on`, a toolset whose tools are not known yet (a per-user server nobody has connected to)
  is deferred, so it is listed and the agent can load it, which asks the user to connect.

**Pinned tools**: `always_load` in an agent's MCP entry, selectors like `include` (names, globs, tags):

```yaml
tools:
  mcp:
    - server: jira
      always_load: [search_issues, get_issue]
```

Pinned tools are sent from the start, whatever the toolset's mode. The admin console's agent page sets them
per server.

## `load_toolset(toolset, tools?, page?)`

A built-in tool of the agent, present when it has deferred toolsets. No approval (it only reads lists); the
tools it loads keep their own approval rules. Results say what happened and what to do next:

- **Small toolset** (at most 15 tools after `include`/`exclude`), no `tools`: loads all of them.
  `Loaded gmail's 12 tools: gmail__search (Search emails), gmail__send (Send an email), … You can call them
  now.`
- **Large toolset**, no `tools`: lists a page of 25 (without a page number when its list fits on one page),
  loads nothing; the result says listed tools cannot be called until loaded.
- **A listed tool called without loading it**: it does not run (the model had no schema); it is loaded, and the
  result asks the model to call it again.
  `github has 80 tools, too many to load at once. Page 1/4: github__create_issue (Create an issue), … Listed
  tools cannot be called until loaded: call load_toolset with toolset="github" and tools=[…] to load the ones
  you need, or page=2 for more.`
- **`tools` given**: loads those (model-facing names or the server's own names), from a toolset of any size.
  `Loaded 2 tools from github: github__create_issue, github__list_issues. You can call them now.` Unknown
  names are listed in the result; the others load.
- **Already loaded**: says so and loads nothing new.
- **Unknown toolset**: the result lists the agent's toolsets.
- **A per-user toolset the user has not connected to**: the run waits for the user to connect (the
  `mcp_auth` inbox item, the chat's Connect card), then lists and loads as above. When nobody has listed its
  tools yet, the user's connection lists them.

**Short descriptions**: the first sentence of the tool's MCP `description`, at most 100 characters, else its
`title`, else its name. The full description and schema go to the model once the tool is loaded.

Loaded tools are kept in the graph state (`loaded_tools`: toolset → tool names), checkpointed with the
thread.

## Tools resolved at each model call

The tools an agent's model sees are worked out at each model call, not when its graph is built:

- `ToolsetMiddleware` (7.3), added to built-in agents: in `wrap_model_call` it sets the request's tools to
  the always-sent tools plus the loaded ones, built from the current catalog, and writes the *Toolsets*
  list into the system prompt; in `wrap_tool_call` it runs
  MCP tools that are not part of the compiled graph (LangChain's dynamic tools: the tool call is handed the
  `McpTool` instance).
- The compiled graph holds the built-in, code and `schedules` tools, `ask_user` and `load_toolset`. MCP tools
  come from the catalog at each call, so a new tool list (a user connecting, a server listing new tools)
  reaches agents without rebuilding their graphs. `ToolFilterMiddleware` keeps filtering the built-in tools.
- **Approvals** of MCP tools are decided at call time from `approval_of` and the policy (11.5), with the same
  `tool_approval` interrupt, inbox item and card as today: approve, edit, reject and respond, and "Allow for
  this thread". Other tools keep their build-time `interrupt_on`.
- MCP tools added at call time keep what they have today: their titles in the chat's tool steps, large
  results stored as files, usage recording and their events.
- Subagents get their tools directly, as today. Custom LangGraph agents (`graph=`) get `deps.tools` as today.

## Stored tool lists

The tool list of each MCP server is stored, so it survives restarts and the last user disconnecting.

- `McpToolList` (5.3, new table, migration 0019): `server`, `fingerprint` (of the server's settings),
  `tools` (the schemas as JSON), `instructions` (what the server sent when it connected), `listed_at`.
  Written each time a list is fetched; read when a process does not have it in memory.
- `McpToolCatalog` keeps the lists in memory and reads the stored one again after 5 minutes, so a list
  fetched by another process reaches every process.
- A per-user server's list is fetched with a connected user's connection: at the first connection when it
  has no list yet, and again once its settings change (the stored list carries a fingerprint of them).
- A stored list older than 1 hour is fetched again the next time the server is used (a per-user server with
  the connection of the user using it), so tools a server adds later reach agents.
- A server whose list is not known yet is a deferred toolset (above); `load_toolset` on it asks the user to
  connect. The `<server>__connect` placeholder tool goes.

## Admin console and chat

- Agent page: *Load tools when needed* (Automatic, Always, Never); per MCP server, *Always loaded* tools.
- MCP server form: the *Description* hint says agents read it to decide when to load the server's tools.
- Chat: `load_toolset` shows as a tool step titled *Load tools*, with a summary (`gmail: 12 tools loaded`,
  `github: page 1 of 4`, `gmail: 25 tools listed`).

## Settings

| Setting | Values | Default |
|---|---|---|
| `HARGENT_TOOLSETS_THRESHOLD_TOKENS` | with `toolsets: auto`, toolsets are deferred once an agent's MCP tool definitions take more | `5000` |

Fixed: 15 tools load at once; pages of 25; short descriptions of at most 100 characters; server
`instructions` cut to 150 characters; stored lists read again after 5 minutes and fetched again after 1 hour.

## Tests

- An agent with 10 servers of 50 tools (`toolsets: auto`): the first model request holds the built-in tools,
  `load_toolset` and the *Toolsets* prompt (one line per server), and no MCP tool definition.
- `load_toolset` on a small toolset loads it: the next model request holds its tools with their schemas,
  and a call to one of them runs. On a large toolset: a page, nothing loaded; `page=2`; `tools=[…]` loads
  those only; unknown names and an unknown toolset come back as results.
- A follow-up run keeps the loaded tools; a regenerated answer has what was loaded at its checkpoint.
- A server added to the agent, or a new description, shows in the *Toolsets* list from the next model call
  of a running chat; a tool the chat called stays sent after the agent goes over the threshold.
- A loaded tool keeps its title in the tool step, its large result is stored as a file, and its usage is
  recorded.
- A stored list older than 1 hour is fetched again when the server is next used, and a new tool appears.
- A server's long `instructions` show as their first sentence, at most 150 characters.
- With two workers (Postgres + Redis), an approval of a loaded tool answered after the run moved to the
  other worker runs the tool there.
- `auto` under the threshold, and `off`: every MCP tool is sent from the start, as today. `on`: deferred.
- `always_load` tools are sent from the start in a deferred toolset.
- An MCP tool with an approval rule asks after being loaded (same inbox item and card); "Allow for this
  thread" still applies.
- A per-user server nobody has connected to is listed as a toolset; `load_toolset` asks the user to
  connect; after connecting, its tools load in the same run, without a restart. With two workers (Postgres +
  Redis), a run on the other worker gets the tools too.
- The stored list survives a restart and the last user disconnecting: the toolset stays listed with its
  tools, and a user without a connection gets the Connect card when calling one.
- Browser check on the scratch app (`toolsets: on` in its own config; the examples stay as they are): the
  demo server and a per-user demo server (`hargent demo-mcp --auth oauth`); a *Load tools* step, then a demo
  tool answer; connecting to the per-user server from the chat's Connect card, then its tools, without a
  restart.

## Parts

One commit each, tests and lint green:
1. Stored tool lists and tools resolved at each model call (`ToolsetMiddleware` with every toolset direct,
   approvals at call time, Gmail after connecting without a restart).
2. Toolsets: deferred toolsets, the *Toolsets* prompt, `load_toolset`, `loaded_tools`, `toolsets` and
   `always_load` in `AgentSpec`, the threshold setting.
3. Admin console and chat (agent page, server form hint, *Load tools* step), docs, browser check.

## Changes to ARCHITECTURE.md

- 5.2: `toolsets: auto | on | off`; `always_load` in MCP entries.
- 5.3: `McpToolList`.
- 7.1: MCP tools are resolved at each model call by `ToolsetMiddleware`; the compiled graph holds the other
  tools.
- 7.3: `ToolsetMiddleware` (tools and the *Toolsets* list per model call, `load_toolset`, `loaded_tools`,
  approvals of MCP tools).
- 11.3: stored tool lists, fetched again after 1 hour; a server without a list is a deferred toolset; the
  `<server>__connect` placeholder goes.
- 11.5: approvals of MCP tools decided at call time.
- 16: `HARGENT_TOOLSETS_THRESHOLD_TOKENS`.

## Changes to PLAN.md

- Step 10 points to this plan.
- Next version: provider-native tool search for models that support it (OpenAI `tool_search`, Anthropic tool
  search), keeping `load_toolset` for the others; a toolset @mentioned in the chat loaded up front.
