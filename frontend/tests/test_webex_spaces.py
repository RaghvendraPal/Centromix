import re
import unittest

from streamlit.testing.v1 import AppTest

APP = "/t/apps/spaces_app.py"
BUSY = {"id": "busy", "title": "Busy room", "type": "group"}


def run(**state):
    at = AppTest.from_file(APP, default_timeout=60)
    for k, v in state.items():
        at.session_state[k] = v
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def texts(at):  # message bodies currently shown, top to bottom
    return [m.markdown[1].value for m in at.chat_message]


def info(at):  # the chat's page indicator ("Page 2 · 25 messages"), not the list's ("Page 1 of 3")
    return [c.value for c in at.caption if c.value.startswith("Page ") and "messages" in c.value]


def rows(at):
    return list(at.dataframe[0].value["Title"])


def list_info(at):
    return [c.value for c in at.caption if c.value.startswith("Page ") and " of " in c.value]


class SpacesList(unittest.TestCase):
    def test_list_shows_only_title_and_last_activity(self):
        at = run()
        df = at.dataframe[0].value
        self.assertEqual(list(df.columns), ["Title", "Last activity"])
        self.assertEqual(list(df["Title"])[:4], ["Team Alpha", "Anna Smith", "Busy room", "Quiet room"])  # newest activity first
        self.assertEqual(len(df), 50)  # always 50 at a time, never all 120
        self.assertTrue(str(df["Last activity"].dtype).startswith("datetime64"))

    def test_nothing_selected_asks_to_pick_a_space(self):
        at = run()
        self.assertIn("Select a space on the left", at.info[0].value)
        self.assertEqual(len(at.chat_message), 0)

    def test_not_connected_shows_a_hint_instead_of_crashing(self):
        at = run(fail409=True)
        self.assertIn("Webex is not ready", at.warning[0].value)


class SpacesPaging(unittest.TestCase):
    def test_list_loads_50_at_a_time_with_a_page_indicator_and_total(self):
        at = run()
        self.assertEqual(len(rows(at)), 50)
        self.assertEqual(list_info(at), ["Page 1 of 3"])
        self.assertIn("120 spaces", [c.value for c in at.caption][0])
        self.assertTrue(at.button(key="sp_prev").disabled)
        self.assertFalse(at.button(key="sp_next").disabled)
        pages = [c[2] for c in at.session_state["calls"] if c[0] == "PAGE"]
        self.assertEqual(pages, [{"q": "", "limit": 50, "offset": 0}])  # only 50 are requested, not the whole list

    def test_next_and_previous_walk_the_whole_list_without_overlap(self):
        at = run()
        seen = rows(at)
        at.button(key="sp_next").click().run()
        self.assertEqual((list_info(at), len(rows(at)), rows(at)[0]), (["Page 2 of 3"], 50, "Space 047"))
        seen += rows(at)
        at.button(key="sp_next").click().run()
        self.assertEqual((list_info(at), len(rows(at)), rows(at)[-1]), (["Page 3 of 3"], 20, "Space 116"))  # the short last page
        self.assertTrue(at.button(key="sp_next").disabled)
        seen += rows(at)
        self.assertEqual(len(seen), 120)
        self.assertEqual(len(set(seen)), 120)
        at.button(key="sp_prev").click().run()
        at.button(key="sp_prev").click().run()
        self.assertEqual((list_info(at), rows(at)[0]), (["Page 1 of 3"], "Team Alpha"))
        offsets = [c[2]["offset"] for c in at.session_state["calls"] if c[0] == "PAGE"]
        self.assertEqual(sorted(set(offsets)), [0, 50, 100])

    def test_a_new_search_goes_back_to_page_one_and_counts_only_matches(self):
        at = run(sp_page=2, sp_q_seen="")
        self.assertEqual(list_info(at), ["Page 3 of 3"])
        at.text_input(key="sp_q").set_value("quiet").run()
        self.assertEqual((rows(at), list_info(at)), (["Quiet room"], ["Page 1 of 1"]))
        self.assertIn("1 spaces", [c.value for c in at.caption][0])
        self.assertTrue(at.button(key="sp_next").disabled and at.button(key="sp_prev").disabled)

    def test_a_search_that_still_has_several_pages_starts_on_page_one(self):
        """The case that proves the page really resets (with one result the clamp to the last page would hide a bug)."""
        at = run(sp_page=2, sp_q_seen="")
        self.assertEqual(list_info(at), ["Page 3 of 3"])
        at.text_input(key="sp_q").set_value("space").run()  # 116 matches = 3 pages
        self.assertEqual((list_info(at), rows(at)[0], len(rows(at))), (["Page 1 of 3"], "Space 001", 50))

    def test_search_with_no_match_says_so(self):
        at = run()
        at.text_input(key="sp_q").set_value("zzz-nothing").run()
        self.assertIn("No spaces match", at.info[0].value)

    def test_a_page_that_no_longer_exists_falls_back_to_the_last_page(self):
        at = run(sp_page=99, sp_q_seen="")
        self.assertEqual(list_info(at), ["Page 3 of 3"])

    def test_the_open_conversation_stays_while_paging_the_list(self):
        at = run(sp_sel=BUSY)
        self.assertEqual(texts(at)[-1], "msg 60")
        at.button(key="sp_next").click().run()
        self.assertEqual(list_info(at), ["Page 2 of 3"])
        self.assertEqual(texts(at)[-1], "msg 60")  # the chat on the right is untouched

    def test_the_page_uses_the_full_width(self):
        at = run()
        styles = [m.value for m in at.markdown if "<style>" in m.value]
        self.assertTrue(any("max-width:none" in s for s in styles))


