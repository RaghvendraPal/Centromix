---
name: github-my-review-comments
description: Check the review comments I wrote on pull requests that someone else
  opened.
metadata:
  centromix-title: 'GitHub: my review comments on others'' pull requests'
  centromix-applies-to: github
  centromix-order: '11'
---

Call github_review_feedback with scope "by_me". For each pull request (opened by someone else) show the title, author, link and my
comments, newest first, with file and line. Where the pull request has newer activity after my last comment (read it with
github_pull_request_feedback without only_by), say so, so the user knows where a reply or a re-review is waiting.
