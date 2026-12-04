"""The guardrail between the hub and any model: secrets and credential-looking values are masked in what is sent and what comes back."""
import asyncio

import pytest

from app.core import guard, llm, runtime_settings

GH = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
AWS = "AKIA" + "ABCDEFGHIJKLMNOP"
JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setitem(runtime_settings._db_values, "llm_mask_network", True)
    monkeypatch.setattr(guard, "_known", [])
    monkeypatch.setitem(runtime_settings._db_values, "llm_redaction", True)
    monkeypatch.setitem(runtime_settings._db_values, "llm_redact_emails", False)
    guard.begin()


@pytest.mark.parametrize("text,kind", [
    (f"my token is {GH} ok", "github-token"), (f"key {AWS}", "aws-key"), (f"jwt {JWT}", "jwt"),
    ("xoxb-1234567890-abcdefghij", "slack-token"), ("sk-ant-api03-abcdefghijklmnopqrstuvwx", "api-key"),
    ("-----BEGIN RSA PRIVATE KEY-----\nMIIEow\nabc\n-----END RSA PRIVATE KEY-----", "private-key"),
    ("ssn 123-45-6789", "ssn"),
    ("card 4111 1111 1111 1111 expires", "card-number"), ("Authorization: Bearer abcdef0123456789abcdef", "credential"),
    ("password = Hunter2!Hunter2", "credential"), ('{"client_secret": "Zx9-abcdefgh"}', "credential"), ("api_key: k3y-1234567890", "credential")])
def test_known_credential_shapes_are_masked(text, kind):
    out = guard.clean(text)
    assert f"[REDACTED:{kind}]" in out and guard.total() >= 1
    for secret in (GH, AWS, JWT, "s3cr3tPass", "Hunter2!Hunter2", "4111 1111 1111 1111", "abcdef0123456789abcdef", "123-45-6789"):
        assert secret not in out


@pytest.mark.parametrize("text", [
    "The password reset flow is slow", "token: refresh", "Basic authentication/authorization is used", "build number 1234567890123456",
    "see ABC-123 and org/repo#7", "card 4111 1111 1111 1112 is not a valid number", "version 2026-10-11", "secret santa party planning"])
def test_ordinary_text_is_left_alone(text):
    assert guard.clean(text) == text and guard.total() == 0


def test_structure_keys_are_not_touched_but_every_text_value_is():
    msg = [{"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": f"token {GH}"},
                                        {"type": "tool_use", "id": "u1", "name": "jira__search", "input": {"jql": f"text ~ {AWS}"}}]}]
    out = guard.clean(msg)
    assert out[0]["role"] == "user" and out[0]["content"][0]["tool_use_id"] == "t1" and out[0]["content"][1]["name"] == "jira__search"
    assert GH not in str(out) and AWS not in str(out) and guard.total() == 2


def test_the_hubs_own_stored_secrets_are_masked_by_value(monkeypatch):
    monkeypatch.setattr(guard, "_known", ["plainsecretvalue99"])
    assert guard.clean("note: plainsecretvalue99 was shared") == "note: [REDACTED:stored-secret] was shared"


def test_emails_are_masked_only_when_asked(monkeypatch):
    assert guard.clean("mail ann@example.com") == "mail ann@example.com"
    monkeypatch.setitem(runtime_settings._db_values, "llm_redact_emails", True)
    assert guard.clean("mail ann@example.com") == "mail [MAIL_1]" and guard.restore("[MAIL_1]") == "ann@example.com"


def test_it_can_be_switched_off(monkeypatch):
    monkeypatch.setitem(runtime_settings._db_values, "llm_redaction", False)
    assert GH in guard.clean(GH)


