import unittest

from streamlit.testing.v1 import AppTest

APP = "/t/apps/meetings_app.py"


def run(**state):
    at = AppTest.from_file(APP, default_timeout=60)
    for k, v in state.items():
        at.session_state[k] = v
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def gets(at, path=""):
    return [c for c in at.session_state["calls"] if c[0] == "GET" and path in c[1]]


def html_of(at):
    return " ".join(m.value for m in at.markdown)


def cards(at):
    return [m.value for m in at.markdown if 'class="mt-card"' in m.value and "mt-head" in m.value and "Past meeting" not in m.value]


class Upcoming(unittest.TestCase):
    def test_each_upcoming_meeting_is_a_card_with_title_start_duration_host_agenda_and_participants(self):
        at = run()
        got = cards(at)
        self.assertEqual(len(got), 3)
        sprint = got[1]
        self.assertIn('class="mt-title">Sprint planning', sprint)
        self.assertIn("Sun Oct 11, 09:00 UTC", sprint)  # start, with the time zone it is shown in
        self.assertIn('<span class="mt-fl">Duration</span><span class="mt-fv">1 h 30 min</span>', sprint)
        self.assertIn('<span class="mt-fl">Host</span><span class="mt-fv">Dana</span>', sprint)
        self.assertIn('<span class="mt-fl">Participants</span><span class="mt-fv">14</span>', sprint)
        self.assertIn("1. Review\n2. Plan", sprint)  # the agenda, when there is one
        self.assertIn('href="https://webex.example/j/U2"', sprint) and self.assertIn("Join ↗", sprint)
        self.assertIn("09:00 – 10:30 UTC", sprint)

    def test_a_meeting_without_an_agenda_says_so_instead_of_leaving_it_blank(self):
        first = cards(run())[0]
        self.assertIn("No agenda was provided for this meeting.", first)

    def test_participants_show_names_and_roles_and_a_long_list_is_folded(self):
        sprint = cards(run())[1]
        self.assertIn('<span class="mt-person">Person 1<i>co-host</i></span>', sprint)
        self.assertIn('<span class="mt-person">Person 2<i>panelist</i></span>', sprint)
        self.assertEqual(sprint.count('<span class="mt-person">'), 14)  # all of them are in the card ...
        self.assertIn("<details><summary>Show all 14</summary>", sprint)  # ... the first 12 up front, the rest folded
        self.assertIn("Participants (14)", sprint)

    def test_cards_are_grouped_under_the_day_they_happen(self):
        text = html_of(run())
        self.assertIn('<div class="mt-day">Today</div>', text) and self.assertIn('<div class="mt-day">Tomorrow</div>', text)
        self.assertEqual(text.count('class="mt-day"'), 2)  # tomorrow's two meetings share one heading
        self.assertLess(text.index("1:1 sync"), text.index("Sprint planning"))

    def test_when_it_starts_and_whether_it_is_running_now(self):
        got = cards(run())
        self.assertIn("in 3 h", got[0]) and self.assertIn("Scheduled", got[0])
        self.assertIn("In progress", got[2]) and self.assertIn("mt-chip live", got[2])

    def test_text_from_webex_is_escaped(self):
        text = html_of(run())
        self.assertNotIn("<script>", text)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt; Kickoff", text)

    def test_the_window_can_be_changed_and_refresh_asks_webex_again(self):
        at = run()
        self.assertEqual(gets(at, "upcoming")[0][2], {"days": 14})
        at.session_state["mt_up_range"] = "30 days"
        at.run()
        self.assertEqual(gets(at, "upcoming")[-1][2], {"days": 30})
        self.assertIn("in the next 30 days · soonest first", " ".join(c.value for c in at.caption))
        at.button(key="mt_refresh").click().run()
        self.assertEqual(gets(at, "upcoming")[-1][2], {"days": 30, "fresh": "true"})
        self.assertEqual(gets(at, "past")[-1][2], {"days": 30, "fresh": "true"})

    def test_no_upcoming_meetings_and_webex_warnings(self):
        at = run(upcoming=[])
        self.assertTrue(any("no upcoming meetings" in i.value for i in at.info))
        at = run(warnings=["Some meetings could not be read."])
        self.assertTrue(any("could not be read" in w.value for w in at.warning))


