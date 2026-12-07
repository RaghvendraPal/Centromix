import unittest

from streamlit.testing.v1 import AppTest

APP = "/t/apps/attention_app.py"


def run(**state):
    at = AppTest.from_file(APP, default_timeout=60)
    for k, v in state.items():
        at.session_state[k] = v
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def posts(at):
    return [c for c in at.session_state["calls"] if c[0] == "POST"]


def cards(at):
    return [b.key.rsplit("_", 1)[1] for b in at.button if b.key and b.key.startswith("att_done_")]


class AttentionPage(unittest.TestCase):
    def test_lists_items_most_urgent_first_with_reasons_and_counts(self):
        at = run()
        self.assertEqual(cards(at), ["i3", "i2", "i1"])  # newest activity first, then older dates, whatever the priority
        self.assertEqual([m.value for m in at.metric], ["3", "1", "2"])  # open, new, urgent (priority >= 75: 90 and 80)
        text = " ".join(m.value for m in at.markdown) + " ".join(c.value for c in at.caption)
        self.assertIn("ABC-1 Fix login", text)
        self.assertIn("Overdue and blocks the release", text)  # the model's reason is shown when there is one
        self.assertIn("[Oct 10 09:00] ann: can you check?", text)  # else the plain reason from the scan
        self.assertIn("Urgent", text) and self.assertIn("Important", text) and self.assertIn("FYI", text)

    def test_the_page_uses_the_full_width_and_actions_are_icon_buttons_with_tooltips(self):
        at = run()
        css = " ".join(m.value for m in at.markdown)
        self.assertIn(".block-container{max-width:none", css)  # no narrow column any more
        done = at.button(key="att_done_i1")
        self.assertEqual(done.label, "")  # icon only: labels were being cut off to "S..." in the narrow cells
        self.assertEqual(done.help, "Done: hide until there is new activity")
        self.assertEqual(at.button(key="att_ask_Summarise_i1").help, "Summarise: ask the assistant")

    def test_text_from_other_systems_cannot_inject_html(self):
        evil = [{"id": "x1", "source": "jira-bridge", "kind": "due", "title": "<img src=x onerror=alert(1)> ABC-9 & more", "detail": "<script>bad()</script>",
                 "why": "", "priority": 50, "status": "new", "snoozed_until": None, "activity_at": "2026-10-11T07:00:00Z", "meta": {}, "first_seen": "2026-10-11T07:00:00Z",
                 "last_seen": "2026-10-11T07:00:00Z"}]
        at = run(items=evil)
        html_ = " ".join(m.value for m in at.markdown)
        self.assertNotIn("<img", html_) and self.assertNotIn("<script>", html_)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt; ABC-9 &amp; more", html_)

    def test_the_text_sits_in_one_block_with_its_own_padding_so_it_cannot_run_over_the_card_border(self):
        at = run()
        css = " ".join(m.value for m in at.markdown)
        self.assertIn('[data-testid="stMarkdownContainer"]{margin-bottom:0 !important}', css)  # Streamlit's negative margin is cancelled
        self.assertIn("att-body{padding-bottom", css)
        card = [m.value for m in at.markdown if "ABC-1 Fix login" in m.value][0]
        self.assertTrue(card.count("att-title") == 1 and "att-reason" in card and "att-meta" in card)  # title, reason and meta together

    def test_each_jira_item_shows_its_due_date_and_webex_items_do_not(self):
        at = run()
        text = {m.value for m in at.markdown if "att-body" in m.value}
        jira_overdue = [t for t in text if "ABC-1 Fix login" in t][0]
        self.assertIn("Due Oct 09 · overdue by 2 days", jira_overdue)
        self.assertIn("att-due-red", jira_overdue.split("Due Oct 09")[0][-40:])  # red: the due date is breached
        self.assertIn("No due date", [t for t in text if "XYZ-9" in t][0])
        self.assertNotIn("Due ", [t for t in text if "Team Alpha" in t][0])  # a chat message has no due date
        self.assertNotIn("No due date", [t for t in text if "Team Alpha" in t][0])

    def test_each_jira_item_shows_its_current_status(self):
        at = run()
        text = {m.value for m in at.markdown if "att-body" in m.value}
        a = [t for t in text if "ABC-1 Fix login" in t][0]
        self.assertIn('<span class="att-status att-st-progress">In Progress</span>', a)
        self.assertIn('<span class="att-status att-st-blocked">Blocked</span>', [t for t in text if "XYZ-9" in t][0])
        self.assertNotIn("att-status att-st", [t for t in text if "Team Alpha" in t][0])  # a chat message has no Jira status

    def test_status_chip_colours_by_kind_of_state_and_escapes_the_name(self):
        import sys
        sys.path.insert(0, "/app")
        from views.attention import status_chip
        kind = lambda n: status_chip({"status": n})  # noqa: E731
        for name, want in (("To Do", "todo"), ("Open", "todo"), ("In Progress", "progress"), ("In Development", "progress"),
                           ("In Review", "review"), ("QA Testing", "review"), ("Blocked", "blocked"), ("Done", "done"), ("Closed", "done"),
                           ("Resolved", "done")):
            self.assertIn(f"att-st-{want}", kind(name), name)
        self.assertEqual(status_chip({}), "") and self.assertEqual(status_chip({"status": ""}), "")
        self.assertIn("&lt;b&gt;", kind("<b>x"))

    def test_due_chip_colours_and_wording(self):
        import sys
        from datetime import date
        sys.path.insert(0, "/app")
        from views import attention as att
        att._today = lambda: date(2026, 10, 11)
        chip = lambda d: att.due_chip({"due": d})  # noqa: E731
        # red: breached
        self.assertIn("att-due-red", chip("2026-10-10")) and self.assertIn("overdue by 1 day<", chip("2026-10-10"))
        self.assertIn("att-due-red", chip("2026-09-01"))
        # orange: about to be reached within a day (today or tomorrow)
        self.assertIn("att-due-orange", chip("2026-10-11")) and self.assertIn("due today", chip("2026-10-11"))
        self.assertIn("att-due-orange", chip("2026-10-12")) and self.assertIn("in 1 day<", chip("2026-10-12"))
        # green: everything later
        self.assertIn("att-due-green", chip("2026-10-13")) and self.assertIn("in 2 days", chip("2026-10-13"))
        self.assertIn("att-due-green", chip("2026-12-24"))
        self.assertIn("Oct 05 2027", chip("2027-10-05"))  # another year is spelled out
        self.assertEqual(chip(""), '<span class="att-nodue">No due date</span>')
        self.assertEqual(att.due_chip({}), "")  # not a Jira item

    def test_unread_items_get_a_marker_and_mark_all_seen_clears_it(self):
        at = run()
        self.assertEqual(sum('<span class="att-new"></span>' in m.value for m in at.markdown), 1)
        at.button(key="att_seen").click().run()
        self.assertEqual(posts(at)[-1][1], "/api/attention/seen")
        self.assertEqual(sum('<span class="att-new"></span>' in m.value for m in at.markdown), 0)

    def test_done_and_snooze_remove_the_item_and_send_the_right_request(self):
        at = run()
        at.button(key="att_done_i1").click().run()
        self.assertEqual(posts(at)[-1], ("POST", "/api/attention/done", {"ids": ["i1"]}))
        self.assertEqual(cards(at), ["i3", "i2"])
        at.button(key="att_snz_4_i2").click().run()
        self.assertEqual(posts(at)[-1], ("POST", "/api/attention/snooze", {"ids": ["i2"], "hours": 4}))
        self.assertEqual(cards(at), ["i3"])

    def test_scan_now_asks_for_a_scan(self):
        at = run()
        at.button(key="att_scan").click().run()
        self.assertEqual(posts(at)[-1][1], "/api/attention/scan")

    def test_scan_failures_identify_connections_without_blaming_successful_oauth(self):
        error = 'RuntimeError: {"error":true,"message":"You don\'t have permission to connect via API token."}'
        at = run(
            plugins_override=[
                {"id": "legacy", "name": "Jira & Confluence"},
                {"id": "atlassian-token", "name": "Jira & Confluence (API token)"},
                {"id": "atlassian", "name": "Jira & Confluence (OAuth)"},
            ],
            status_override={"summary": {
                "legacy": {"error": error},
                "atlassian-token": {"error": error},
                "atlassian": {"found": 0},
            }},
        )
        warning = at.warning[0].value
        self.assertIn("Jira & Confluence [legacy]", warning)
        self.assertIn("Jira & Confluence (API token) [atlassian-token]", warning)
        self.assertNotIn("OAuth", warning)
        self.assertIn(error, warning)

    def test_scan_failures_keep_the_id_when_the_integration_name_is_unavailable(self):
        at = run(status_override={"summary": {"removed-source": {"error": "permission denied"}}})
        self.assertIn("Removed Source [removed-source] (permission denied)", at.warning[0].value)

    def test_buttons_ask_the_assistant_the_right_thing_for_jira_and_webex(self):
        from importlib import import_module
        import sys
        sys.path.insert(0, "/app")
        att = import_module("views.attention")
        jira = att.prompts({"meta": {"issue_key": "ABC-1"}})
        self.assertEqual(list(jira), ["Summarise", "Comment"])
        self.assertIn("ABC-1", jira["Summarise"]) and self.assertIn("before posting", jira["Comment"])
        webex = att.prompts({"meta": {"space": "Team Alpha", "from_email": "ann@x.com"}})
        self.assertEqual(list(webex), ["Summarise", "Reply"])
        self.assertIn("'Team Alpha'", webex["Summarise"]) and self.assertIn("ann@x.com", webex["Reply"])
        self.assertIn("before sending", webex["Reply"])  # replies are always shown first

    def test_only_items_with_a_link_get_an_open_button(self):
        at = run()
        links = [b for b in at.get("link_button")]
        self.assertEqual(len(links), 1)  # only the Jira issue has a browse url

    def test_empty_and_switched_off_states(self):
        at = run(items=[])
        self.assertTrue(any("Nothing needs your attention" in s.value for s in at.success))
        at = run(items=[], status_override={"enabled": False})
        self.assertTrue(any("switched off" in i.value for i in at.info))

    def test_a_failed_source_is_named_and_its_results_are_kept(self):
        at = run(status_override={"summary": {"webex": {"error": "ConnectError: boom"}}, "ok": False})
        self.assertTrue(any("Webex" in w.value and "keep their last results" in w.value for w in at.warning))
        self.assertEqual(len(cards(at)), 3)

    def test_helpers(self):
        import sys
        sys.path.insert(0, "/app")
        from views.attention import ago, level
        self.assertEqual(level(90)[0], "Urgent") and self.assertEqual(level(60)[0], "Important") and self.assertEqual(level(10)[0], "FYI")
        self.assertEqual(ago(None), "never")


