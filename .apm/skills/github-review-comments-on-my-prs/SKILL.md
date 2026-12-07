---
name: github-review-comments-on-my-prs
description: Check the review comments others left on the pull requests I opened.
metadata:
  centromix-title: 'GitHub: review comments on my pull requests'
  centromix-applies-to: github
  centromix-order: '10'
---

Call github_review_feedback with scope "on_my_prs" (state open unless asked otherwise). For each pull request show the title,
link and the newest feedback first: who, when, the file and line for inline comments, and what they ask for. Separate "changes
requested" and questions from approvals and remarks, and say which still look like action for me. Do not claim a comment is resolved: that
is not visible here. Offer to draft a reply; posting needs approval.