class Paging(unittest.TestCase):
    def test_first_page_is_the_newest_25_in_reading_order(self):
        at = run(sp_sel=BUSY)
        self.assertEqual(len(at.chat_message), 25)
        self.assertEqual(texts(at)[0], "msg 36")
        self.assertEqual(texts(at)[-1], "msg 60")  # newest at the bottom
        self.assertEqual(info(at), ["Page 1 · 25 messages"] * 2)
        self.assertTrue(at.button(key="sp_newer_top").disabled)
        self.assertFalse(at.button(key="sp_older_top").disabled)

    def test_walk_older_to_the_end_and_back(self):
        at = run(sp_sel=BUSY)
        first = texts(at)
        at.button(key="sp_older_top").click().run()
        self.assertEqual((texts(at)[0], texts(at)[-1], len(texts(at))), ("msg 11", "msg 35", 25))  # continues exactly below page 1
        self.assertEqual(info(at)[0], "Page 2 · 25 messages")
        at.button(key="sp_older_bottom").click().run()  # the buttons at the bottom work too
        self.assertEqual((texts(at)[0], texts(at)[-1], len(texts(at))), ("msg 1", "msg 10", 10))
        self.assertTrue(at.button(key="sp_older_top").disabled)  # a short page is the last one
        self.assertFalse(at.button(key="sp_newer_top").disabled)
        at.button(key="sp_newer_top").click().run()
        at.button(key="sp_newer_top").click().run()
        self.assertEqual(texts(at), first)  # back on page 1, same messages

    def test_no_message_appears_on_two_pages(self):
        at = run(sp_sel=BUSY)
        seen = list(texts(at))
        for _ in range(2):
            at.button(key="sp_older_top").click().run()
            seen += texts(at)
        self.assertEqual(len(seen), 60)
        self.assertEqual(len(set(seen)), 60)

    def test_page_size_can_be_changed(self):
        at = run(sp_sel=BUSY)
        at.selectbox(key="sp_size").set_value(50).run()
        self.assertEqual((len(at.chat_message), texts(at)[0], texts(at)[-1]), (50, "msg 11", "msg 60"))
        at.button(key="sp_older_top").click().run()
        self.assertEqual((len(at.chat_message), texts(at)[0]), (10, "msg 1"))

    def test_requests_ask_for_one_extra_message_and_use_the_cursor(self):
        at = run(sp_sel=BUSY)
        at.button(key="sp_older_top").click().run()
        msg_calls = [c[2] for c in at.session_state["calls"] if c[1].endswith("/messages")]
        self.assertEqual(msg_calls[0], {"limit": 26})  # 25 + 1 to learn whether an older page exists
        self.assertEqual(msg_calls[-1]["limit"], 26)
        self.assertEqual(msg_calls[-1]["before"], "2026-10-10T08:36:00.000Z")  # created time of the oldest message of page 1

    def test_refresh_goes_back_to_page_one_and_skips_the_cache(self):
        at = run(sp_sel=BUSY)
        at.button(key="sp_older_top").click().run()
        at.button(key="sp_refresh_top").click().run()
        self.assertEqual(info(at)[0], "Page 1 · 25 messages")
        self.assertEqual(texts(at)[-1], "msg 60")
        self.assertEqual([c[2] for c in at.session_state["calls"] if c[1].endswith("/messages")][-1], {"limit": 26, "fresh": "true"})

    def test_empty_space_and_files_only_messages(self):
        at = run(sp_sel={"id": "empty", "title": "Quiet room", "type": "group"})
        self.assertIn("No messages in this space yet", at.info[-1].value)
        at = run(sp_sel={"id": "alpha", "title": "Team Alpha", "type": "group"})
        self.assertIn("no text", texts(at)[0])


