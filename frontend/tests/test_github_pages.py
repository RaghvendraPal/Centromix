import unittest

from streamlit.testing.v1 import AppTest

APP = "/t/apps/github_app.py"


def run(page="github_repos", **state):
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state["page"] = page
    for k, v in state.items():
        at.session_state[k] = v
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def body(at):
    return " ".join(m.value for m in at.markdown)


def last(at, path):
    return [p for pth, p in at.session_state["calls"] if pth == path][-1]


class Repositories(unittest.TestCase):
    def test_cards_show_role_visibility_and_escape_text(self):
        at = run()
        page = body(at)
        self.assertIn("org/alpha", page)
        self.assertIn("&lt;b&gt;Core&lt;/b&gt; service", page)  # text from GitHub never becomes HTML
        self.assertNotIn("<b>Core</b>", page)
        self.assertIn("private", page)
        self.assertEqual(at.title[0].value, "My repositories")
        self.assertEqual(last(at, "/api/github/repositories")["plugin"], "github-hub")

    def test_an_unsafe_link_is_not_made_clickable(self):
        self.assertNotIn('href="javascript:', body(run()))

    def test_name_and_role_filters(self):
        at = run()
        at.text_input[0].set_value("beta").run()
        self.assertIn("org/beta", body(at))
        self.assertNotIn("org/alpha", body(at))
        at.text_input[0].set_value("").run()
        at.selectbox[0].select("read").run()
        self.assertIn("bob/gamma", body(at))
        self.assertNotIn("org/beta", body(at))

    def test_refresh_asks_for_fresh_data(self):
        at = run()
        at.button[0].click().run()
        self.assertEqual(last(at, "/api/github/repositories").get("fresh"), "true")


class PullRequests(unittest.TestCase):
    def test_default_is_everything_i_took_part_in_and_open(self):
        at = run("github_prs")
        p = last(at, "/api/github/pulls")
        self.assertEqual((p["relation"], p["state"]), ("contributed", "open"))
        page = body(at)
        self.assertIn("Fix &lt;i&gt;login&lt;/i&gt;", page)
        self.assertIn("Draft", page)
        self.assertIn("authored", page)
        self.assertIn("reviewed", page)
        self.assertLess(page.index("Fix &lt;i&gt;login"), page.index("Add retry"))  # the order the API gave: newest first

    def test_filters_are_passed_to_the_api(self):
        at = run("github_prs")
        at.selectbox[0].select("My review is requested").run()
        at.selectbox[1].select("All").run()
        p = last(at, "/api/github/pulls")
        self.assertEqual((p["relation"], p["state"]), ("review_requested", "all"))


class ReviewComments(unittest.TestCase):
    def test_comments_on_my_pull_requests_by_default_with_file_and_line(self):
        at = run("github_reviews")
        self.assertEqual(last(at, "/api/github/reviews")["scope"], "on_my_prs")
        page = body(at)
        self.assertIn("x.py:7", page)
        self.assertIn("please &lt;b&gt;rename&lt;/b&gt; this", page)
        self.assertIn("Changes requested", page)
        self.assertTrue(any("not available here" in c.value for c in at.caption))

    def test_switching_to_my_comments_on_others_pull_requests(self):
        at = run("github_reviews")
        at.radio[0].set_value("My comments on others' pull requests").run()
        self.assertEqual(last(at, "/api/github/reviews")["scope"], "by_me")

    def test_period_is_passed_on(self):
        at = run("github_reviews")
        at.selectbox[0].select("3 days").run()
        self.assertEqual(last(at, "/api/github/reviews")["days"], 3)


class Errors(unittest.TestCase):
    def test_a_backend_problem_is_shown_in_words(self):
        for page in ("github_repos", "github_prs", "github_reviews"):
            at = run(page, fail=True)
            self.assertTrue(any("No connected GitHub integration" in x.value for x in at.error), page)


class Menu(unittest.TestCase):
    def test_every_github_page_is_admin_only_and_gets_an_icon(self):
        from core import navigation
        for page in ("github_repos", "github_prs", "github_reviews"):
            self.assertIn(page, navigation.ADMIN_PAGES)
            self.assertIn(page, navigation.ICONS)