class TimeZone(unittest.TestCase):
    def test_times_say_which_time_zone_they_are_in_and_default_to_utc_when_the_browser_gives_none(self):
        at = run()
        self.assertIn("UTC", cards(at)[0].split("mt-title")[0])
        self.assertEqual(len(at.selectbox), 0)  # no time-zone picker: the zone is detected, not chosen

    def test_times_are_converted_to_the_browsers_time_zone_automatically(self):
        at = run(browser_tz="Asia/Kolkata")  # UTC+5:30
        sprint = cards(at)[1]
        self.assertIn("Sun Oct 11, 14:30 IST", sprint) and self.assertIn("14:30 – 16:00 IST", sprint)  # 09:00Z is 14:30 in India
        self.assertIn("Oct 09, 15:30 IST · 1 h", html_of(at))  # the past list too (10:00Z)
        self.assertIn("in 3 h", cards(at)[0])  # "in 3 h" is the same wherever you are

    def test_a_late_meeting_lands_on_the_next_day_in_a_zone_ahead_of_utc(self):
        meeting = {"id": "L1", "title": "Late call", "start": "2026-10-10T20:00:00Z", "end": "2026-10-10T20:30:00Z", "duration_minutes": 30, "state": "scheduled", "timezone": "UTC",
                   "host": {"name": "Dana", "email": "d@x.com", "role": "host", "joined": ""}, "link": "https://webex.example/j/L1", "number": "", "series_id": "", "agenda": "",
                   "participants": [], "participant_count": 0}
        self.assertIn('<div class="mt-day">Today</div>', html_of(run(upcoming=[meeting])))  # 20:00 UTC on the 10th, and it is 12:00 UTC on the 10th
        self.assertIn('<div class="mt-day">Tomorrow</div>', html_of(run(upcoming=[meeting], browser_tz="Asia/Kolkata")))  # 01:30 on the 11th in India

    def test_helpers(self):
        import sys
        from datetime import datetime
        from zoneinfo import ZoneInfo
        sys.path.insert(0, "/app")
        from core import tz
        self.assertEqual(tz.label(datetime(2026, 10, 11, 9, 0, tzinfo=ZoneInfo("Asia/Kolkata"))), "IST")
        self.assertEqual(tz.label(datetime(2026, 10, 11, 9, 0, tzinfo=ZoneInfo("Asia/Dubai"))), "UTC+04:00")  # a zone with no abbreviation shows its offset
        self.assertTrue(tz._valid("Asia/Kolkata")) and self.assertFalse(tz._valid("Not/AZone")) and self.assertFalse(tz._valid(None)) and self.assertFalse(tz._valid(""))


class Detection(unittest.TestCase):
    def test_the_fallback_reads_the_zone_from_the_browser_and_speaks_streamlits_protocol(self):
        import os
        path = "/app/components/browser_tz/index.html"
        self.assertTrue(os.path.exists(path))
        text = open(path).read()
        self.assertIn("Intl.DateTimeFormat().resolvedOptions().timeZone", text)  # where the browser keeps its zone
        for msg in ("streamlit:componentReady", "streamlit:setComponentValue", "streamlit:setFrameHeight"):
            self.assertIn(msg, text)

    def test_streamlits_own_value_wins_and_a_bad_name_is_ignored(self):
        import sys
        sys.path.insert(0, "/app")
        from core import tz
        browser = getattr(tz, "_real_browser", tz.browser)  # the page harness replaces tz.browser for its own tests
        calls = []
        tz._component = lambda: (lambda **k: calls.append(k) or "Europe/Paris")
        st_ctx = type("C", (), {"timezone": "Asia/Kolkata"})
        import streamlit as st
        real = st.context
        try:
            st.context = st_ctx
            self.assertEqual(browser(), "Asia/Kolkata") and self.assertEqual(calls, [])  # Streamlit knows it: the component is not even mounted
            st.context = type("C", (), {"timezone": None})
            st.session_state.pop("_browser_tz", None)
            self.assertEqual(browser(), "Europe/Paris") and self.assertEqual(len(calls), 1)  # Streamlit does not: ask the browser
        finally:
            st.context = real
            st.session_state.pop("_browser_tz", None)


