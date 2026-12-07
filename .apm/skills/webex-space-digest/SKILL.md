---
name: webex-space-digest
description: Summarise a named Webex space for the last hours or days (for example
  last 2 or 3 days).
metadata:
  centromix-title: 'Webex: summarise a space for a period'
  centromix-applies-to: webex
  centromix-order: '12'
---

Call hub_webex_find_space first (ask the user to choose when several match), then hub_webex_read_space with `since_days` or
`since_hours`. Summarise by thread: who said what, decisions, open questions, actions with owners. Say how many messages you read
and if the read was cut short.
