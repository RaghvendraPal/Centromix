import unittest

from streamlit.testing.v1 import AppTest

APP = "/t/apps/integrations_app.py"


def run():
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def labels(at):
    return [t.label for t in at.text_input]


class SelfRegisteringOAuth(unittest.TestCase):
    def test_installed_plugin_has_no_client_id_or_secret_fields_but_keeps_scopes(self):
        at = run()
        got = labels(at)
        self.assertNotIn("Client ID", got)
        self.assertFalse([l for l in got if l.startswith("Client secret")])
        self.assertIn("Scopes (space separated)", got)
        self.assertTrue(any("registers itself" in c.value for c in at.caption))

    def test_saving_keeps_the_registration_settings(self):
        at = run()
        next(b for b in at.button if b.label == "Save changes").click().run()
        path, body = at.session_state["posted"][-1]
        self.assertEqual(path, "/api/plugins/atlassian")
        auth = body["config"]["auth"]
        self.assertEqual(auth["registration_url"], "https://auth.atlassian.com/x/dcr/register")
        self.assertEqual(auth["scopes"], ["read:me"])
        self.assertNotIn("CLIENT_SECRET", body["secrets"])

    def test_a_provider_without_registration_still_asks_for_client_id_and_secret(self):
        at = run()
        at.tabs[1].selectbox[0].select("Webex").run()
        got = [t.label for t in at.tabs[1].text_input]
        self.assertIn("Client ID", got)
        self.assertTrue([l for l in got if l.startswith("Client secret")])


class Rename(unittest.TestCase):
    def test_an_installed_mcp_can_be_renamed_and_the_id_stays(self):
        at = run()
        field = next(t for t in at.tabs[0].text_input if t.label.startswith("Name"))
        field.set_value("Work Jira").run()
        next(b for b in at.button if b.label == "Save changes").click().run()
        path, body = at.session_state["posted"][-1]
        self.assertEqual(path, "/api/plugins/atlassian")
        self.assertEqual(body["name"], "Work Jira")
        self.assertEqual(body["icon"], "J")

    def test_a_template_that_is_already_added_gets_a_new_id_from_the_name(self):
        from views import settings
        self.assertEqual(settings._new_id("github-hub", "GitHub.com", {"github-hub"}), "github-hub-github-com")
        self.assertEqual(settings._new_id("github-hub", "GitHub", set()), "github-hub")
        self.assertIsNone(settings._new_id(None, "Custom", {"x"}))

    def test_adding_the_installed_template_again_explains_it(self):
        at = run()
        at.tabs[1].selectbox[0].select("Jira & Confluence").run()
        self.assertTrue(any("already added" in i.value for i in at.tabs[1].info))


class ModelDataPolicy(unittest.TestCase):
    def policy_box(self, at):
        return next(s for s in at.tabs[0].selectbox if s.label.startswith("What the language model may see"))

    def test_default_is_send_with_secrets_masked(self):
        at = run()
        self.assertTrue(self.policy_box(at).value.startswith("Strict:") and self.policy_box(at).value.endswith("(default)"))
        next(b for b in at.button if b.label == "Save changes").click().run()
        self.assertEqual(at.session_state["posted"][-1][1]["config"]["model_data"], "strict")

    def test_an_integration_can_be_set_to_send_nothing_to_the_model(self):
        at = run()
        self.policy_box(at).select("Send nothing to the model").run()
        next(b for b in at.button if b.label == "Save changes").click().run()
        self.assertEqual(at.session_state["posted"][-1][1]["config"]["model_data"], "withhold")

    def test_the_saved_choice_is_shown_again(self):
        from views import settings
        self.assertEqual(settings.MODEL_DATA["Send nothing to the model"], "withhold")
        self.assertEqual(list(settings.MODEL_DATA.values()), ["strict", "mask", "withhold"])  # strict first: it is the default