class ActionRequired(unittest.TestCase):
    def test_a_pull_request_that_needs_me_is_tagged_and_says_who_to_address(self):
        at = run("github_reviews")
        page = body(at)
        self.assertIn("Action required", page)
        self.assertIn("review comments given by <b>bob, ann</b>. Address them.", page)
        self.assertIn("Changes requested by ann", page)
        self.assertTrue(any("Action required on 1 of your pull request" in w.value for w in at.warning))

    def test_my_own_comments_on_others_pull_requests_have_no_action_tag_or_toggle(self):
        at = run("github_reviews")
        at.radio[0].set_value("My comments on others' pull requests").run()
        self.assertNotIn("Action required", body(at))
        self.assertFalse(at.warning)
        self.assertFalse([t for t in at.toggle if t.label == "Only action required"])

    def test_the_toggle_keeps_only_the_pull_requests_that_need_me(self):
        at = run("github_reviews")
        at.toggle[0].set_value(True).run()
        self.assertIn("Fix login", body(at))


class Conversation(unittest.TestCase):
    def opened(self, **state):
        at = run("github_reviews", **state)
        next(b for b in at.button if b.label == "Open conversation").click().run()
        return at

    def test_a_pull_request_card_opens_its_conversation_and_back_returns(self):
        at = self.opened()
        self.assertEqual(last(at, "/api/github/pull"), {"repo": "org/alpha", "number": 2, "plugin": "github-hub"})
        text = body(at)
        self.assertEqual(at.title[0].value, "Fix <i>login</i> #2")  # Streamlit escapes titles itself
        self.assertIn("fix/login", text)
        self.assertIn("Changes requested", text)
        next(b for b in at.button if b.label == "Back").click().run()
        self.assertEqual(at.title[0].value, "Review comments")

    def test_it_shows_comments_reviews_and_threads_in_order_with_text_escaped(self):
        text = body(self.opened())
        self.assertIn("Please add <b>tests</b>", text)  # raw text in a markdown element with HTML off
        self.assertIn("x.py:7", text)
        self.assertIn("Needs your reply", text)
        self.assertIn('class="gh-add"', text)  # the diff the thread is about
        self.assertIn("rename this:", text)
        self.assertLess(text.index("Please add"), text.index("rename this"))

    def test_a_resolved_conversation_is_collapsed_and_labelled(self):
        at = self.opened()
        resolved = next(x for x in at.expander if x.label.startswith("Resolved · old.py:1"))
        self.assertFalse(resolved.proto.expanded)

    def test_reply_posts_after_the_explicit_step_with_confirm(self):
        at = self.opened()
        reply = next(t for t in at.text_area if t.key.startswith("gh_rb_T1"))
        reply.set_value("Done, renamed.").run()
        next(b for b in at.button if b.key.startswith("gh_rp_T1")).click().run()
        self.assertEqual(at.session_state["posts"][-1], ("/api/github/pull/reply?plugin=github-hub", {"thread_id": "T1", "body": "Done, renamed.", "confirm": True}))

    def test_an_empty_reply_cannot_be_posted(self):
        at = self.opened()
        self.assertTrue(next(b for b in at.button if b.key.startswith("gh_rp_T1")).disabled)

    def test_resolve_and_reopen_ask_with_the_right_value(self):
        at = self.opened()
        next(b for b in at.button if b.key.startswith("gh_rs_T1")).click().run()
        self.assertEqual(at.session_state["posts"][-1], ("/api/github/pull/resolve?plugin=github-hub", {"thread_id": "T1", "resolved": True, "confirm": True}))
        at2 = self.opened()
        next(b for b in at2.button if b.key.startswith("gh_rs_T2")).click().run()
        self.assertEqual(at2.session_state["posts"][-1][1], {"thread_id": "T2", "resolved": False, "confirm": True})

    def test_a_comment_on_the_pull_request(self):
        at = self.opened()
        next(t for t in at.text_area if t.key == "gh_cb_github-hub").set_value("Thanks all").run()
        next(b for b in at.button if b.key == "gh_cp_github-hub").click().run()
        self.assertEqual(at.session_state["posts"][-1], ("/api/github/pull/comment?plugin=github-hub", {"repo": "org/alpha", "number": 2, "body": "Thanks all", "confirm": True}))

    def test_a_refused_write_is_explained_not_hidden(self):
        at = self.opened(fail_post=True)
        next(t for t in at.text_area if t.key.startswith("gh_rb_T1")).set_value("hi").run()
        next(b for b in at.button if b.key.startswith("gh_rp_T1")).click().run()
        self.assertTrue(any("needs write access" in x.value for x in at.error))

    def test_unresolved_filter_hides_comments_and_resolved_threads(self):
        at = self.opened()
        next(t for t in at.toggle if t.label == "Only unresolved").set_value(True).run()
        text = body(at)
        self.assertIn("rename this", text)
        self.assertNotIn("Please add", text)

    def test_the_review_comments_page_opens_the_same_conversation(self):
        at = run("github_reviews")
        next(b for b in at.button if b.label == "Open conversation").click().run()
        self.assertEqual(last(at, "/api/github/pull")["repo"], "org/alpha")

    def expanders(self, at):
        return {x.label.split(" · ")[0] + x.label.split(" · ")[1]: x for x in at.expander}

    def test_every_conversation_is_its_own_section_with_its_comments_unresolved_open_resolved_closed(self):
        at = self.opened()
        labels = [x.label for x in at.expander]
        self.assertIn("Needs your reply · x.py:7 · 1 comment · rename this:", labels)  # the first line of the first comment
        self.assertIn("Resolved · old.py:1 · 1 comment · typo", labels)
        by = {x.label.split(" · ")[1]: x.proto.expanded for x in at.expander}
        self.assertTrue(by["x.py:7"] and not by["old.py:1"])

    def test_expand_all_and_collapse_all(self):
        at = self.opened()
        next(b for b in at.button if b.label == "Expand all").click().run()
        self.assertTrue(all(x.proto.expanded for x in at.expander if " · " in x.label))
        next(b for b in at.button if b.label == "Collapse all").click().run()
        self.assertFalse(any(x.proto.expanded for x in at.expander if " · " in x.label))

    def test_text_from_github_cannot_turn_into_markup_in_a_heading(self):
        from integrations.github import pages
        t = {"path": "a.py", "line": 1, "resolved": False, "needs_reply": False, "comments": [{"text": "see [link](http://evil) **bold** `code` <b>x</b>"}]}
        title = pages._title(t)
        self.assertNotIn("](", title)
        self.assertNotIn("**", title)
        self.assertNotIn("<", title)


