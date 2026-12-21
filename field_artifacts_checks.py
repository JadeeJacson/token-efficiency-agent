from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from field_artifacts import QUOTE, advance, check, init, repo_files


class Revisions(TestCase):
    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)/"candidate"

    def test_owner(self):
        root = self.root
        init("repo", root)
        self.assertTrue(check("repo", root, 1))
        for k,v in repo_files(8181,"Kai").items():
            (root/k).write_bytes(v.encode())
        advance("repo", root)
        for k in ["src/settings.py", "deploy/site.env"]:
            (root/k).write_bytes((root/k).read_bytes().replace(b"8181", b"8282"))
        self.assertFalse(check("repo", root, 2))
        (root/"deploy/site.env").write_bytes(repo_files(8282,"Kai")["deploy/site.env"].encode())
        self.assertEqual(check("repo", root, 2), ["deploy/site.env"])

    def test_story(self):
        root = self.root
        init("article", root)
        self.assertTrue(check("article", root, 1))
        path = root/"story.md"
        path.write_text("# 等雨\n21:40，我在东门等。"+QUOTE, encoding="utf-8")
        advance("article", root)
        self.assertTrue(check("article", root, 2))
        path.write_text("# 等雨\n21:55，我在东门等。"+QUOTE, encoding="utf-8")
        self.assertFalse(check("article", root, 2))

    @skipUnless(find_spec("pptx"), "optional python-pptx")
    def test_slides(self):
        from pptx import Presentation
        root = self.root
        init("slides", root)
        self.assertTrue(check("slides", root, 1))
        path = root/"brief.pptx"
        deck = Presentation(path)
        deck.slides[1].shapes[1].text = "访谈36人"
        deck.slides[2].shapes[1].text = "仅为初步观察"
        deck.save(path)
        advance("slides", root)
        self.assertIn("order", check("slides", root, 2))
        ids = deck.slides._sldIdLst
        ids.insert(0, ids[1])
        deck.slides[2].shapes[1].text += "，下一步扩大样本"
        deck.save(path)
        self.assertEqual(check("slides", root, 2), [])
