import unittest

from streamlit.testing.v1 import AppTest

APP = "/t/apps/profile_app.py"


def run(page=None, **user):
    at = AppTest.from_file(APP, default_timeout=60)
    if user:
        at.session_state["user"] = {"id": "u1", "email": "maheanan@cisco.com", "display_name": "Mahesh Anan", "role": "admin", "auth_provider": "local",
                                    "created_at": "2026-10-01T08:00:00", "last_login_at": None, "preferences": {}, **user}
    if page:
        at.session_state["page"] = page
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def page(at):
    return " ".join(m.value for m in at.markdown)


class Menu(unittest.TestCase):
    def test_avatar_shows_initials_and_the_menu_names_the_user(self):
        at = run()
        self.assertEqual(at.session_state["user"]["display_name"], "Mahesh Anan")
        self.assertIn("Mahesh Anan", page(at))
        self.assertIn("maheanan@cisco.com", page(at))
        self.assertIn("admin", page(at))
        self.assertEqual(len(at.get("popover")), 1)

    def test_selecting_a_mock_user_switches_the_profile(self):
        at = run()
        at.selectbox(key="mock_user_id").set_value("u2").run()
        self.assertEqual(at.session_state["user"]["id"], "u2")
        self.assertEqual(at.session_state["user"]["email"], "alex@example.com")
        self.assertIn("Alex Example", page(at))

    def test_initials_for_names_emails_and_odd_input(self):
        from views import profile_menu as pm
        self.assertEqual(pm.initials({"display_name": "Mahesh Anan"}), "MA")
        self.assertEqual(pm.initials({"display_name": "Cher"}), "CH")
        self.assertEqual(pm.initials({"email": "ann.lee@x.com"}), "AL")
        self.assertEqual(pm.initials({"display_name": "<b>"}), "B")  # markup never shows up in the avatar
        self.assertEqual(pm.initials({}), "?")

    def test_sign_out_is_in_the_menu(self):
        at = run()
        next(b for b in at.button if b.key == "menu_signout").click().run()
        self.assertEqual(at.session_state["signed_out"], [True])

    def test_choosing_dark_saves_it_for_the_user_and_applies_it(self):
        at = run()
        self.assertNotIn("hub-dark", page(at))  # light by default
        at.get("button_group")[0].set_value("Dark").run()
        self.assertEqual(at.session_state["calls"][-1], ("/api/auth/me", {"preferences": {"theme": "dark"}}))
        self.assertIn('id="hub-dark"', page(at))  # the navy dark theme: one colour matrix for the page content
        self.assertIn("filter: url(#hub-dark)", page(at))
        self.assertIn("#0B1A2E", page(at))  # the page background, a navy that matches the sidebar

    def test_system_follows_the_computers_setting(self):
        at = run(preferences={"theme": "system"})
        self.assertIn("prefers-color-scheme: dark", page(at))
        self.assertIn("filter: url(#hub-dark)", page(at))

    def test_an_unknown_saved_theme_falls_back_to_light(self):
        from views import profile_menu as pm
        self.assertEqual(pm.mode({"preferences": {"theme": "neon"}}), "light")
        self.assertEqual(pm.mode({"preferences": {}}), "light")


class ProfilePage(unittest.TestCase):
    def test_shows_who_the_user_is(self):
        at = run("profile")
        self.assertEqual(at.title[0].value, "My profile")
        text = page(at)
        self.assertIn("Member since", text)
        self.assertIn("01 Oct 2026", text)
        self.assertIn("11 Oct 2026", text)

    def test_the_name_can_be_changed(self):
        at = run("profile")
        next(t for t in at.text_input if t.label == "Display name").set_value("Mahesh A")
        next(b for b in at.button if b.label == "Save name").click().run()
        self.assertEqual(at.session_state["calls"][-1], ("/api/auth/me", {"display_name": "Mahesh A"}))
        self.assertEqual(at.session_state["user"]["display_name"], "Mahesh A")

    def test_sign_out_is_on_the_page_too(self):
        at = run("profile")
        next(b for b in at.button if b.key == "account_signout").click().run()
        self.assertEqual(at.session_state["signed_out"], [True])

    def test_password_change_form_is_still_there(self):
        at = run("profile")
        self.assertTrue([t for t in at.text_input if t.label == "Current password"])


