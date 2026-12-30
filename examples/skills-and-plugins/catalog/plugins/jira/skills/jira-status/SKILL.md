---
name: jira-status
description: Report the status of a Jira project or sprint - what moved, what is blocked, what is at risk. Use when someone asks where a project, sprint or release stands.
---
# Jira status report

1. Search the issues of the project or sprint the user names (JQL, e.g.
   `project = <KEY> AND sprint in openSprints()`), and those updated in the last 7 days.
2. Write the report:
   - **Done** since last week: keys and summaries, grouped by epic when there are epics.
   - **In progress**: who is on what.
   - **Blocked or at risk**: flagged issues, issues with a blocking link, and issues in progress for more
     than 5 days without an update; say why each one is at risk.
   - **Next**: the highest-priority issues still to do.
3. Keep it under 250 words; link each issue key. Change nothing in Jira.
