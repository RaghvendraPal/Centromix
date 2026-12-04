import unittest
from pathlib import Path

from streamlit.testing.v1 import AppTest

import sys
sys.path.insert(0, "/app")
from content import about as C

APP = "/t/apps/about_app.py"
SVG = Path("/app/static/diagrams")
SRC = Path("/app/content/diagrams")


def run(role="admin", pick=None):
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state["user"] = {"role": role, "email": "a@x.com"}
    at.session_state["access_token"] = "t"
    if pick:
        at.session_state["about_pick"] = pick
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


class Content(unittest.TestCase):
    def test_every_diagram_has_source_svg_and_bullets(self):
        ids = {i for _, ids in C.CATEGORIES for i in ids}
        self.assertEqual(ids, set(C.DIAGRAMS))
        for i in ids:
            self.assertTrue((SRC / f"{i}.mmd").exists() or i in C.HAND_DRAWN, i)
            self.assertTrue((SVG / f"{i}.svg").stat().st_size > 500, i)
            d = C.DIAGRAMS[i]
            self.assertGreaterEqual(len(d["bullets"]), 4, i)
            self.assertTrue(d["title"] and d["summary"], i)

    def test_no_unlisted_diagram_files(self):
        self.assertEqual({p.stem for p in SRC.glob("*.mmd")}, set(C.DIAGRAMS) - C.HAND_DRAWN)


class Page(unittest.TestCase):
    def test_overview_first(self):
        at = run()
        self.assertEqual(at.title[0].value, "How it works")
        self.assertTrue(any(C.OVERVIEW_TITLE == s.value for s in at.subheader))

    def test_diagram_shows_bullets(self):
        at = run(pick="16-chat-agent-loop")
        self.assertEqual(at.subheader[0].value, C.DIAGRAMS["16-chat-agent-loop"]["title"])
        md = " ".join(m.value for m in at.markdown)
        self.assertIn(C.DIAGRAMS["16-chat-agent-loop"]["bullets"][0], md)

    def test_next_moves_on(self):
        at = run(pick="20-big-picture")
        at.button(key="about_next").click().run()
        self.assertEqual(at.session_state["about_pick"], "26-solution-layers")

    def test_admin_only_hidden_from_users(self):
        user = run(role="user")
        keys = {b.key for b in user.button}
        self.assertNotIn("about_19-keys-and-rotation", keys)
        self.assertIn("about_20-big-picture", keys)
        self.assertIn("about_19-keys-and-rotation", {b.key for b in run().button})