def test_every_model_call_is_masked_going_out_and_coming_back(monkeypatch):
    seen = {}

    class Fake:
        async def step(self, messages, tools, system, max_tokens):
            seen["step"] = (str(messages), system)
            return [{"type": "text", "text": f"I will use {GH}"}, {"type": "tool_use", "id": "u", "name": "x", "input": {}}]

        async def complete(self, prompt, system, max_tokens):
            seen["complete"] = (prompt, system)
            return f"echo {AWS}"

    monkeypatch.setattr(llm, "provider", lambda **kw: Fake())
    blocks = asyncio.run(llm.step([{"role": "user", "content": f"deploy with {GH}"}], [], f"system {AWS}"))
    assert GH not in seen["step"][0] and AWS not in seen["step"][1] and GH not in blocks[0]["text"] and blocks[1]["type"] == "tool_use"
    out = asyncio.run(llm.complete(f"summarise {JWT}", f"sys {GH}"))
    assert JWT not in seen["complete"][0] and GH not in seen["complete"][1] and AWS not in out
    assert guard.total() >= 6


def test_the_count_is_shared_with_tasks_started_inside_a_request():
    async def go():
        guard.begin()
        await asyncio.gather(*(asyncio.to_thread(lambda: None) for _ in range(1)), asyncio.create_task(asyncio.sleep(0, result=guard.clean(GH))))
        return guard.total()

    assert asyncio.run(go()) == 1


# ---- per-integration data policy, strict masking, the administrator's own words ------------------------------------------
@pytest.fixture
def policies(monkeypatch):
    monkeypatch.setattr(guard, "_policy", {"webex": "strict", "jira": "withhold", "gh": "mask"})
    monkeypatch.setattr(guard, "_terms", [])


def test_strict_masks_emails_phones_and_ip_addresses_but_normal_does_not(policies):
    text = "call +1 (408) 555-0199 or mail ann@corp.com, on 2026-10-11 build 1234"
    out = guard.for_model("webex", "Webex", text)
    assert "ann@corp.com" not in out and "555-0199" not in out
    assert "2026-10-11" in out and "build 1234" in out
    assert guard.for_model("gh", "GitHub", text) == text  # "mask": the model call masks secrets only


def test_send_nothing_replaces_the_content_and_is_reported(policies):
    out = guard.for_model("jira", "Jira", "ABC-1 has the customer's secret plan")
    assert "secret plan" not in out and "not sent to the language model" in out
    assert guard.withheld() == ["Jira"] and not guard.allowed("jira") and guard.allowed("webex")


def test_an_integration_without_a_choice_gets_the_strict_default(policies):
    assert guard.policy("nope") == "strict" and guard.policy("gh") == "mask"  # an explicit choice is kept
    assert "ann@corp.com" not in guard.for_model("nope", "New", "mail ann@corp.com")


def test_the_administrators_own_words_are_masked_case_insensitively(monkeypatch):
    monkeypatch.setattr(guard, "_terms", ["Project Falcon", "acme corp"])
    out = guard.clean("PROJECT FALCON budget for Acme Corp")
    assert out == "[REDACTED:custom] budget for [REDACTED:custom]" and guard.total() == 2


def test_the_policy_and_terms_are_read_from_the_saved_settings(monkeypatch):
    from app.core.db import SessionLocal
    from app.core.models import Plugin

    with SessionLocal() as db:
        db.add(Plugin(id="pol-test", name="P", icon="x", enabled=False, source="custom", config={"transport": "streamable_http", "url": "https://x", "model_data": "withhold"}, secret_names=[]))
        db.commit()
    monkeypatch.setitem(runtime_settings._db_values, "llm_custom_terms", "Falcon; ab; Acme Corp\nSecret Lab")
    try:
        asyncio.run(guard.refresh(force=True))
        assert guard.policy("pol-test") == "withhold"
        assert guard._terms == ["Secret Lab", "Acme Corp", "Falcon"]  # "ab" is too short; longest first
    finally:
        with SessionLocal() as db:
            db.query(Plugin).filter(Plugin.id == "pol-test").delete()
            db.commit()
        asyncio.run(guard.refresh(force=True))


def test_a_bad_policy_value_is_refused():
    from app.core.mcp_model import MCPServerConfig

    assert MCPServerConfig(url="https://x", model_data="strict").model_extra["model_data"] == "strict"
    with pytest.raises(ValueError):
        MCPServerConfig(url="https://x", model_data="everything")


