# Skills and plugins

An agent with three skills from `skills/`, and a plugin catalog in `catalog/`.

```bash
cd examples/skills-and-plugins
cp .env.example .env                              # add an OpenRouter key, or keep the fake model
uv run hargent demo-mcp                           # terminal 1: the example plugin's MCP server
uv run hargent serve --app main:app --port 8000   # terminal 2
```

Open http://127.0.0.1:8000 and enter the setup token printed in terminal 2.

**Skills** (`skill_folders`)
- `release-notes`: the agent reads it when asked for release notes, and its template
  `templates/notes.md`; the chat shows a *Skill: release-notes* card.
- `house-style`: *Always apply*, so it is part of the agent's instructions on every run (it is not in the
  `/` list).
- `announcement`: `disable-model-invocation: true` in its frontmatter, so the agent never picks it on its
  own; it is used only when you choose it.
- Type `/` in the message box to choose a skill yourself: `release-notes` and `announcement` are listed.
- With the fake model: `/tool read_file {"file_path": "/skills/release-notes/SKILL.md"}`.
- Settings → Skills shows the three, read-only. The same folder can be imported from Git: repository
  `https://github.com/dyeto/hargent.git`, path `examples/skills-and-plugins/skills`.

**Plugins** (`plugin_catalogs`)
1. Settings → Plugins → Catalog: install `release-kit` (the `release-checklist` skill and the
   `release-tickets` MCP server; `commands/` is listed as not used).
2. On the plugin's page, fill in `TICKETS_TOKEN` (any value with the demo server): the server is enabled.
3. Give `release-tickets` and `release-checklist` to the agent in its Tools and Skills tabs, then ask
   "Can 1.2 be released?".
4. Change `version` in `catalog/plugins/release-kit/.hargent-plugin/plugin.json` (and a skill's text):
   the plugin shows *Update available* with what changes.

The catalog also has `jira`: Atlassian's MCP server (`https://mcp.atlassian.com/v2/mcp`) and the skills
`jira-issue`, `jira-triage` and `jira-status`. Install it, give the `jira` server and the skills to the
agent, and ask "What is blocked in project ABC?": each user connects their Atlassian account the first
time (OAuth, Jira scopes only; no client ID to set up). Tools that change Jira ask first.

Data (database, checkpoints, secret key) is stored in `.hargent/` in this folder.
