import unittest

from streamlit.testing.v1 import AppTest

APP = "/t/apps/notifications_app.py"


def run(**state):
    at = AppTest.from_file(APP, default_timeout=60)
    for k, v in state.items():
        at.session_state[k] = v
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def page(at):
    return " ".join(m.value for m in at.markdown)


class Bell(unittest.TestCase):
    def test_the_first_look_starts_from_now_and_shows_the_unseen_count(self):
        at = run()
        self.assertEqual(at.session_state["notif_last"], 5)
        self.assertEqual(len(at.toast), 0)  # nothing is replayed
        self.assertIn('class="nb-badge">2<', page(at))
        self.assertEqual(at.session_state["calls"][0], ("GET", "/api/notifications", {"recent": 0}))

    def test_the_next_look_shows_a_toast_for_each_new_notification(self):
        at = run()
        at.session_state["feed"] = {"latest": 7, "last_seen": 3, "unseen": 4, "items": []}
        at.run()
        self.assertEqual([t.value for t in at.toast], ["new 7\nWebex · Assigned to you", "new 6\nGitHub · Assigned to you"])  # one toast per application, the newest application first
        self.assertEqual(at.session_state["notif_last"], 7)
        self.assertEqual(at.session_state["calls"][-2], ("GET", "/api/notifications", {"after": 5}))  # only what is newer than the last one shown
        at.run()
        self.assertEqual(len(at.toast), 0)  # and nothing twice

    def test_a_burst_is_one_toast_per_application_and_a_summary_for_the_rest(self):
        at = run()
        at.session_state["feed"] = {"latest": 15, "last_seen": 3, "unseen": 12, "items": []}  # 10 new ones from five applications
        at.run()
        self.assertEqual(len(at.toast), 4)
        self.assertRegex(at.toast[0].value, r"^2 new from ")  # two from the same application are one toast
        self.assertTrue(at.toast[3].value.endswith("from 2 other applications"))

    def test_several_from_one_application_become_one_toast_with_the_first_titles(self):
        from views import notifications
        items = [{"id": i, "title": f"t{i}", "detail": "d"} for i in range(1, 6)]
        self.assertEqual(notifications.toast_text("GitHub", items), "5 new from GitHub\nt1; t2; t3 and 2 more")
        self.assertEqual(notifications.toast_text("GitHub", items[:1]), "t1\nGitHub · d")

    def test_the_bell_groups_by_application_with_a_count_of_new_ones(self):
        text = page(run())
        self.assertIn('class="nb-group"><span>Jira &amp; Confluence</span><b>1 new</b>', text)
        self.assertIn('class="nb-group"><span>GitHub</span><b>1 new</b>', text)
        self.assertLess(text.index("<span>Jira &amp; Confluence</span>"), text.index("<span>GitHub</span>"))  # the application with the newest one first
        self.assertEqual(text.count('class="nb-group"'), 2)

    def test_groups_are_ordered_newest_application_first_and_keep_their_items(self):
        from views import notifications
        g = notifications.groups([{"id": 5, "source_name": "Jira"}, {"id": 9, "source_name": "GitHub"}, {"id": 3, "source_name": "Jira"}])
        self.assertEqual([(name, [n["id"] for n in items]) for name, items in g], [("GitHub", [9]), ("Jira", [5, 3])])

    def test_the_bell_lists_the_recent_ones_and_marks_the_unread(self):
        text = page(run())
        self.assertIn("ABC-5 Fix login", text)
        self.assertIn("org/alpha#7 Add retry", text)
        self.assertEqual(text.count('class="nb-item nb-new"'), 2)  # the two unseen ones carry the blue dot; the seen one does not

    def test_mark_all_as_seen_asks_the_hub_and_clears_the_badge(self):
        at = run()
        next(b for b in at.button if b.key == "notif_seen_all").click().run()
        self.assertFalse(at.exception, [e.value for e in at.exception])  # a whole-page run falls back to a page rerun instead of raising
        self.assertIn(("POST", "/api/notifications/seen", {}), at.session_state["calls"])
        self.assertNotIn('class="nb-badge"', page(at))

    def test_the_tab_title_carries_the_count(self):
        at = run()
        self.assertTrue(any("(2) Centromix" in str(c.proto) for c in at.get("iframe")) or "(2) Centromix" in str(at.get("iframe")))

    def test_only_admins_see_the_bell_and_nothing_is_asked_for_others(self):
        at = run(user={"role": "user", "email": "u@x.com"})
        self.assertEqual(at.session_state["calls"] if "calls" in at.session_state else [], [])
        self.assertNotIn("nb-badge", page(at))

    def test_a_failing_feed_never_breaks_the_page(self):
        at = run(fail=True)
        self.assertNotIn("nb-badge", page(at))
        self.assertEqual(len(at.exception), 0)

    def test_the_ago_wording(self):
        from datetime import datetime, timedelta
        from views import notifications
        stamp = lambda **kw: (datetime.utcnow() - timedelta(**kw)).isoformat() + "Z"  # noqa: E731
        self.assertEqual(notifications.ago(stamp(seconds=10)), "just now")
        self.assertEqual(notifications.ago(stamp(minutes=12)), "12 min ago")
        self.assertEqual(notifications.ago(stamp(hours=3)), "3 h ago")
        self.assertEqual(notifications.ago("garbage"), "")


class AttentionPageMarksThemSeen(unittest.TestCase):
    def test_opening_attention_with_unseen_notifications_marks_them_seen_once(self):
        from streamlit.testing.v1 import AppTest as AT
        at = AT.from_file("/t/apps/attention_app.py", default_timeout=60)
        at.session_state["notif_unseen"] = 3
        at.run()
        seen = [c for c in at.session_state["calls"] if c[0] == "POST" and c[1] == "/api/notifications/seen"]
        self.assertEqual(len(seen), 1)
        at.run()
        self.assertEqual(len([c for c in at.session_state["calls"] if c[1] == "/api/notifications/seen"]), 1)  # not again on every rerun

    def test_without_unseen_ones_nothing_is_posted(self):
        from streamlit.testing.v1 import AppTest as AT
        at = AT.from_file("/t/apps/attention_app.py", default_timeout=60)
        at.run()
        self.assertEqual([c for c in at.session_state["calls"] if "notifications" in str(c)], [])


class BellLook(unittest.TestCase):
    def test_the_bell_icon_has_no_label_gap_so_it_sits_in_the_middle_of_its_circle(self):
        from views import notifications
        self.assertIn('[data-testid="stPopoverButton"] [data-testid="stMarkdownContainer"]{display:none !important}', notifications.STYLE)
        self.assertIn('[data-testid="stPopoverButton"] span{margin:0 !important}', notifications.STYLE)