class Past(unittest.TestCase):
    def test_past_meetings_are_a_vertical_list_on_the_left_newest_first(self):
        at = run()
        text = html_of(at)
        self.assertIn("Past meetings", text)
        self.assertLess(text.index("Design review"), text.index("Retro"))
        self.assertIn("Oct 09, 10:00 UTC · 1 h · Dana", text) and self.assertIn("Oct 08, 14:00 UTC · 45 min", text)  # date, time, duration, host
        self.assertIn("2 meetings · newest first", " ".join(c.value for c in at.caption))
        self.assertEqual(len(at.columns), 2 + 3)  # the header row (title, window, refresh) and the page's two columns: past list left, upcoming cards right

    def test_the_past_range_can_be_changed(self):
        at = run()
        at.session_state["mt_past_range"] = "7 days"
        at.run()
        self.assertEqual(gets(at, "past")[-1][2], {"days": 7})

    def test_opening_a_past_meeting_shows_who_took_part_without_asking_for_a_summary_yet(self):
        at = run()
        at.button(key="mt_view_0").click().run()
        text = html_of(at)
        self.assertIn("Past meeting · Friday, Oct 09, 10:00 – 11:00 UTC", text) and self.assertIn("Who took part (2)", text)
        self.assertIn('<span class="mt-person">Dana<i>host</i></span>', text)
        self.assertIn('<span class="mt-person">Alex</span>', text)  # an ordinary attendee has no role tag
        self.assertEqual(len(gets(at, "/summary")), 0)  # the summary is slow and often missing: only on request
        self.assertIn("Show AI summary", [b.label for b in at.button])

    def test_the_ai_summary_is_shown_on_request_as_plain_text_with_its_action_items(self):
        at = run()
        at.button(key="mt_view_0").click().run()
        at.button(key="mt_sum_btn").click().run()
        text = html_of(at)
        self.assertIn("We agreed on &lt;b&gt;the layout&lt;/b&gt;.", text) and self.assertNotIn("<b>the layout</b>", text)
        self.assertIn("<li>Alex: update the mockups</li>", text)
        self.assertEqual(len(gets(at, "/P1/summary")), 1)

    def test_a_meeting_without_a_summary_says_why(self):
        at = run()
        at.button(key="mt_view_1").click().run()
        at.button(key="mt_sum_btn").click().run()
        self.assertTrue(any("no AI summary" in i.value for i in at.info))

    def test_closing_the_details_goes_back_to_just_the_cards(self):
        at = run()
        at.button(key="mt_view_0").click().run()
        at.button(key="mt_close").click().run()
        self.assertNotIn("Who took part", html_of(at))
        self.assertIsNone(at.session_state["mt_sel"])

    def test_participants_that_cannot_be_loaded_are_a_warning_not_a_crash(self):
        at = run(fail_people=True)
        at.button(key="mt_view_0").click().run()
        self.assertTrue(any("Participants could not be loaded: Webex said: boom" in w.value for w in at.warning))


class Problems(unittest.TestCase):
    def test_a_missing_meetings_integration_is_a_warning_with_the_fix(self):
        at = run(fail=(409, "No connected Webex Meetings integration was found."))
        self.assertTrue(any("No connected Webex Meetings integration" in w.value for w in at.warning))

    def test_webex_not_answering_is_a_warning(self):
        at = run(fail=(502, "Webex did not answer in time. Try again in a moment."))
        self.assertTrue(any("did not answer" in w.value for w in at.warning))

    def test_there_are_no_accept_or_decline_buttons_because_webex_offers_no_way_to_respond(self):
        at = run()
        labels = " ".join(b.label for b in at.button).lower()
        for word in ("accept", "decline", "reject", "tentative"):
            self.assertNotIn(word, labels)

    def test_helpers(self):
        import sys
        from datetime import datetime, timezone
        sys.path.insert(0, "/app")
        from integrations.webex_meetings import pages as p
        p._now = lambda: datetime(2026, 10, 10, 12, 0, tzinfo=timezone.utc)
        self.assertEqual([p.duration(x) for x in (0, 30, 60, 90, 125)], ["—", "30 min", "1 h", "1 h 30 min", "2 h 5 min"])
        d = lambda s: datetime.fromisoformat(s)  # noqa: E731
        self.assertEqual((p.starts_in(d("2026-10-10T12:30:00+00:00")), p.starts_in(d("2026-10-10T15:00:00+00:00")), p.starts_in(d("2026-10-13T12:00:00+00:00")),
                          p.starts_in(d("2026-10-10T11:00:00+00:00"))), ("in 30 min", "in 3 h", "in 3 days", "started"))
        self.assertEqual((p.day_label(d("2026-10-10T20:00:00+00:00")), p.day_label(d("2026-10-11T08:00:00+00:00")), p.day_label(d("2026-10-14T08:00:00+00:00"))),
                         ("Today", "Tomorrow", "Wednesday, Oct 14"))


if __name__ == "__main__":
    unittest.main()