class LlmTab(unittest.TestCase):
    def llm_tab(self, at):
        return at.tabs[2]  # tabs: Installed, Add MCP, LLM, Skills, General, Credential store

    def test_the_form_is_built_from_the_chosen_providers_fields(self):
        at = run()
        got = [t.label for t in self.llm_tab(at).text_input]
        self.assertEqual(got, ["API key * (saved, blank = keep)", "Model *", "Base URL (optional)"])
        self.llm_tab(at).selectbox[0].select("custom").run()
        got = [t.label for t in self.llm_tab(at).text_input]
        self.assertEqual(got, ["Base URL *", "Model *", "API key (if the server needs one)"])

    def test_a_saved_key_is_never_shown_and_blank_means_keep(self):
        at = run()
        key = self.llm_tab(at).text_input[0]
        self.assertEqual(key.value, "")  # the saved secret is not sent to the browser
        self.assertEqual(key.proto.type, 1)  # PASSWORD: masked in the browser

    def test_test_and_save_send_the_provider_and_every_field(self):
        at = run()
        self.llm_tab(at).selectbox[0].select("custom").run()
        t = self.llm_tab(at)
        t.text_input(key="llm-custom-base_url").set_value("http://h:11434/v1")
        t.text_input(key="llm-custom-model").set_value("llama3").run()
        next(b for b in at.button if b.label == "Save & use").click().run()
        path, body = at.session_state["posted"][-1]
        self.assertEqual(path, "/api/llm")
        self.assertEqual(body["provider"], "custom")
        self.assertEqual((body["values"]["base_url"], body["values"]["model"]), ("http://h:11434/v1", "llama3"))
        self.assertIn("verify_tls", body["values"])  # the advanced fields travel too
        next(b for b in at.button if b.label == "Test connection" and b.key == "llm-test").click().run()
        self.assertEqual(at.session_state["posted"][-1][0], "/api/llm/test")


class SkillsTab(unittest.TestCase):
    def test_lists_built_in_and_custom_skills_with_their_state(self):
        at = run()
        labels = [e.label for e in at.tabs[3].expander]
        self.assertEqual(labels[:3], ["Jira: close issues  ·  built-in", "Jira: comment  ·  built-in · off · edited", "Weekly status  ·  custom"])
        self.assertEqual(labels[3], "Add a skill")

    def test_saving_sends_every_field_and_splits_applies_to_into_words(self):
        at = run()
        at.text_input(key="sk-ap-jira-close").set_value("jira, atlassian").run()
        at.text_area(key="sk-in-jira-close").set_value("Always add a comment when closing.").run()
        at.button(key="sk-sv-jira-close").click().run()
        path, body = at.session_state["posted"][-1]
        self.assertEqual(path, "/api/skills/jira-close")
        self.assertEqual(body["applies_to"], ["jira", "atlassian"])
        self.assertEqual(body["instructions"], "Always add a comment when closing.")
        self.assertTrue(body["enabled"])

    def test_only_edited_built_ins_and_custom_skills_can_be_reset_or_deleted(self):
        at = run()
        keys = [b.key for b in at.button if b.key and b.key.startswith("sk-rm-")]
        self.assertEqual(keys, ["sk-rm-jira-comment", "sk-rm-weekly"])  # an untouched built-in has nothing to reset
        self.assertEqual([b.label for b in at.button if b.key in keys], ["Reset to original", "Delete"])
        at.button(key="sk-rm-weekly").click().run()
        self.assertEqual(at.session_state["posted"][-1], ("DELETE", "/api/skills/weekly"))

    def test_adding_a_skill_sends_a_new_id(self):
        at = run()
        at.text_input(key="sk-new-id").set_value("standup")
        at.text_input(key="sk-new-title").set_value("Stand-up")
        at.text_input(key="sk-new-desc").set_value("Prepare my stand-up notes")
        at.text_area(key="sk-new-in").set_value("Yesterday, today, blockers.").run()
        at.button(key="sk-new-add").click().run()
        path, body = at.session_state["posted"][-1]
        self.assertEqual(path, "/api/skills/standup")
        self.assertEqual((body["title"], body["applies_to"]), ("Stand-up", ["*"]))


if __name__ == "__main__":
    unittest.main()
