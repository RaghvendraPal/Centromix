---
name: webex-unread
description: Summarise unread Webex conversations, or list unread messages by sender.
metadata:
  centromix-title: 'Webex: unread conversations'
  centromix-applies-to: webex
  centromix-order: '13'
---

Call hub_webex_unread (it uses what has not been read or summarised in this hub yet). Summarise per space, newest first; for
"by sender" use its by_sender view. After summarising, call hub_webex_mark_read for the spaces you covered.
