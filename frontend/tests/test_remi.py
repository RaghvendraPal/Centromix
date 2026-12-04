import unittest

from streamlit.testing.v1 import AppTest

APP = "/t/apps/remi_app.py"


def run(**state):
    at = AppTest.from_file(APP, default_timeout=60)
    for k, v in state.items():
        at.session_state[k] = v
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def say(at, text, id=111, kind="command"):
    at.session_state["component_value"] = {"kind": kind, "id": id, "text": text}
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def posts(at):
    return [c for c in at.session_state["calls"] if c[0] == "POST"]


class Component(unittest.TestCase):
    def test_the_component_gets_the_first_name_for_the_greeting(self):
        at = run()
        self.assertEqual(at.session_state["component_args"]["name"], "Mahesh")
        self.assertIsNone(at.session_state["component_args"]["speak"])

    def test_without_a_display_name_the_greeting_uses_the_email(self):
        from views import remi
        self.assertEqual(remi.first_name({"email": "ann.lee@x.com"}), "Ann")
        self.assertEqual(remi.first_name({"display_name": "  Bo  Chen "}), "Bo")
        self.assertEqual(remi.first_name({}), "")

    def test_the_administrators_switch_turns_it_off_everywhere(self):
        at = run(remi_on=False)
        self.assertNotIn("component_args", at.session_state)  # not even drawn

    def test_the_switch_is_looked_up_at_most_once_a_minute(self):
        at = run()
        at.run()
        self.assertEqual(len([c for c in at.session_state["calls"] if c[0] == "PUBLIC"]), 1)

    def test_if_the_switch_cannot_be_read_it_stays_as_it_was(self):
        at = run()
        at.session_state["_remi_on"] = (0, True)  # an old answer: on
        at.session_state["config_fail"] = True
        at.run()
        self.assertIn("component_args", at.session_state)


class Questions(unittest.TestCase):
    def test_a_spoken_question_goes_to_the_assistant_as_a_voice_message_and_the_answer_comes_back(self):
        at = say(run(), "what needs my attention")
        sent = [p for p in posts(at) if p[1].endswith("/send")]
        self.assertEqual(sent[0][2], {"message": "what needs my attention", "provider": "circuit", "voice": True})
        self.assertEqual(at.session_state["remi_speak"], {"id": 111, "text": "You have three things."})
        self.assertEqual(at.session_state["component_args"]["speak"]["text"], "You have three things.")

    def test_it_continues_the_current_conversation_and_creates_one_only_when_there_is_none(self):
        at = say(run(chat_sid="s-old", chat_provider_pref="openai"), "hello there")
        self.assertEqual(posts(at)[0][1], "/api/chat/sessions/s-old/send")
        self.assertEqual(posts(at)[0][2]["provider"], "openai")
        fresh = say(run(), "hello there")
        self.assertEqual(posts(fresh)[0][1], "/api/chat/sessions")
        self.assertEqual(fresh.session_state["chat_sid"], "s-new")  # the AI Assistant screen shows the same conversation
        self.assertEqual(posts(fresh)[1][1], "/api/chat/sessions/s-new/send")

    def test_the_same_question_is_never_asked_twice(self):
        at = say(run(), "what is up")
        before = len(posts(at))
        at.run()
        self.assertEqual(len(posts(at)), before)

    def test_a_change_is_never_approved_by_voice(self):
        at = say(run(pending=True), "move ABC-1 to done")
        text = at.session_state["remi_speak"]["text"]
        self.assertIn("I need your approval to Move issue ABC-1 to Done", text)
        self.assertIn("on screen", text)
        self.assertFalse([p for p in posts(at) if "approve" in str(p[2])])  # nothing was approved

    def test_an_approval_that_is_already_waiting_is_pointed_out(self):
        at = say(run(send_error=(422, "answer the pending approval request first")), "hello there")
        self.assertIn("approval waiting in the AI Assistant", at.session_state["remi_speak"]["text"])

    def test_a_missing_model_and_other_errors_are_said_in_words(self):
        no_llm = say(run(send_error=(503, "The LLM is not configured: Anthropic needs API key")), "hello there")
        self.assertIn("No language model is set up", no_llm.session_state["remi_speak"]["text"])
        other = say(run(send_error=(502, "the model service is down")), "hello there")
        self.assertTrue(other.session_state["remi_speak"]["text"].startswith("Sorry, I could not do that. the model service is down"))

    def test_the_last_answer_text_is_found_in_a_conversation(self):
        from views import remi
        self.assertEqual(remi.last_reply([{"role": "user", "content": "q"}, {"role": "assistant", "content": [{"type": "tool_use", "name": "x"}]},
                                          {"role": "user", "content": [{"type": "tool_result"}]}, {"role": "assistant", "content": [{"type": "text", "text": "Final."}]}]), "Final.")
        self.assertEqual(remi.last_reply([{"role": "assistant", "content": "plain"}]), "plain")
        self.assertEqual(remi.last_reply([]), "")

    def test_an_empty_question_is_ignored(self):
        at = say(run(), "   ")
        self.assertEqual(posts(at), [])

    def test_what_remi_says_aloud_is_added_to_the_conversation_without_asking_the_model(self):
        at = say(run(chat_sid="s-old"), "Hi Mahesh, how can I help you?", kind="say")
        self.assertEqual([(p[1], p[2]) for p in posts(at)], [("/api/chat/sessions/s-old/note", {"text": "Hi Mahesh, how can I help you?"})])
        fresh = say(run(), "On standby. Call me if you need anything.", kind="say")
        self.assertEqual(posts(fresh)[0][1], "/api/chat/sessions")  # no conversation yet: one is started, and the AI Assistant shows it
        self.assertEqual(posts(fresh)[1][1], "/api/chat/sessions/s-new/note")
        self.assertEqual(fresh.session_state["chat_sid"], "s-new")

    def test_open_in_ai_assistant_switches_the_page(self):
        at = say(run(), "", kind="open_assistant")
        self.assertEqual(at.session_state["switched"], ["CHAT-PAGE"])
        self.assertEqual(posts(at), [])

    def test_on_the_ai_assistant_page_the_whole_page_reruns_to_show_the_messages(self):
        at = run(_page="chat")
        at.session_state["component_value"] = {"kind": "command", "id": 5, "text": "what is up"}
        at.run()
        self.assertEqual(at.session_state["remi_speak"]["id"], 5)  # answered; the page itself reran (no exception)