class Safety(unittest.TestCase):
    SPECIAL = re.compile(r"(?<!\\)[\[\]()*_`<>:!#&|~$]")

    def test_message_text_cannot_inject_markdown_links_images_html_or_icons(self):
        at = run(sp_sel={"id": "evil", "title": "Evil", "type": "group"})
        body, header = texts(at)[0], at.chat_message[0].markdown[0].value
        self.assertIsNone(self.SPECIAL.search(body), body)  # every markup character is escaped
        self.assertIn("second line", body.replace("\\", "")) 
        self.assertIn("  \n", body)  # line breaks survive
        sender = header.split("**")[1]
        self.assertIsNone(self.SPECIAL.search(sender), sender)  # the sender name is escaped too

    def test_plain_round_trips_the_text(self):
        from importlib import import_module
        import sys
        sys.path.insert(0, "/app")
        plain = import_module("integrations.webex.pages").plain
        for s in ["a_b*c [x](y) `z` # h > q ! | ~ $ : &", "plain text", "", None]:
            self.assertEqual(re.sub(r"\\(.)", r"\1", plain(s)).replace("  \n", "\n"), s or "")
        self.assertEqual(len(plain("x" * 9999).replace("\\", "")), 5000)  # very long messages are cut


class Sending(unittest.TestCase):
    def test_send_requires_confirmation_then_posts_and_shows_the_newest_page(self):
        at = run(sp_sel=BUSY)
        self.assertTrue(at.button(key="sp_send_busy").disabled)
        at.text_area(key="sp_txt_busy").set_value("hello team").run()
        self.assertTrue(at.button(key="sp_send_busy").disabled)  # still needs the explicit confirmation
        at.checkbox(key="sp_ok_busy").check().run()
        at.button(key="sp_send_busy").click().run()
        posts = [c for c in at.session_state["calls"] if c[0] == "POST"]
        self.assertEqual(posts, [("POST", "/api/webex/spaces/busy/messages", {"text": "hello team", "confirm": True})])
        self.assertEqual([t.value for t in at.toast], ["Message sent"])
        self.assertEqual(info(at)[0], "Page 1 · 25 messages")


THR = {"id": "thr", "title": "Threads room", "type": "group"}


