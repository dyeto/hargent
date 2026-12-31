# Step 8: Skills and plugins

Done when: an admin imports a skill from Git, adds it to an agent, and the agent uses it in a chat; an admin
installs a plugin from the catalog and its MCP servers and skills are ready to add to agents.

## Skills

A skill is a folder: `SKILL.md` (YAML frontmatter with `name` and `description`, then instructions) and
optional supporting files, as in the Agent Skills format. The agent sees each skill's name and description
and reads the rest when it needs it.

**Where skills come from**
- **Editor** (Settings → Skills → New skill): `SKILL.md` and text files typed in the admin console.
- **Zip upload**: one skill (`SKILL.md` at the root or in a single top folder) or several skill folders.
- **Git import**: repository URL, ref (branch, tag or commit; default the repository's default branch),
  path (a skill folder, or a folder whose sub-folders are skills: each one is imported), optional access
  token for private repositories (stored encrypted). Each skill keeps `repo`, `ref`, `path` and the commit
  `sha`. **Sync** fetches the ref again and updates the skills whose files changed.
- **Choosing what to import** (zip and Git): *Find skills* lists every skill found (name, description,
  folder); a name already used shows **Exists** and an invalid skill **Invalid** with the reason, and
  neither can be checked. *Import N skills* imports the checked ones; a Git import reads the commit that was
  listed, even if the branch has moved since. Without a choice, the API imports every valid new skill.
- **Code and `hargent.yaml`**: `skill_folders: [./skills]` (in code `Hargent(skill_folders=[...])`) lists
  folders whose skills are loaded at start. These are read-only in the admin console.
- **Plugins** (below).

**Validation**
- Frontmatter `name` (lowercase letters, digits and `-`, at most 64, the same as the folder name) and
  `description` (at most 1,024 characters) are required.
- Two more frontmatter fields are used: `disable-model-invocation: true` (only the user chooses the skill,
  with `/`; the model is not offered it) and `user-invocable: false` (not in the `/` list). Other fields
  stay in the file and are not used.
- Paths are normalized: no absolute paths, no `..`, no links; at most 200 files, 1 MB per file, 10 MB per
  skill.

**Fetching from Git** (skills, and plugins and catalogs in Git repositories)
- Hargent runs `git clone --depth 1` on its server into a new temporary folder, reads the files it needs,
  stores them in the database and deletes the folder, also when the import fails. Nothing from the
  repository runs: only files are read (a clone copies no hooks). The server needs the `git` command.
- URLs are `https://`; local paths are accepted outside production (tests, trying it locally). Git's other
  protocols (`file`, `ssh`, `ext`) are turned off.
- No submodules and no Git LFS; links in the repository are refused.
- At most 60 seconds and 50 MB per clone.
- Git never asks for a password: a private repository without a valid token fails at once.
- The access token is given to Git without being part of the URL, and never written to logs or errors.

**Storage**
- `skills`: `name` (unique per tenant), `description` (both read from the frontmatter), `source` (`editor` |
  `upload` | `git` | `yaml` | `code` | `plugin`), `source_ref` (`repo`, `ref`, `path`, `sha`), `plugin_id`,
  `model_invocable`, `user_invocable` (from the frontmatter), `enabled`, `version`, timestamps.
- `skill_files`: `skill_id`, `path`, `content` (bytes), `mime_type`, `is_binary`; every file of the skill,
  `SKILL.md` included.
- Every change bumps `version`; agents using the skill are rebuilt.

**Agents**
- `AgentSpec.skills: [{name, always_apply}]` (`always_apply` defaults to `false`), set in code,
  `hargent.yaml` or the admin agent form; e.g. `skills: [{name: release-notes}]`.
- `always_apply`: the skill's instructions are put in the agent's instructions instead of being read on
  demand.
- Subagents do not get skills.
- An agent declared in code or `hargent.yaml` keeps the skills and MCP servers its code sets, locked in the
  admin console; admins add others (stored by agent name, kept across restarts) and remove those they
  added. The next message uses them. When the code later declares the same one, the code's entry is used.

**Runtime**
- `SkillProvider.files_for(spec.skills)` returns the agent's enabled skills as files.
- The built agent's backend becomes `CompositeBackend(default=StateBackend(), routes={"/skills/":
  SkillsBackend(files)})`; `SkillsBackend` is read-only (writing or editing under `/skills/` is refused).
- `AgentSkillsMiddleware`, a deepagents `SkillsMiddleware` on the agent's skills, is added to the agent's
  middleware: the skills' names and descriptions go in the system prompt, the *Always apply* skills'
  instructions too, and the model reads `SKILL.md` and its files with `read_file`.
- Listing `/skills/` shows only the skills the model may choose (`model_invocable`); the files of a skill
  the user chose with `/` are readable all the same.
- Scripts in a skill are only read, never run (running them comes with the sandbox).

**LangGraph agents**
- `LangGraphAgent(skills=[{name, always_apply}])` says which skills the agent has, as for built-in agents;
  Hargent loads them and prepares them in `deps`.
- `deps.skills`: `SkillsMiddleware` on the agent's skills, served under `/skills/` like for built-in agents.
- `deps.middleware` includes it, and its file middleware reads `/skills/`, so a graph made with LangChain
  `create_agent(..., middleware=deps.middleware)` uses the skills with no extra code.
- A hand-written graph (its own nodes and model calls) uses the skills only where it adds `deps.skills`;
  otherwise the declared skills have no effect.
- In the admin console, skills and MCP servers are added to a LangGraph agent as to other agents declared
  in code; its graph gets them in `deps.skills` and `deps.tools`. The agent page warns when its graph uses
  neither.

## Plugins

A plugin bundles MCP servers, skills and approval rules, under a name and a version. Plugins use the
same JSON files as Claude Code plugins, so existing plugins and catalogs work as they are.

**Format**
- A plugin is a folder: `.hargent-plugin/plugin.json` (`name`, `version`, `description`, `author`, …),
  `skills/<name>/SKILL.md`, and `.mcp.json` (`mcpServers`: `url` and `headers` for HTTP and SSE servers,
  `command`, `args` and `env` for stdio ones; `${VAR}` stands for a value to fill in).
- `.claude-plugin/plugin.json` is accepted too; when a plugin has both, `.hargent-plugin/` is used.
- `.hargent-plugin/settings.json` (optional) adds what only Hargent uses: `approval_rules` (by server) and
  per-server settings in `servers` (`auth_type`, `oauth`, `api_key`, `obo`).
- HTTP and SSE servers are installed; stdio servers (they would run a command on the server) and
  `tool_filter` are listed as not used.
- The values of `${VAR}`s are filled in on the plugin's page, stored encrypted with the plugin, and kept
  across updates.
- Other parts of a plugin (commands, agents, hooks, …) are not used; the plugin's page lists them.
- A plugin without a `version` is versioned by its Git commit.

**Catalog**
- A catalog is a folder or Git repository with `.hargent-plugin/marketplace.json` (`name`, `plugins`: each
  with `name` and `source`, a folder in the catalog or a Git repository); `.claude-plugin/marketplace.json`
  is accepted too.
- One or more catalogs: `HARGENT_PLUGIN_CATALOGS` (comma-separated), also `plugins.catalogs` in
  `hargent.yaml`.
- `examples/skills-and-plugins/catalog/` is a catalog with two example plugins (`release-kit`, with the demo
  MCP server; `jira`, with Atlassian's MCP server and three Jira skills), used by the example and the
  tests. In code, catalogs are also set with `Hargent(plugin_catalogs=[...])`.

**Lifecycle**
- **Install**: creates the plugin's MCP servers and skills with `source = plugin`, under their names in the
  plugin (a name already used refuses the install). MCP servers that need a value to fill in (`${VAR}` in
  headers or env, an OAuth client secret) are created disabled, with a note to fill it in.
- **Update**: when the catalog has a newer version, the plugin shows *Update available* with the list of
  added, changed and removed servers and skills; applying it updates them and bumps their versions.
- **Disable / Enable**: the plugin's servers and skills stay but are not available to agents.
- **Uninstall**: removes the plugin's servers, skills and the users' credentials for those servers.
- Plugin resources are read-only in the admin console, except enabling them and filling in their secrets.
- Agents that use a missing or disabled server or skill show a warning in the agent form.

**Agents**
- Agents do not use a plugin as such: installing it adds its MCP servers and skills to Hargent, and an
  admin gives them to agents like any other (the agent's *Tools* and *Skills* tabs).
- The plugin's approval rules apply to its servers in every agent that uses them.
- After an update, agents keep the servers and skills they had, in their new version; servers and skills
  the update adds are given to no agent until an admin adds them.

## Admin console

- Settings → **Skills**: list (name, description, source, agents using it); *New skill*, *Upload zip*,
  *Import from Git*. A skill's page has tabs *SKILL.md* (editor), *Files*, *Source* (Git details and
  *Sync*) and *Used by*.
- Settings → **Plugins**: tabs *Catalog* (available plugins, *Install*) and *Installed* (version, status,
  *Update*, *Disable*, *Uninstall*).
- Agent form: a **Skills** tab with a skills picker (chips, as for access) and *Always apply* per skill.
- Both pages go under *Administration* in the Settings menu.

## Chat

- Reading a skill shows as a **Skill: <name>** card instead of a `read_file` card.

**Choosing a skill**
- Typing `/` in the message box lists the agent's skills (name and description), except those with
  *Always apply* (already in the instructions) and those with `user-invocable: false`; typing filters,
  Enter or a click chooses. The chosen skill shows as a chip in the message box until the message is sent.
- The message carries `skills: [name]`. Hargent checks the agent has the skill and adds its `SKILL.md`
  (with the skill's folder, so the model can read its other files) to the run input as a message marked as
  a skill, before the user's message. This works for every kind of agent.
- From there the skill is part of the chat: the model sees it for the following questions too, and the `/`
  list shows it as *in use*. Choosing it again adds it only when the conversation the model sees no longer
  holds it (after a summary).
- The chat shows the chosen skills as small chips above the message they were sent with; the skill message
  itself is not shown. Editing the message keeps its skills.

## API

`/api/v1`
- `GET agents/{name}/skills`: the skills of the agent the user can choose (name, description), for the
  `/` list.
- Sending a message accepts `skills: [name]`; in the thread history the user message lists them
  (`skills`), and the skill messages carry `skill`.

`/api/admin`

- `skills` CRUD, `POST skills/import/zip` (`?skill=` to choose), `POST skills/import/zip/preview`,
  `POST skills/import/git` (`skills`, `sha`), `POST skills/import/git/preview` (the commit and the skills
  found), `POST skills/{id}/sync`, `GET skills/{id}/files/{path}`.
- `PUT agents/{name}/additions` (`mcp`, `skills`): the MCP servers and skills added to an agent declared in
  code.
- `GET plugins`, `GET plugins/catalog`, `POST plugins/install`, `POST plugins/{name}/update`,
  `PUT plugins/{name}/enabled`, `DELETE plugins/{name}`.

## Examples

- `examples/skills-and-plugins/`: a runnable app (`main.py`, `.env.example` loaded with python-dotenv): an
  agent with the skills in `skills/` (release notes, read on demand; a house style, always applied; an
  announcement, chosen with `/` only),
  and the plugin catalog in `catalog/`. `skills/` is also usable as a Git import from the Hargent
  repository (path `examples/skills-and-plugins/skills`).

## Tests

- A skill made in the editor, given to an agent: the system prompt lists it, `read_file` on its `SKILL.md`
  and on a supporting file returns them, writing under `/skills/` is refused; `always_apply` puts it in the
  instructions.
- Zip upload: one skill, several skills, and refused archives (no frontmatter, bad name, `..` path, too
  large).
- Git import from a local repository; *Sync* after a new commit updates the skill and rebuilds the agent.
- Git limits: a non-`https` URL in production, a repository with a link, and a clone over the time or size
  limit are refused; the temporary folder is gone after success and failure; the token is not in errors.
- Skills from `skill_folders` (in `hargent.yaml` and in code) load at start and are read-only.
- A LangGraph agent made with `create_agent` and `deps.middleware`, with skills: the prompt lists them and
  `read_file` returns a skill's `SKILL.md`.
- Plugin from the test catalog: install creates its MCP server and skill, given to no agent until an admin
  adds them, and lists the parts Hargent does not use; a server whose headers use `${VAR}` is created
  disabled; a newer catalog version shows *Update available* and updating applies it; disable hides them
  from agents; uninstall removes them and their credentials.
- Frontmatter: a `disable-model-invocation` skill is not offered to the model but can be chosen with `/`; a
  `user-invocable: false` skill is not in the `/` list.
- A skill chosen with a message: the run input has its `SKILL.md` before the message, the next question
  still sees it, the history lists it on the message; chosen again it is not added twice, and after a
  summary it is; editing the message keeps it; a skill the agent does not have is refused.
- Choosing what to import: a zip and a repository with a valid, an invalid and an existing skill list all
  three and import only the chosen one; a Git import reads the listed commit.
- Additions to agents declared in code: a skill and an MCP server added after start are used on the next
  message, kept across a restart, and dropped when the code declares them; the code's own cannot be
  changed; a hand-written graph that uses neither `deps.skills` nor `deps.tools` gets a warning.
- Browser check: Skills and Plugins pages, the agent Skills tab, a chat where the agent reads a skill, and
  choosing a skill with `/`.

## Changes to ARCHITECTURE.md

- 5.3: `Skill` fields as in *Storage* above; `SkillFile` stores content in the database (blob storage
  comes with attachments); `SkillRevision` moves to step 12, scheduled Git sync to step 9 (with the
  scheduler).
- 6.3 / 17: `LangGraphAgent(skills=...)` and `deps.skills`, included in `deps.middleware`.
- 12: `SkillProvider.files_for(skills)` and the `/skills/` route of a composite backend replace
  `catalog`/`materialize`; skills are given per agent (agent access decides who uses them); the
  `disable-model-invocation` and `user-invocable` frontmatter fields; plugins as `.hargent-plugin/plugin.json`
  (or `.claude-plugin/plugin.json`) with `.hargent-plugin/settings.json`, catalogs as `marketplace.json` in
  the same folders; plugin resources are read-only except enabling and secrets.
- 14.1: `GET agents/{name}/skills`, `skills` on a sent message and on user messages in the history.
- 14.2: the admin endpoints above.

## Changes to PLAN.md

- Step 8: as above.
- Step 9: scheduled Git sync of skills (with the scheduler).
- Step 12: users' own skills (create, upload, switch off a skill an admin gave them); skill revisions
  (history and restore).
