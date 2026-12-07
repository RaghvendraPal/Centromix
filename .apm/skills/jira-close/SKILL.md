---
name: jira-close
description: Close, resolve or finish one or several Jira issues.
metadata:
  centromix-title: 'Jira: close issues'
  centromix-applies-to: jira,atlassian
  centromix-order: '1'
---

For each issue get its available transitions first (they differ per project and issue type) and choose the one that means
done, closed or resolved (ask if several fit). List every issue with the transition you will use, and wait for approval. After
approval run them one by one and report each result; a failure of one must not stop the rest. Required transition fields (such as
resolution) come from the user or the issue: ask when unknown.