def thread_calls(at):
    return [c for c in at.session_state["calls"] if "/threads/" in c[1]]


class Threads(unittest.TestCase):
    def test_a_thread_is_the_message_with_its_replies_below_it(self):
        at = run(sp_sel=THR)
        texts_ = [m.value for m in at.markdown if m.value in ("release plan?", "draft ready", "thanks", "unrelated", "late answer",
                                                          "*Earlier message (not on this page)*")]
        # parent, then its replies; the unrelated message is not pulled in; replies to an old message sit under a placeholder
        self.assertEqual(texts_, ["release plan?", "draft ready", "thanks", "unrelated", "*Earlier message (not on this page)*", "late answer"])
        self.assertEqual(thread_calls(at), [])  # nothing about threads is loaded until asked for

    def test_collapse_hides_the_replies_and_expand_brings_them_back(self):
        at = run(sp_sel=THR)
        self.assertEqual(at.button(key="sp_fold_t1").label, "Collapse")
        at.button(key="sp_fold_t1").click().run()
        self.assertEqual(at.button(key="sp_fold_t1").label, "Expand")
        self.assertNotIn("draft ready", [m.value for m in at.markdown])
        self.assertIn("2 replies hidden", [c.value for c in at.caption])
        at.button(key="sp_fold_t1").click().run()
        self.assertIn("draft ready", [m.value for m in at.markdown])

    def test_long_threads_start_collapsed(self):
        at = run(sp_sel=THR, sp_col_t1=True)
        self.assertEqual(at.button(key="sp_fold_t1").label, "Expand")

    def test_full_thread_loads_only_when_asked_and_close_hides_it(self):
        at = run(sp_sel=THR)
        at.button(key="sp_open_t1").click().run()
        self.assertEqual([c[1] for c in thread_calls(at)], ["/api/webex/spaces/thr/threads/t1"])
        at.button(key="sp_thread_close").click().run()
        self.assertNotIn("sp_thread", at.session_state)

    def test_an_older_parent_not_on_the_page_can_still_be_opened(self):
        at = run(sp_sel=THR)
        at.button(key="sp_open_old").click().run()
        self.assertEqual([c[1] for c in thread_calls(at)], ["/api/webex/spaces/thr/threads/old"])

    def test_reply_button_opens_a_reply_box_that_needs_confirmation_and_sends_the_parent_id(self):
        at = run(sp_sel=THR)
        self.assertEqual(len(at.text_area), 1)  # only the "send a message" box until Reply is pressed
        at.button(key="sp_reply_t1").click().run()
        self.assertTrue(at.button(key="sp_isend_t1").disabled)
        at.text_area(key="sp_itxt_t1").set_value("on it").run()
        self.assertTrue(at.button(key="sp_isend_t1").disabled)
        at.checkbox(key="sp_iok_t1").check().run()
        at.button(key="sp_isend_t1").click().run()
        posts = [c for c in at.session_state["calls"] if c[0] == "POST"]
        self.assertEqual(posts, [("POST", "/api/webex/spaces/thr/messages", {"text": "on it", "confirm": True, "parent_id": "t1"})])
        self.assertEqual([t.value for t in at.toast], ["Reply sent"])

    def test_the_full_thread_panel_can_reply_too(self):
        at = run(sp_sel=THR, sp_thread=("thr", "t1"))
        at.text_area(key="sp_ttxt_t1").set_value("on it").run()
        at.checkbox(key="sp_tok_t1").check().run()
        at.button(key="sp_tsend_t1").click().run()
        self.assertEqual([c for c in at.session_state["calls"] if c[0] == "POST"][0][2]["parent_id"], "t1")

    def test_an_open_thread_belongs_to_its_space(self):
        at = run(sp_sel=BUSY, sp_thread=("thr", "t1"))
        self.assertEqual(thread_calls(at), [])


if __name__ == "__main__":
    unittest.main()
