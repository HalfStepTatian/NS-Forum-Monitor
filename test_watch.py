import watch as w
import unittest
from unittest.mock import patch
from pathlib import Path
import tempfile
import json


class Tests(unittest.TestCase):
    def setUp(self):
        raw = w.c.load(Path("config/sites.json"))
        self.ns = w.sites()[0]
        self.feed, self.links, self.page = raw[1:4]

    def test_rss(self):
        p = w.read_site(self.feed,b"<rss><channel><item><title>VPS</title><link>https://test.net/a</link><description>hello</description></item></channel></rss>")[0]
        self.assertTrue(w.match(self.feed,p))
        self.assertIn("hello",w.message(self.feed,p))

    def test_atom(self):
        p = w.read_site(self.feed,b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>9</id><title>VPS</title><link href="/post"/><summary>abc</summary></entry></feed>')[0]
        self.assertEqual(p["link"], "https://example.org/post")
        self.assertEqual(p["body"], "abc")

    def test_links(self):
        rows = w.read_site(self.links,b'<a href="/other">Skip</a><a href="/threads/1">First</a>')
        self.assertEqual(len(rows),1)
        state={}
        w.update(self.links,rows,state)
        w.update(self.links,rows,state)
        self.assertFalse(state["pending"])
        new = w.read_site(self.links,b'<a href="/threads/2">Second</a>')
        w.update(self.links,new+new,state)
        self.assertEqual(len(state["pending"]),1)

    def test_page(self):
        state={}
        for desc in ["缺货","有货","有货","缺货","有货"]:
            rows=w.read_site(self.page,("<div>库存状态<b>"+desc+"</b>商品说明</div>").encode())
            w.update(self.page, rows, state)
        self.assertEqual(len(state["pending"]),2)

    def test_ns(self):
        self.assertTrue(w.match(self.ns,dict(category="trade",title="出一台新商家 VPS",body="")))
        self.assertFalse(w.match(self.ns,dict(category="trade",title="求购 VPS",body="")))

    def test_worker(self):
        data = [b'<a href="/threads/1">Old</a>',b'<a href="/threads/2">New</a>']
        with tempfile.TemporaryDirectory() as folder, patch.object(w,"DATA",Path(folder)), patch.object(w.c,"request",side_effect=data), patch.object(w.c,"send",side_effect=[w.c.Problem("429"),None]) as sender, patch.object(w.time,"monotonic",side_effect=lambda: self.clock), patch.object(w.time,"sleep",side_effect=self.tick):
            self.clock=5000
            with self.assertRaises(KeyboardInterrupt):
                w.worker(self.links,{})
            self.assertEqual(sender.call_count,2)
            self.assertEqual(json.loads((Path(folder)/"state-board.json").read_text(encoding="utf8"))["pending"],[])

    def tick(self,seconds):
        self.clock += seconds
        if self.clock>5250:
            raise KeyboardInterrupt


if __name__=="__main__":
    unittest.main()
