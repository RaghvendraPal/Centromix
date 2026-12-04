import unittest

from streamlit.testing.v1 import AppTest

APP = "/t/apps/jira_app.py"


def run(**state):
    at = AppTest.from_file(APP, default_timeout=60)
    for k, v in state.items():
        at.session_state[k] = v
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def gets(at):
    return [c for c in at.session_state["calls"] if c[0] == "GET"]


def posts(at):
    return [c for c in at.session_state["calls"] if c[0] == "POST"]


def html_of(at):
    return " ".join(m.value for m in at.markdown)


class Cards(unittest.TestCase):
    def test_each_issue_is_a_card_with_link_status_due_date_team_people_and_text(self):
        at = run(paged=False)
        text = html_of(at)
        self.assertIn('class="jx-key" href="https://jira.example/browse/ABC-1"', text)  # the issue key is a link
        self.assertEqual(text.count('class="jx-open"'), 2)  # and so is "Open in Jira", on every card
        self.assertIn("Fix login redirect", text) and self.assertIn("Bug", text)
        self.assertIn("att-st-progress\">In Progress", text)  # current status
        self.assertIn("Due Oct 09", text) and self.assertIn("att-due-red", text)  # due date, red because it is breached
        for label in ("Assignee", "Reporter", "Scrum team", "Due date", "Priority", "Updated", "Created"):
            self.assertIn(f'<span class="jx-fl">{label}</span>', text)  # a facts grid, the same on every card
        self.assertIn('<span class="jx-fl">Scrum team</span><span class="jx-fv">Phoenix</span>', text)
        self.assertIn('<span class="jx-fl">Assignee</span><span class="jx-fv">Alex</span>', text)
        self.assertIn('<span class="jx-fl">Reporter</span><span class="jx-fv">Bo</span>', text)
        self.assertIn("Users bounce back.", text) and self.assertIn("redirects to dashboard", text)  # description and acceptance criteria
        self.assertIn("jx-p-high", text)  # a high priority looks different from a low one

    def test_description_and_acceptance_criteria_sit_side_by_side_in_panels(self):
        text = html_of(run())
        body = text.split('class="jx-body"')[1]
        self.assertLess(body.index("Description"), body.index("Acceptance criteria"))
        self.assertEqual(body.count('class="jx-panel"'), 2)

    def test_missing_things_are_said_so_not_left_blank(self):
        text = html_of(run(paged=False))
        self.assertIn("Unassigned", text) and self.assertIn("No due date", text)
        self.assertIn("No acceptance criteria found.", text) and self.assertIn("—", text)  # no scrum team / reporter: a dash

    def test_text_from_jira_is_shown_as_written_never_as_html_or_markdown(self):
        text = html_of(run(paged=False))
        self.assertNotIn("<script>", text) and self.assertNotIn("<b>x</b>", text)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt; Add audit log", text)  # the title is escaped
        self.assertIn("Second line **not bold** &lt;b&gt;x&lt;/b&gt;", text)  # the description is text, with no markup of its own

    def test_a_long_description_is_cut_with_the_full_text_one_click_away(self):
        text = html_of(run(paged=False))
        self.assertIn("<details><summary>Show full text</summary>", text)
        self.assertIn("x" * 700 + "…", text) and self.assertIn("x" * 1500, text)  # the preview, and the whole text inside the details

    def test_comments_are_listed_newest_first_inside_the_card(self):
        at = run(paged=False)
        labels = [e.label for e in at.expander]
        self.assertIn("Comments (2)", labels) and self.assertIn("Comments (0)", labels)
        text = html_of(at)
        self.assertLess(text.index("Found the cause"), text.index("Looking into it"))
        self.assertIn('<div class="jx-avatar">A</div>', text) and self.assertIn("<b>Alex</b>", text)  # who, with an avatar

    def test_the_list_says_how_many_and_that_newest_activity_is_first(self):
        at = run()
        self.assertIn("1 of 2 issues · more available · newest activity first", [c.value for c in at.caption])

    def test_an_unknown_total_is_not_shown_as_minus_one(self):
        for total in (0, -1):
            at = run(total=total)
            self.assertIn("1 issue · more available · newest activity first", [c.value for c in at.caption], total)


