import unittest

from streamlit.testing.v1 import AppTest

APP = "/t/apps/mentions_app.py"


def run(**state):
    at = AppTest.from_file(APP, default_timeout=60)
    for k, v in state.items():
        at.session_state[k] = v
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def pages(at):
    return [c for c in at.session_state["calls"] if c[0] == "PAGE"]


class MentionsPage(unittest.TestCase):
    def test_it_shows_one_day_by_default_and_says_what_it_searched(self):
        at = run()
        self.assertEqual(pages(at), [("PAGE", "/api/webex/mentions", {"max_spaces": 10, "hours": 24})])
        cap = [c.value for c in at.caption]
        self.assertIn("5 mentions in 4 spaces · searched the 12 most recently active group spaces · last 24 hours · newest first", cap)

    def test_the_quick_periods_are_one_three_and_seven_days_and_a_date_range(self):
        at = run()
        ctl = at.get("segmented_control")[0]
        self.assertEqual([o.content for o in ctl.proto.options], ["1 Day", "3 Days", "7 Days", "Date range"])
        self.assertEqual(at.session_state["mn_period"], "1 Day")

    def test_each_period_asks_the_api_for_that_many_hours(self):
        for period, hours, spaces in (("3 Days", 72, 15), ("7 Days", 168, 20)):
            at = run()
            at.session_state["mn_period"] = period
            at.run()
            self.assertEqual(pages(at)[-1][2], {"max_spaces": spaces, "hours": hours}, period)
            self.assertIn(f"last {period.lower()} · newest first", " ".join(c.value for c in at.caption))

    def test_a_date_range_sends_the_first_and_last_day_as_utc_start_and_end(self):
        from datetime import date
        at = run()
        at.session_state["mn_period"] = "Date range"
        at.run()
        self.assertEqual(len([d for d in at.get("date_input")]), 1)  # the picker appears only for a range
        at.session_state["mn_range"] = (date(2026, 10, 5), date(2026, 10, 8))
        at.run()
        self.assertEqual(pages(at)[-1][2], {"max_spaces": 20, "start": "2026-10-05T00:00:00Z", "end": "2026-10-08T23:59:59Z"})
        self.assertIn("Oct 05 – Oct 08 · newest first", " ".join(c.value for c in at.caption))
        at.session_state["mn_range"] = (date(2026, 10, 7), date(2026, 10, 7))
        at.run()
        self.assertIn("· Oct 07 · newest first", " ".join(c.value for c in at.caption))  # a single day reads as one date

    def test_a_half_chosen_range_asks_for_the_other_date_and_searches_nothing(self):
        from datetime import date
        at = run()
        at.session_state["mn_period"] = "Date range"
        at.run()
        before = len(pages(at))
        at.session_state["mn_range"] = (date(2026, 10, 5),)  # only the first day picked so far
        at.run()
        self.assertTrue(any("Pick the first and the last day" in i.value for i in at.info))
        self.assertEqual(len(pages(at)), before)

    def test_the_day_bounds_follow_the_browsers_time_zone(self):
        import sys
        from datetime import date
        sys.path.insert(0, "/app")
        from zoneinfo import ZoneInfo
        from integrations.webex import pages as p
        p._tz = lambda: ZoneInfo("Asia/Kolkata")  # UTC+5:30
        self.assertEqual(p._day_bounds(date(2026, 10, 5), date(2026, 10, 6)), ("2026-10-04T18:30:00Z", "2026-10-06T18:29:59Z"))

    def cards(self, at):
        return [m.value for m in at.markdown if 'class="mx-card"' in m.value]

    def test_each_space_is_a_card_with_its_name_the_mentions_and_their_dates(self):
        at = run()
        cards = self.cards(at)
        self.assertEqual(len(cards), 4)  # one card per space, not a collapsed list
        first = cards[0]
        self.assertIn('<span class="mx-space">Team Alpha</span><span class="mx-count">2 mentions</span>', first)
        self.assertIn("Latest Oct 10, 10:00", first.replace("2026 ", ""))  # the newest mention's date in the header
        self.assertEqual(first.count('class="mx-msg"'), 2)
        self.assertIn("<b>bo@x.com</b>Oct 10, 10:00", first.replace("2026 ", "")) and self.assertIn("<b>ann@x.com</b>Oct 10, 08:00", first.replace("2026 ", ""))  # sender and date
        self.assertIn('<div class="mx-avatar">B</div>', first)
        self.assertIn('<span class="mx-count">1 mention</span>', cards[1])  # singular
        self.assertEqual(len(at.expander), 0)

    def test_spaces_and_mentions_are_shown_newest_first(self):
        cards = self.cards(run())
        self.assertEqual([c.split('class="mx-space">')[1].split("<")[0] for c in cards], ["Team Alpha", "Release threads", "Quiet", "Fourth"])
        first = cards[0]
        self.assertLess(first.index("newer"), first.index("older"))  # inside a card the newest message first

    def test_message_text_is_escaped_never_markup(self):
        first = self.cards(run())[0]
        self.assertNotIn("<b>urgent</b>", first)
        self.assertIn("newer: &lt;b&gt;urgent&lt;/b&gt; **now**", first)

    def test_a_very_long_message_is_cut_with_the_whole_text_one_click_away(self):
        from datetime import datetime  # noqa: F401
        long_msg = {"space": {"id": "S9", "title": "Long", "type": "group", "lastActivity": "x"},
                    "messages": [{"id": "m9", "personEmail": "zed@x.com", "text": "w" * 900, "created": "2026-10-10T10:00:00.000Z"}]}
        card = self.cards(run(groups=[long_msg]))[0]
        self.assertIn("w" * 600 + "…", card) and self.assertIn("<details><summary>Show full message</summary>", card) and self.assertIn("w" * 900, card)

    def test_clicking_around_does_not_search_again_but_refresh_does(self):
        at = run()
        at.run()
        self.assertEqual(len(pages(at)), 1)  # reused within two minutes
        at.button(key="mn_refresh").click().run()
        self.assertEqual(len(pages(at)), 2)

    def test_spaces_that_ran_out_of_time_are_reported_with_a_way_to_retry(self):
        at = run(failed=3)
        self.assertTrue(any("3 spaces could not be read in time" in w.value and "Refresh" in w.value for w in at.warning))
        self.assertEqual(len(self.cards(at)), 4)  # what was found is still shown

    def test_nothing_found_says_so(self):
        at = run(groups=[])
        self.assertTrue(any("Nobody has mentioned you in this period." in i.value for i in at.info))
        self.assertIn("0 mentions in 0 spaces", " ".join(c.value for c in at.caption))

    def test_webex_being_paused_or_slow_is_a_calm_warning_with_the_advice_to_wait(self):
        at = run(fail=(503, "Webex paused our requests for a moment. Wait a minute, then try again."))
        self.assertTrue(any("Wait a minute" in w.value for w in at.warning))
        self.assertEqual(len(at.error), 0)  # not a red error: nothing is broken on our side
        at = run(fail=(502, "Webex did not answer (TimeoutError). Try again in a moment."))
        self.assertTrue(any("Webex did not answer" in w.value for w in at.warning))

    def test_the_old_no_identity_message_is_gone_and_other_problems_are_explained(self):
        at = run(fail=(409, "Webex plugin is not connected (needs_auth)"))
        self.assertTrue(any("Webex is not ready" in w.value for w in at.warning))
        self.assertFalse(any("no tool that returns the signed-in user" in (e.value + w.value) for e in at.error for w in at.warning))


if __name__ == "__main__":
    unittest.main()
