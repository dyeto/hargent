---
name: jira-triage
description: Triage new or unassigned Jira issues and propose a priority, labels and an owner for each. Use when someone asks to triage, sort or clean up a Jira backlog.
---
# Triage Jira issues

1. Search the issues to triage with JQL. Default, when the user gives no query:
   `project = <KEY> AND status = "To Do" AND assignee is EMPTY ORDER BY created DESC`, at most 20 issues.
2. For each issue, read its summary and description, and propose:
   - a priority, with one reason;
   - labels, reusing the project's existing labels;
   - an owner, when the issue clearly belongs to someone's area;
   - "needs info" when the issue cannot be understood, with the question to ask the reporter.
3. Show the proposals as a table (key, summary, priority, labels, owner, note).
4. Change issues only for the rows the user approves, one change at a time.
