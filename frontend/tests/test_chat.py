import unittest

from streamlit.testing.v1 import AppTest

APP = "/t/apps/chat_app.py"


def run(**state):
    at = AppTest.from_file(APP, default_timeout=60)
    for k, v in state.items():
        at.session_state[k] = v
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def posts(at):
    return [c for c in at.session_state["calls"] if c[0] == "POST"]


def shown(at):
    return [m.markdown[0].value for m in at.chat_message]


class Sessions(unittest.TestCase):
    def test_left_panel_lists_saved_chats_newest_first(self):
        at = run()
        keys = [b.key for b in at.button if b.key and b.key.startswith("chat_open_")]
        self.assertEqual(keys, ["chat_open_s3", "chat_open_s4", "chat_open_s5", "chat_open_s1", "chat_open_s2"])
        self.assertEqual([b.label for b in at.button if b.key and b.key.startswith("chat_open_")],
                         ["Close ABC-1", "Find spaces", "Delete XYZ-9", "Release notes", "Jira triage"])

    def test_opening_a_chat_shows_its_history_and_its_provider(self):
        at = run()
        at.button(key="chat_open_s1").click().run()
        self.assertEqual(shown(at), ["draft the release notes", "Here is a draft."])
        self.assertEqual(at.selectbox(key="chat_provider").value, "openai")  # the provider that chat used
        at.button(key="chat_open_s2").click().run()
        self.assertEqual(shown(at), ["what is open?", "3 issues."])
        self.assertEqual(at.selectbox(key="chat_provider").value, "circuit")

    def test_the_conversation_scrolls_to_the_newest_message_and_does_so_again_when_it_grows(self):
        def script(at):
            return " ".join(str(c.proto.srcdoc) for c in at.get("iframe") if "scrollTop" in str(c.proto.srcdoc))
        at = run(chat_sid="s1")
        first = script(at)
        self.assertIn("scrollTop=el.scrollHeight", first)
        self.assertIn("s1:", first)
        at.chat_input[0].set_value("one more").run()
        second = script(at)
        self.assertIn("scrollTop=el.scrollHeight", second)
        self.assertNotEqual(first, second)  # a different script each time, so the browser runs it again instead of keeping the old one

    def test_a_new_chat_starts_empty_and_keeps_the_provider_you_were_using(self):
        at = run(chat_sid="s1")
        at.button(key="new_chat").click().run()
        self.assertEqual(shown(at), [])
        self.assertEqual(at.selectbox(key="chat_provider").value, "openai")  # sticky: the last one you picked

    def test_a_first_visit_uses_the_admins_default_provider(self):
        at = run()
        self.assertEqual(at.selectbox(key="chat_provider").value, "circuit")

    def test_the_picker_offers_every_configured_provider(self):
        at = run()
        self.assertEqual(at.selectbox(key="chat_provider").options, ["Circuit", "OpenAI", "Anthropic (Claude)"])

    def test_first_message_creates_a_saved_chat_with_the_chosen_provider(self):
        at = run()
        at.selectbox(key="chat_provider").select("openai").run()
        at.chat_input[0].set_value("hello hub").run()
        self.assertEqual([p[1] for p in posts(at)], ["/api/chat/sessions", "/api/chat/sessions/n6/send"])
        self.assertEqual(posts(at)[0][2], {"provider": "openai"})
        self.assertEqual(posts(at)[1][2], {"message": "hello hub", "provider": "openai"})
        self.assertEqual(shown(at), ["hello hub", "echo: hello hub"])
        self.assertIn("chat_open_n6", [b.key for b in at.button])  # it now appears in the list
        self.assertEqual(at.button(key="chat_open_n6").label, "hello hub")

    def test_switching_provider_mid_chat_is_sent_with_the_next_message(self):
        at = run(chat_sid="s2")
        at.selectbox(key="chat_provider").select("anthropic").run()
        at.chat_input[0].set_value("second question").run()
        self.assertEqual(posts(at)[-1][2], {"message": "second question", "provider": "anthropic"})
        self.assertEqual(len(posts(at)), 1)  # no new session: it is the same chat

    def test_delete_removes_the_chat_and_leaves_an_open_one_if_it_was_another(self):
        at = run(chat_sid="s1")
        at.button(key="chat_del_s2").click().run()
        self.assertNotIn("chat_open_s2", [b.key for b in at.button])
        self.assertEqual(shown(at), ["draft the release notes", "Here is a draft."])
        at.button(key="chat_del_s1").click().run()
        self.assertEqual(shown(at), [])  # the open one was deleted: back to a new chat

    def test_a_failed_send_shows_the_error_and_gives_the_text_back(self):
        at = run(fail_send=True, chat_sid="s1")
        at.chat_input[0].set_value("will fail").run()
        self.assertTrue(any("the provider answered 500" in e.value for e in at.error))
        self.assertTrue(any(c.value == "will fail" for c in at.code))

    def test_chats_are_grouped_by_when_they_were_last_used(self):
        at = run()
        self.assertEqual([e.label for e in at.expander], ["Today", "Yesterday", "Previous 7 days"])  # s3/s4 11th, s1 10th, s2 9th

    def test_an_empty_chat_shows_a_welcome_with_suggestions_that_send_when_clicked(self):
        at = run()
        self.assertTrue(any("How can I help today?" in m.value for m in at.markdown))
        sugg = [b for b in at.button if b.key and b.key.startswith("sugg_")]
        self.assertEqual(len(sugg), 4)
        sugg[0].click().run()
        self.assertEqual(posts(at)[-1][2]["message"], sugg[0].label)
        self.assertFalse(any("How can I help today?" in m.value for m in at.markdown))  # the welcome gives way to the chat

    def test_the_prompt_library_sends_a_prompt_too(self):
        at = run()
        lib = [b for b in at.button if b.key and b.key.startswith("lib_")]
        self.assertTrue(lib)
        lib[0].click().run()
        self.assertEqual(posts(at)[-1][2]["message"], lib[0].label)

    def test_the_page_itself_does_not_scroll_only_the_conversation_and_the_list_do(self):
        at = run()
        css = " ".join(m.value for m in at.markdown)
        self.assertIn('[data-testid="stMain"],section.main{overflow:hidden !important}', css)  # no page scrolling
        self.assertIn("padding:2.4rem 1.5rem 1rem", css)  # Streamlit's 10rem bottom padding is gone
        self.assertIn(".st-key-chat_msgs{height:calc(100vh - 335px - 104px) !important;min-height:300px;overflow-y:auto !important", css)
        self.assertIn("overflow-y:auto !important;flex:none !important}", css.split(".st-key-chat_panel{")[1].split("}")[0] + "}")

    def test_your_message_is_shown_before_the_answer_is_fetched_and_thinking_is_shown_while_waiting(self):
        at = run(chat_sid="s1")
        at.chat_input[0].set_value("how is the release?").run()
        ev = at.session_state["events"]
        send = ev.index("post:/api/chat/sessions/s1/send")
        self.assertIn("bubble:user", ev[:send])  # the user's bubble is drawn first...
        self.assertIn("bubble:assistant", ev[:send])  # ...with the assistant's bubble that holds the indicator
        self.assertIn("spinner:Thinking...", ev[:send])  # "Thinking..." is showing while the request runs

    def test_the_welcome_goes_away_as_soon_as_you_send_from_an_empty_chat(self):
        at = run()
        at.chat_input[0].set_value("hello").run()
        self.assertFalse(any("How can I help today?" in m.value for m in at.markdown))
        self.assertIn("spinner:Thinking...", at.session_state["events"])

    def test_approving_also_says_thinking(self):
        at = run(chat_sid="s3")
        at.button(key="chat_approve").click().run()
        self.assertIn("spinner:Thinking...", at.session_state["events"])

    def test_new_chat_clears_the_conversation_and_anything_left_over(self):
        at = run(chat_sid="s1")
        self.assertEqual(shown(at), ["draft the release notes", "Here is a draft."])
        at.session_state["chat_error"], at.session_state["chat_prompt"] = "old error", "stale prompt"  # left over from before
        at.button(key="new_chat").click().run()
        self.assertEqual(shown(at), [])  # the conversation is gone from the window
        self.assertIsNone(at.session_state["chat_sid"])
        self.assertTrue(any("How can I help today?" in m.value for m in at.markdown))  # a blank start
        self.assertEqual(len(at.error), 0)
        self.assertEqual([p for p in posts(at) if "send" in p[1]], [])  # the stale prompt was not sent
        at.chat_input[0].set_value("a fresh question").run()  # and the next message starts a new saved conversation
        self.assertEqual(posts(at)[0][1], "/api/chat/sessions")

    def test_the_footer_has_room_and_the_header_buttons_sit_above_streamlits_top_bar(self):
        css = " ".join(m.value for m in run().markdown)
        self.assertIn(".st-key-chat_header{position:relative;z-index:1000000}", css)
        self.assertIn("100vh - 335px", css)  # a little shorter than before so the footer line is not cut off

    def test_there_is_a_single_new_chat_button(self):
        at = run(chat_sid="s1")
        self.assertEqual([b.key for b in at.button if b.label == "New chat"], ["new_chat"])

    def test_the_agents_that_handled_a_request_are_shown_under_it(self):
        at = run(chat_sid="s1")
        self.assertTrue(any("Handled by Jira agent" in m.value and "asks about issues" in m.value for m in at.markdown))

    def test_the_number_of_masked_sensitive_values_is_shown_under_the_answer(self):
        at = run(chat_sid="s1")
        self.assertTrue(any("2 sensitive values masked before reaching the model" in m.value for m in at.markdown))

    def test_withheld_integrations_are_named_under_the_answer(self):
        from views import chat
        self.assertIn("withheld from the model by data policy", open(chat.__file__).read())

    def test_a_chosen_skill_is_named_in_the_agents_line(self):
        at = run(chat_sid="s1")
        self.assertTrue(any("Handled by Jira agent · Skill: Jira: close issues" in m.value for m in at.markdown))

    def test_tool_activity_is_one_quiet_line_inside_the_answer_not_raw_names_or_extra_bubbles(self):
        at = run(chat_sid="s4")
        self.assertEqual(len(at.chat_message), 2)  # the question and one answer; tool-only turns add no bubble
        line = [m.value for m in at.markdown if "Used " in m.value and "tool call" in m.value]
        self.assertEqual(len(line), 1)
        self.assertIn("Used 2 tool calls: Webex search spaces", line[0])  # repeated names are listed once, in plain words
        self.assertNotIn("__", line[0])

    def test_a_pending_change_says_in_plain_words_what_is_about_to_change(self):
        at = run(chat_sid="s3")
        text = " ".join(m.value for m in at.markdown)
        self.assertIn("Approval needed", text) and self.assertIn("1 change", text)
        self.assertIn("**Move issue** · Jira", text)  # what will happen, and where
        self.assertIn("Nothing is changed until you approve", " ".join(c.value for c in at.caption))
        captions = [c.value for c in at.caption]
        for field in ("Issue key", "Transition id", "Comment"):
            self.assertIn(field, captions)  # every value is labelled
        values = [c.value for c in at.code]
        self.assertEqual(values[:3], ["ABC-1", "Closing as done.\nSecond line.", "31"])  # the item that identifies the change first, the rest as given
        self.assertEqual(len(at.chat_input), 0)  # nothing else can be sent until it is answered
        self.assertEqual(sorted(b.label for b in at.button if b.key in ("chat_approve", "chat_deny")), ["Approve", "Deny"])
        self.assertFalse(at.warning)  # not destructive: no warning

    def test_several_changes_are_numbered_and_a_delete_carries_a_warning_and_values_are_not_rendered_as_markup(self):
        at = run(chat_sid="s5")
        text = " ".join(m.value for m in at.markdown)
        self.assertIn("2 changes", text) and self.assertIn("**1. Delete issue** · Jira", text) and self.assertIn("**2. Add comment** · Jira", text)
        self.assertEqual(len([w for w in at.warning if "may not be possible to undo" in w.value]), 1)  # only for the delete
        self.assertIn("<b>hi</b> `x`", [c.value for c in at.code])  # shown as plain text in a code block, never as markup
        self.assertEqual(sorted(b.label for b in at.button if b.key in ("chat_approve", "chat_deny")), ["Approve all", "Deny"])

    def test_approving_sends_the_answer_and_clears_the_card(self):
        at = run(chat_sid="s3")
        at.button(key="chat_approve").click().run()
        self.assertEqual(posts(at)[-1][2], {"approve": True, "provider": "circuit"})
        self.assertFalse(any("Approval needed" in m.value for m in at.markdown))
        self.assertIn("Done.", [m.markdown[-1].value for m in at.chat_message])  # the answer, after its tool line

    def test_helpers(self):
        import sys
        sys.path.insert(0, "/app")
        from views.chat import human, initials, label, _fields
        self.assertEqual(human("jira-bridge__jira_search"), "Jira search")
        self.assertEqual(human("webex__webex-search-spaces"), "Webex search spaces")
        self.assertEqual(initials("Maha Nanda"), "MN")
        self.assertEqual(initials("maheanan@cisco.com"), "MC")
        self.assertEqual(initials(""), "U")
        self.assertEqual(label("issue_key"), "Issue key") and self.assertEqual(label("transition-id"), "Transition id")
        self.assertEqual([k for k, _ in _fields({"body": "b", "issue_key": "K"})], ["Issue key", "Body"])  # identifying fields first
        self.assertTrue(_fields({"x": "y" * 5000})[0][1].endswith("(shortened)"))

    def test_the_welcome_shows_the_top_attention_items_to_admins_only(self):
        at = run()
        text = " ".join(m.value for m in at.markdown)
        self.assertIn("Needs your attention", text)
        self.assertIn("ABC-1 Fix login", text)
        self.assertIn("Overdue since 2026-10-09", text)
        at = run(user={"role": "user", "display_name": "Bob"}, att_forbidden=True)
        self.assertNotIn("Needs your attention", " ".join(m.value for m in at.markdown))

    def test_without_a_configured_llm_the_page_says_how_to_set_one_up(self):
        at = run(providers=[])
        self.assertTrue(any("No LLM is configured" in w.value for w in at.warning))
        self.assertEqual(len(at.chat_input), 0)


if __name__ == "__main__":
    unittest.main()