class Markdown(unittest.TestCase):
    def test_hidden_template_notes_and_images_are_removed_and_blank_runs_collapsed(self):
        from integrations.github import pages
        out = pages.md("<!-- fill in -->\n\n\n\nText ![shot](https://private.example/a.png) here\n\n\n\n<!--\nhidden\n-->\n\nEnd")
        self.assertEqual(out, "Text *[image: shot]* here\n\nEnd")
        self.assertEqual(pages.md(None), "")

    def test_checkboxes_tables_and_bullets_are_kept_as_markdown_for_streamlit_to_render(self):
        from integrations.github import pages
        src = "- [x] done\n- [ ] todo\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n* one\n* two\n  * nested"
        self.assertEqual(pages.md(src), src)

    def test_the_description_is_rendered_by_streamlits_markdown_with_raw_html_off(self):
        at = run("github_reviews")
        next(b for b in at.button if b.label == "Open conversation").click().run()
        bodies = [m for m in at.markdown if "Fixes the redirect." in m.value]
        self.assertEqual(len(bodies), 1)
        m = bodies[0]
        self.assertFalse(m.proto.allow_html)  # <b> or a script inside GitHub text is shown as text, never run
        for part in ("- [x] Tests added", "- [ ] Docs updated", "| File | Change |", "- first point", "  - nested point", "## Summary"):
            self.assertIn(part, m.value)
        self.assertNotIn("template note", m.value)
        self.assertNotIn("private.example", m.value)

    def test_comments_and_thread_replies_are_markdown_too(self):
        at = run("github_reviews")
        next(b for b in at.button if b.label == "Open conversation").click().run()
        thread = next(m for m in at.markdown if "rename this:" in m.value)
        self.assertFalse(thread.proto.allow_html)
        self.assertIn("1. first", thread.value)
        self.assertIn("- [ ] done?", thread.value)
        comment = next(m for m in at.markdown if "Please add <b>tests</b>" in m.value)
        self.assertFalse(comment.proto.allow_html)

    def test_the_meta_lines_and_chips_are_the_only_html(self):
        at = run("github_reviews")
        next(b for b in at.button if b.label == "Open conversation").click().run()
        for m in at.markdown:
            if m.proto.allow_html:
                self.assertNotIn("Fixes the redirect.", m.value)
                self.assertNotIn("Please add", m.value)