class DarkTheme(unittest.TestCase):
    def test_the_sidebar_and_the_avatar_are_never_filtered(self):
        from core import theme
        selector = theme._DARK.split("{ filter: url(#hub-dark); }")[0]  # everything the filter is applied to
        self.assertNotIn("stSidebar", selector)
        self.assertIn(":not(:has(.st-key-profile_menu))", selector)

    def test_the_matrix_maps_white_to_a_navy_surface_and_dark_text_to_light(self):
        import re
        from core import theme
        vals = [float(x) for x in theme._MATRIX.split()]
        rows = [vals[i:i + 5] for i in range(0, 20, 5)]
        out = lambda rgb: [max(0, min(1, sum(r[j] * rgb[j] / 255 for j in range(3)) + r[4])) * 255 for r in rows[:3]]  # noqa: E731
        white, ink = out((255, 255, 255)), out((27, 39, 51))
        self.assertTrue(white[2] > white[1] > white[0] and max(white) < 90)  # a navy: blue strongest, dark
        self.assertTrue(min(ink) > 190)  # dark text becomes light


class Footer(unittest.TestCase):
    def test_the_sidebar_ends_with_the_same_copyright_notice_as_the_sign_in_page(self):
        from core import legal
        from views import auth
        at = run()
        self.assertEqual([c.value for c in at.sidebar.markdown if f"{legal.APP_NAME}." in c.value], [f"<div>{legal.notice()}</div>"])
        self.assertTrue(legal.notice().startswith("\u00a9 ") and "All rights reserved" in legal.notice())
        self.assertIn("notice()", open(auth.__file__).read())  # the sign-in page reads the very same text

    def test_it_is_in_the_left_menu_only_so_no_page_needs_it_or_makes_room_for_it(self):
        at = run()
        self.assertFalse([m for m in at.main.markdown if "Licensed for internal use" in m.value])
        self.assertNotIn("hub-footer", page(at))
        self.assertIn("position:fixed !important;left:0;right:0;bottom:0", page(at))  # pinned to the bottom of the sidebar

    def test_the_notice_is_escaped(self):
        from core import legal
        old = legal.LICENSE_NOTICE
        legal.LICENSE_NOTICE = "<b>x</b>"
        try:
            self.assertIn("&lt;b&gt;x&lt;/b&gt;", " ".join(m.value for m in run().sidebar.markdown))
        finally:
            legal.LICENSE_NOTICE = old


class FooterLook(unittest.TestCase):
    def test_the_notice_is_one_partition_line_and_the_size_of_the_menu_items(self):
        from views import footer
        rule = footer.STYLE.split(".st-key-sidebar_legal{")[1].split("}")[0]
        self.assertEqual(rule.count("border-top"), 1)  # a single partition line above it
        self.assertNotIn("border-bottom", rule)
        text = footer.STYLE.split('[data-testid="stMarkdownContainer"] *{')[1].split("}")[0]
        self.assertIn("font-size:.875rem", text)  # 14px, like the side menu items
        self.assertIn("margin:0 !important", text)  # Streamlit's negative text margin would clip the last line

    def test_the_top_and_the_bottom_stay_put_while_the_menu_scrolls(self):
        from views import footer
        self.assertIn('[data-testid="stSidebarHeader"]{position:sticky;top:0', footer.STYLE)  # the app name stays at the top
        self.assertIn("position:fixed", footer.STYLE.split(".st-key-sidebar_legal{")[1])  # the notice stays at the bottom
        self.assertIn("stSidebarUserContent", footer.STYLE)  # and the last menu item can scroll clear of it


class ProgressBar(unittest.TestCase):
    def test_the_running_icon_is_hidden_and_a_thin_bar_sweeps_while_a_run_is_in_progress(self):
        from core import theme
        css = theme._CSS
        self.assertIn('[data-testid="stStatusWidget"] { display: none !important; }', css)  # nothing spins behind the notification bell
        self.assertIn('.stApp:has([data-testid="stStatusWidget"])::before', css)  # the bar shows exactly while Streamlit is running
        self.assertIn("@keyframes vc-bar", css)
        self.assertIn("height: 3px", css)
