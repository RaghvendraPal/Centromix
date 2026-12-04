from app.integrations.webex.mentions import filter_messages, mentions_me

ME = {"id": "p1", "displayName": "Alex Doe", "emails": []}


def test_direct_mention():
    assert mentions_me({"mentionedPeople": ["p1"]}, ME)


def test_all_group_toggle():
    m = {"mentionedGroups": ["all"]}
    assert mentions_me(m, ME)
    assert not mentions_me(m, ME, include_all=False)


def test_text_fallback_and_negative():
    assert mentions_me({"text": "hey @alex doe look"}, ME)
    assert filter_messages([{"text": "nothing"}, {"mentionedPeople": ["p1"]}], ME) == [{"mentionedPeople": ["p1"]}]