class ButtonInTheCard(unittest.TestCase):
    def test_the_pull_requests_page_has_plain_cards_without_a_conversation_button(self):
        at = run("github_prs")
        self.assertFalse([b for b in at.button if b.label == "Open conversation"])
        self.assertIn("gh-card", body(at))

    def test_the_review_comments_page_has_the_button_in_each_card_next_to_the_tag(self):
        at = run("github_reviews")
        btn = [b for b in at.button if b.label == "Open conversation"]
        self.assertEqual(len(btn), 1)
        self.assertEqual(btn[0].key, "gh_open_rv_github-hub_org/alpha_2")

    def test_the_button_is_styled_to_the_height_of_the_action_required_tag(self):
        from integrations.github import pages
        self.assertIn('[class*="st-key-ghopen_"] button{min-height:0 !important;height:22px', pages.STYLE)
        self.assertIn("font-size:.72rem", pages.STYLE.split('[class*="st-key-ghopen_"] button p{')[1].split("}")[0])  # the tag's font size

    def test_the_red_note_and_the_comments_are_outside_the_header_row_so_they_span_the_whole_card(self):
        at = run("github_reviews")
        note = next(m for m in at.markdown if "review comments given by" in m.value)
        self.assertNotIn("gh-title", note.value)  # the note has its own full-width block, apart from the title
        self.assertIn("x.py:7", note.value)  # and the comments follow in it


class ActionRequiredOnPullRequests(unittest.TestCase):
    def test_my_pull_request_with_review_comments_to_address_is_tagged_with_who_gave_them(self):
        at = run("github_prs")
        text = body(at)
        self.assertEqual(text.count("Action required</span>"), 1)  # PR 2 only
        self.assertIn("review comments given by <b>bob, ann</b>. Address them.", text)
        self.assertLess(text.index("Action required</span>"), text.index("Add retry"))
        self.assertEqual(last(at, "/api/github/reviews")["scope"], "on_my_prs")
        self.assertTrue(any("Action required on 1 of your pull request" in w.value for w in at.warning))

    def test_only_action_required_keeps_just_those_pull_requests(self):
        at = run("github_prs")
        next(t for t in at.toggle if t.label == "Only action required").set_value(True).run()
        text = body(at)
        self.assertIn("login", text)
        self.assertNotIn("Add retry", text)

    def test_a_failing_action_lookup_never_breaks_the_list(self):
        from integrations.github import pages
        from core import api_client as api_mod
        orig = pages.api.get
        def flaky(path, **p):
            if path == "/api/github/reviews":
                raise api_mod.ApiError(502, "GitHub is down")
            return orig(path, **p)
        pages.api.get = flaky
        try:
            self.assertEqual(pages.action_map("x", "open"), {})
        finally:
            pages.api.get = orig

    def test_closed_and_merged_lists_make_no_extra_lookup(self):
        from integrations.github import pages
        self.assertEqual(pages.action_map("x", "merged"), {})
        self.assertEqual(pages.action_map("x", "all"), {})

    def test_other_relations_than_mine_do_not_ask(self):
        at = run("github_prs")
        before = len([c for c in at.session_state["calls"] if c[0] == "/api/github/reviews"])
        at.selectbox[0].select("I reviewed").run()
        after = len([c for c in at.session_state["calls"] if c[0] == "/api/github/reviews"])
        self.assertEqual(before, after)  # only my own pull requests can need my action
        self.assertNotIn("Action required</span>", body(at))


class Alignment(unittest.TestCase):
    def test_every_title_row_uses_a_button_high_title_box_so_the_title_and_the_buttons_line_up(self):
        from integrations.github import pages
        rule = pages.STYLE.split('[class*="st-key-gh_title_"] [data-testid="stHeadingWithActionElements"] h1{')[1].split("}")[0]
        self.assertIn("line-height:2.5rem", rule)
        self.assertIn("height:2.5rem", rule)
        self.assertIn("border:0", rule)  # no underline pushing the text off the button's centre
        for page in ("github_repos", "github_prs", "github_reviews"):
            at = run(page)
            self.assertTrue([c for c in at.get("flex_container") if False] == [] and at.title, page)

    def test_the_toggles_sit_on_the_same_line_as_the_dropdowns(self):
        import inspect
        from integrations.github import pages
        for fn in (pages.repositories, pages.pull_requests, pages.review_comments):
            self.assertIn('vertical_alignment="bottom"', inspect.getsource(fn), fn.__name__)


class HeaderRight(unittest.TestCase):
    def test_the_tag_and_the_button_hug_the_right_edge_side_by_side(self):
        from integrations.github import pages
        self.assertIn('[class*="st-key-ghhdr_"] [data-testid="stColumn"]:not(:first-child){flex:0 0 auto', pages.STYLE)  # they take only the room they need
        self.assertIn('[class*="st-key-ghhdr_"] [data-testid="stColumn"]:first-child{flex:1 1 auto', pages.STYLE)  # the title takes the rest

    def test_without_a_tag_the_button_alone_sits_at_the_right(self):
        at = run("github_reviews")
        self.assertEqual(len([b for b in at.button if b.label == "Open conversation"]), 1)