class Filters(unittest.TestCase):
    def test_default_view_is_my_assigned_issues(self):
        at = run()
        self.assertEqual(gets(at)[0][2], {"limit": 20, "view": "assigned"})

    def test_switching_view_and_searching_ask_the_api_for_it(self):
        at = run()
        at.session_state["jira_view"] = "watching"
        at.text_input(key="jira_q").set_value("login").run()
        self.assertEqual(gets(at)[-1][2], {"limit": 20, "view": "watching", "q": "login"})

    def test_custom_jql_view_asks_for_the_query(self):
        at = run(jira_view="custom")
        self.assertTrue(any(t.key == "jira_jql" for t in at.text_input))
        at.text_input(key="jira_jql").set_value("project = ABC").run()
        self.assertEqual(gets(at)[-1][2]["jql"], "project = ABC")

    def test_an_email_lists_what_is_assigned_to_that_person(self):
        at = run()
        at.text_input[0].set_value("dana@x.com")
        at.button[[b.label for b in at.button].index("Show")].click().run()  # one submit: a form sends its values together
        self.assertEqual(gets(at)[-1][2], {"limit": 20, "email": "dana@x.com", "include_done": False})
        self.assertTrue(any("assigned to **dana@x.com**" in i.value for i in at.info))

    def test_closed_issues_can_be_included_and_the_email_view_can_be_left(self):
        at = run(jira_email="dana@x.com", jira_done=True)
        self.assertEqual(gets(at)[-1][2], {"limit": 20, "email": "dana@x.com", "include_done": True})
        self.assertTrue(any("including closed" in i.value for i in at.info))
        at.button(key="jira_clear").click().run()
        self.assertEqual(gets(at)[-1][2], {"limit": 20, "view": "assigned"})  # back to the usual views

    def test_load_more_appends_the_next_page_with_its_token(self):
        at = run()
        self.assertEqual(len([m for m in at.markdown if 'class="jx-summary"' in m.value]), 1)
        at.button(key="jira_more").click().run()
        self.assertEqual(gets(at)[-1][2]["page_token"], "tok")
        self.assertEqual(len([m for m in at.markdown if 'class="jx-summary"' in m.value]), 2)
        self.assertNotIn("jira_more", [b.key for b in at.button])  # no more pages


class Commenting(unittest.TestCase):
    def comment(self, at, key="ABC-1", text="Looks good"):
        at.text_area(key=f"jira_ct_{key}").set_value(text).run()
        return at

    def test_posting_needs_text_and_the_confirmation(self):
        at = run()
        self.assertTrue(at.button(key="jira_post_ABC-1").disabled)
        self.comment(at)
        self.assertTrue(at.button(key="jira_post_ABC-1").disabled)  # still needs the confirmation
        at.checkbox(key="jira_cok_ABC-1").check().run()
        self.assertFalse(at.button(key="jira_post_ABC-1").disabled)

    def test_posting_sends_the_text_with_confirm_updates_the_card_and_empties_the_box(self):
        at = run()
        self.comment(at)
        at.checkbox(key="jira_cok_ABC-1").check().run()
        at.button(key="jira_post_ABC-1").click().run()
        self.assertEqual(posts(at), [("POST", "/api/jira/issues/ABC-1/comments", {"body": "Looks good", "confirm": True})])
        self.assertIn("Comments (3)", [e.label for e in at.expander])  # the card now has the new comment
        self.assertIn("Looks good", html_of(at))
        self.assertEqual(at.text_area(key="jira_ct_ABC-1").value, "")  # ready for the next one
        self.assertFalse(at.checkbox(key="jira_cok_ABC-1").value)
        self.assertEqual([t.value for t in at.toast], ["Comment posted on ABC-1"])

    def test_a_failed_comment_says_why_and_keeps_the_text(self):
        at = run(fail_post=True)
        self.comment(at, text="Please keep me")
        at.checkbox(key="jira_cok_ABC-1").check().run()
        at.button(key="jira_post_ABC-1").click().run()
        self.assertTrue(any("Could not comment on ABC-1: Jira said: boom" in e.value for e in at.error))
        self.assertEqual(at.text_area(key="jira_ct_ABC-1").value, "Please keep me")


class Problems(unittest.TestCase):
    def test_a_missing_jira_integration_is_explained_not_a_stack_trace(self):
        at = run(fail=(409, "No connected Jira integration with the full tool set was found."))
        self.assertTrue(any("No connected Jira integration" in w.value for w in at.warning))

    def test_a_bad_email_or_query_is_shown_as_a_warning(self):
        at = run(fail=(422, "No Jira user was found for x@y.com."))
        self.assertTrue(any("No Jira user was found" in w.value for w in at.warning))

    def test_other_errors_are_shown_as_errors(self):
        at = run(fail=(502, "Jira said: boom"))
        self.assertTrue(any("Jira said: boom" in e.value for e in at.error))

    def test_helpers(self):
        import sys
        sys.path.insert(0, "/app")
        from integrations.jira.pages import ago, when
        self.assertEqual(when("garbage"), "garbage"[:16]) and self.assertEqual(ago("garbage"), "")
        self.assertIn("Oct 10", when("2026-10-10T10:00:00.000+0000"))


if __name__ == "__main__":
    unittest.main()