# ---- IP addresses, usernames and passwords are always masked --------------------------------------------------------------
@pytest.mark.parametrize("text,gone", [
    ("server 10.12.3.4 is down", "10.12.3.4"), ("ping 192.168.0.1, 8.8.8.8", "8.8.8.8"), ("v6 2001:db8::1 and fe80::1ff:fe23:4567:890a", "2001:db8::1"),
    ("full 2001:0db8:85a3:0000:0000:8a2e:0370:7334 ok", "8a2e:0370"),
    ("password: abc", "abc"), ("pwd=hunter2", "hunter2"), ("Password is Winter2026", "Winter2026"), ('"password": "pa55"', "pa55"),
    ("username: jdoe", "jdoe"), ("user_id = a1234", "a1234"), ('{"username": "maheanan"}', "maheanan"), ("ssh user=root host", "root"), ("the user is bob99", "bob99"),
    ("uid=501(maheanan)", "maheanan")])
def test_ip_addresses_usernames_and_passwords_are_always_masked(text, gone):
    assert gone not in guard.clean(text) and guard.total() >= 1


@pytest.mark.parametrize("text", [
    "The password reset flow is slow", "Login: failed twice", "as a user I want a report", "time 10:30:45 and 2026-10-11", "version 1.2.3", "token: refresh",
    "user story ABC-12", "the password is incorrect"])
def test_prose_about_users_and_passwords_is_not_mangled(text):
    assert guard.clean(text) == text and guard.total() == 0


# ---- URLs, hostnames, SSH details: masked by reversible placeholders; SSH keys masked for good ----------------------------------
@pytest.mark.parametrize("text,gone", [
    ("see https://github.cisco.com/org/repo/pull/7 now", "github.cisco.com"), ("clone git@github.com:org/repo.git", "github.com"),
    ("ssh -p 22 bob@build01.corp.example.com uptime", "build01"), ("scp file.txt deploy@10.0.0.5:/tmp", "deploy@"),
    ("host: prod-db-3 is slow", "prod-db-3"), ("hostname=web7", "web7"), ("api.internal.example.org is down", "api.internal.example.org"),
    ("jdbc:postgresql://db.example.com:5432/app", "db.example.com"), ("redis://cache.example.com:6379", "cache.example.com"),
    ("use -i ~/.ssh/id_ed25519 to log in", ".ssh"), ("key file deploy.pem", "deploy.pem"), ("known_hosts changed", "known_hosts")])
def test_urls_hostnames_and_ssh_details_do_not_reach_the_model(text, gone):
    assert gone not in guard.clean(text) and guard.total() >= 1


@pytest.mark.parametrize("text", ["main.py and Node.js and index.html", "e.g. this, i.e. that", "version 1.2.3 build", "ABC-123 org/repo#7", "from bob@ to alice", "see section 3.2"])
def test_files_versions_and_prose_are_not_taken_for_hosts(text):
    assert guard.clean(text) == text and guard.total() == 0


BLOB = "AAAAB3NzaC1yc2EAAAADAQABAAABgQC7" + "x" * 60


@pytest.mark.parametrize("key", [
    "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAA\n-----END OPENSSH PRIVATE KEY-----",
    "-----BEGIN RSA PRIVATE KEY-----\nMIIEow\n-----END RSA PRIVATE KEY-----",
    f"ssh-rsa {BLOB} bob@laptop", f"ssh-ed25519-cert-v01@openssh.com {BLOB} bob@laptop", f"sk-ssh-ed25519@openssh.com {BLOB}", BLOB,
    "-----BEGIN SSH2 PUBLIC KEY-----\nAAAAB3Nza\n-----END SSH2 PUBLIC KEY-----", "PuTTY-User-Key-File-3: ssh-ed25519\nPrivate-MAC: abcdef0123",
    "SHA256:" + "A" * 43, "aa:bb:cc:dd:ee:ff:00:11:22:33:44:55:66:77:88:99"])