class Files(unittest.TestCase):
    def test_every_file_the_component_page_loads_exists(self):
        import re
        from pathlib import Path
        root = Path("/app/components/remi")
        html = (root / "index.html").read_text()
        refs = re.findall(r'(?:src|href)="([^"#]+)"', html)
        self.assertTrue({"core.js", "avatar.js", "avatar.css"} <= set(refs), refs)
        for ref in refs:
            self.assertTrue((root / ref).is_file(), ref)

    def test_what_comes_from_outside_is_shown_as_text_never_as_html(self):
        from pathlib import Path
        script = Path("/app/components/remi/index.html").read_text().split("<script>")[-1]
        self.assertIn("$('heard').textContent =", script)  # what was heard is shown with textContent
        self.assertNotIn("innerHTML = text", script)
        self.assertNotIn("innerHTML = a.speak", script)
        self.assertEqual(script.count("innerHTML"), script.count("RemiAvatar.face(") + script.count("innerHTML = '<div class=\"a\">'"))  # innerHTML only ever receives our own face markup


class SpeechStaysOnTheDevice(unittest.TestCase):
    """The rule: speech is never sent to Google, Microsoft or any other service. These fail if a way around it is added."""

    def files(self):
        from pathlib import Path
        root = Path("/app/components/remi")
        return {p.name: p.read_text() for p in root.iterdir() if p.suffix in (".html", ".js", ".css") and p.is_file()}

    def test_the_browsers_own_speech_recogniser_is_never_used(self):
        for name, text in self.files().items():
            for banned in ("SpeechRecognition", "webkitSpeechRecognition"):
                self.assertNotIn(banned, text.replace("RemiOffline", ""), f"{name} uses {banned}")  # the browser's recogniser sends audio to its maker

    def test_only_voices_that_run_on_the_device_read_the_answers(self):
        files = self.files()
        html, core = files["index.html"], files["core.js"]
        self.assertIn("v.localService === true", core)  # online voices would send the answer text to their vendor
        self.assertIn("RemiCore.bestVoice(", html)  # the one place a voice is chosen, and it only looks at local voices
        self.assertEqual(html.count("speechSynthesis.getVoices()"), 2)  # one in pickVoice, one to warm the list up
        self.assertIn("nothing is read aloud (and nothing is sent anywhere)", html)

    def test_the_component_never_calls_an_outside_address(self):
        import re
        for name, text in self.files().items():
            if name.endswith(".html") or name.endswith(".js"):
                for url in re.findall(r"""['"`](https?://[^'"`\s]+)""", text):
                    self.assertTrue(url.startswith("http://www.w3.org/"), f"{name} mentions {url}")  # only the SVG namespace

    def test_without_the_on_device_model_voice_is_off_and_typing_still_works(self):
        html = self.files()["index.html"]
        self.assertIn("function engine() { return window.RemiOffline && window.RemiOffline.ready ? window.RemiOffline : null; }", html)
        self.assertIn("supported: function () { return !!engine(); }", html)
        self.assertIn("$('mic').disabled = true", html)
        self.assertIn("Speech is recognised on this device and is never sent to Google, Microsoft or any other service", html)
