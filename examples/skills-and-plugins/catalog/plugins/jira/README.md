# jira

An example plugin: Atlassian's MCP server for Jira (`https://mcp.atlassian.com/v2/mcp`) and three skills,
`jira-issue`, `jira-triage` and `jira-status`.

- **Sign-in**: each user connects their own Atlassian account (OAuth). Hargent registers itself with
  Atlassian's sign-in server, so there is no client ID or secret to fill in.
- **Scopes**: Jira only (`read:me`, `read:account`, `offline_access`, and the read, write and search Jira
  scopes). Atlassian needs `read:account` to list the sites a user can reach; `offline_access` keeps users
  connected after their first token expires.
- **Approval**: tools that write or delete ask before running.

After installing, give the `jira` server and the skills to an agent; each user then connects in the chat
(or in Settings → Connections) the first time the agent needs Jira.