def test_every_kind_of_ssh_key_is_masked_for_good(key):
    out = guard.clean(f"here: {key} thanks")
    assert "[REDACTED:" in out and "AAAAB3Nza" not in out and "b3BlbnNz" not in out and "MIIEow" not in out and "bob@laptop" not in out
    assert guard.restore(out) == out  # nothing to swap back: keys never return


def test_placeholders_are_swapped_back_into_the_answer_and_the_tool_calls_but_secrets_are_not(monkeypatch):
    class Fake:
        async def step(self, messages, tools, system, max_tokens):
            seen = str(messages)
            assert "github.cisco.com" not in seen and "ghp_" not in seen and "[URL_1]" in seen and "[HOST_1]" in seen
            return [{"type": "text", "text": "Open [URL_1] on [HOST_1] (token was [REDACTED:github-token]) [URL_9]"},
                    {"type": "tool_use", "id": "u", "name": "gh__pr", "input": {"url": "[URL_1]", "n": 7}}]

    monkeypatch.setattr(llm, "provider", lambda **kw: Fake())
    guard.begin()
    msg = [{"role": "user", "content": f"check https://github.cisco.com/org/repo/pull/7 on build01.corp.example.com with {GH}"}]
    blocks = asyncio.run(llm.step(msg, [], "system"))
    assert blocks[0]["text"] == "Open https://github.cisco.com/org/repo/pull/7 on build01.corp.example.com (token was [REDACTED:github-token]) [URL_9]"
    assert blocks[1]["input"] == {"url": "https://github.cisco.com/org/repo/pull/7", "n": 7}


def test_the_same_host_keeps_the_same_placeholder_and_two_hosts_differ():
    out = guard.clean("a.example.com then b.example.com then a.example.com")
    assert out == "[HOST_1] then [HOST_2] then [HOST_1]"


def test_network_masking_can_be_switched_off(monkeypatch):
    monkeypatch.setitem(runtime_settings._db_values, "llm_mask_network", False)
    assert guard.clean("see https://x.example.com/a 10.1.1.1") == "see https://x.example.com/a 10.1.1.1"


def test_every_mask_is_counted():
    guard.begin()
    guard.clean("see https://a.example.com x@y.com host: db7 uid=5(bob) -i ~/.ssh/id_rsa SHA256:" + "A" * 43 + " ping 10.1.1.1")
    assert guard.total() >= 6


def test_emails_become_placeholders_the_hub_swaps_back_in_strict_mode(monkeypatch):
    monkeypatch.setattr(guard, "_policy", {"jira": "strict"})
    out = guard.for_model("jira", "Jira", "assignee ann@corp.example.com reporter ann@corp.example.com, bo@corp.example.com")
    assert "corp.example.com" not in out and out.count("[MAIL_1]") == 2 and "[MAIL_2]" in out
    assert guard.restore("search [MAIL_1]") == "search ann@corp.example.com"


def test_a_password_inside_a_url_never_reaches_the_model_or_comes_back():
    out = guard.clean("clone https://bob:s3cr3tPass@git.example/x.git now")
    assert "s3cr3tPass" not in out and "git.example" not in out
    assert "s3cr3tPass" not in guard.restore(out)  # the password is masked for good; only the rest of the URL is swapped back


# ---- people's names, and masking at send time (the stored conversation keeps the real values) -------------------------------------
import json  # noqa: E402

JIRA = json.dumps({"issues": [{"key": "ABC-1", "summary": "Fix login", "status": {"name": "In Progress"}, "priority": {"name": "High"},
                               "assignee": {"display_name": "Ann Lee", "email": "ann@corp.example.com"}, "reporter": {"name": "Bob Smith", "accountId": "a1"},
                               "comments": [{"author": {"display_name": "Cy Park"}, "body": "Ann Lee, please check. Thanks, Cy Park"}]}]})


@pytest.fixture
def names_on(monkeypatch):
    monkeypatch.setitem(runtime_settings._db_values, "llm_mask_names", True)
    monkeypatch.setattr(guard, "_policy", {"jira": "strict", "web": "withhold"})
    monkeypatch.setattr(guard, "_pnames", {"jira": "Jira", "web": "Webex"})