if __name__ == "__main__":
    unittest.main()


class GithubItems(unittest.TestCase):
    def test_pull_request_cards_ask_about_the_pull_request_and_have_a_readable_kind(self):
        from views import attention
        it = {"meta": {"repo": "org/a", "number": 7, "url": "u"}, "kind": "feedback"}
        self.assertEqual(list(attention.prompts(it)), ["Summarise"])
        self.assertIn("org/a#7", attention.prompts(it)["Summarise"])
        self.assertEqual(attention.KIND["review"], "Review requested")
        self.assertEqual(attention.KIND["feedback"], "Feedback on your pull request")


    def test_sources_are_shown_by_the_name_the_admin_gave_the_integration(self):
        from views import attention
        names = {"github-hub": "GitHub", "x": "Work repos"}
        self.assertEqual(attention.source_label("github-hub", names), "GitHub")
        self.assertEqual(attention.source_label("x", names), "Work repos")
        self.assertEqual(attention.source_label("jira-bridge"), "Jira")  # no name known: tidy the id
        self.assertEqual(attention.source_label("gone", names), "Gone")

    def test_the_page_uses_those_names_on_cards_and_in_the_source_filter(self):
        at = AppTest.from_file("/t/apps/attention_app.py", default_timeout=60)
        at.run()
        page = " ".join(m.value for m in at.markdown)
        self.assertIn("Jira &amp; Confluence · ", page)  # the "(full tool set)" note is dropped
        self.assertNotIn("full tool set", page)
