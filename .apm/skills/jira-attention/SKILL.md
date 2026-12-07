---
name: jira-attention
description: List Jira issues that need my attention, are assigned to me, overdue,
  blocked or waiting for me.
metadata:
  centromix-title: 'Jira: what needs my attention'
  centromix-applies-to: jira,atlassian
  centromix-order: '0'
---

Run these searches and merge the results into one list with the most recently updated issues first, one line of reason each, plus each issue's current status and due date (mark the urgent ones): assigned to me and not
done; overdue or due within 3 days; highest priority; blocked or flagged; issues I own or watch where someone else commented after
my last comment. JQL examples: `assignee = currentUser() AND statusCategory != Done ORDER BY updated DESC`,
`duedate <= 3d AND assignee = currentUser() AND statusCategory != Done`, `watcher = currentUser() AND updated >= -3d AND
statusCategory != Done`, `flagged is not EMPTY AND assignee = currentUser()`. Request the status and duedate fields in every search. Read comments only for the few top candidates.
Finish by offering the next step (summarise, comment, move, close) for the top items.