def turn(text, source="jira"):
    return [{"role": "user", "content": "what is Ann Lee working on? Ask Bob Smith"},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "jira__search", "input": {"q": "x"}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": text, "is_error": False, "source": source}]}]


def test_names_in_person_fields_are_masked_everywhere_including_what_the_user_typed(names_on):
    out = json.dumps(guard.prepare(turn(JIRA)))
    for name in ("Ann Lee", "Bob Smith", "Cy Park", "ann@corp.example.com"):
        assert name not in out
    assert out.count("[PERSON_1]") >= 3 and "[PERSON_2]" in out and "[PERSON_3]" in out  # the typed question, the assignee and the comment
    assert "In Progress" in out and "Fix login" in out and "ABC-1" in out  # a status or a summary is not a person
    assert "source" not in out  # the tag never reaches the model


def test_the_same_person_keeps_the_same_placeholder_and_it_is_swapped_back_in_the_answer(names_on):
    sent = guard.prepare(turn(JIRA))
    assert "What is [PERSON_1] working on" in sent[0]["content"].capitalize() or "[PERSON_1]" in sent[0]["content"]
    assert guard.restore("Ask [PERSON_2] about it; [PERSON_1] owns it") == "Ask Bob Smith about it; Ann Lee owns it"
    assert guard.restore({"q": "assignee = [PERSON_1]"}) == {"q": "assignee = Ann Lee"}


def test_names_can_be_switched_off(names_on, monkeypatch):
    monkeypatch.setitem(runtime_settings._db_values, "llm_mask_names", False)
    assert "Ann Lee" in json.dumps(guard.prepare(turn(JIRA)))


def test_things_that_are_not_people_are_not_masked(names_on):
    stuff = json.dumps({"status": {"name": "To Do"}, "project": {"name": "Phoenix"}, "labels": ["auth"], "assignee": None, "by": "me", "author": "unknown"})
    assert guard.prepare(turn(stuff))[2]["content"][0]["content"] == stuff


def test_the_stored_conversation_is_never_changed_and_later_messages_get_consistent_placeholders(names_on):
    history = turn(JIRA)
    before = json.dumps(history)
    first = json.dumps(guard.prepare(history))
    assert json.dumps(history) == before and "Ann Lee" in before  # the real result stays in the history
    guard.begin()  # the next request: a new, empty vault
    history += [{"role": "assistant", "content": "[removed]"}, {"role": "user", "content": "and what about Ann Lee's other issues?"}]
    second = guard.prepare(history)
    assert json.dumps(second[:3]) == first  # the old part is rebuilt exactly as before
    assert second[-1]["content"] == "and what about [PERSON_1]'s other issues?"
    assert guard.restore("[PERSON_1]") == "Ann Lee"


def test_a_withheld_integration_is_decided_when_the_conversation_is_sent_not_when_it_is_stored(names_on):
    history = turn("Customer Acme has a secret plan", source="web")
    assert "secret plan" in json.dumps(history)  # still stored, so the pages and the history keep working
    sent = json.dumps(guard.prepare(history))
    assert "secret plan" not in sent and "not sent to the language model" in sent and guard.withheld() == ["Webex"]
    monkey = guard._policy
    guard._policy = {**monkey, "web": "strict"}  # the admin changes the policy: the very same history is now sent
    try:
        assert "secret plan" in json.dumps(guard.prepare(history))
    finally:
        guard._policy = monkey


def test_every_model_call_gets_prepared_messages(names_on, monkeypatch):
    seen = {}

    class Fake:
        async def step(self, messages, tools, system, max_tokens):
            seen["m"] = json.dumps(messages)
            return [{"type": "text", "text": "[PERSON_1] is on it"}]

    monkeypatch.setattr(llm, "provider", lambda **kw: Fake())
    guard.begin()
    blocks = asyncio.run(llm.step(turn(JIRA), [], "system"))
    assert "Ann Lee" not in seen["m"] and "source" not in seen["m"]
    assert blocks[0]["text"] == "Ann Lee is on it"
