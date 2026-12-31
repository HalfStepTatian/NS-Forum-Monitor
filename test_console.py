import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from http.client import HTTPConnection
import console as app


class ConsoleTests(unittest.TestCase):
    def test_summary(self):
        row=dict(available=True,title="LIFT S3",price="$6",tags=["LA"],specs="1C",
                 traffic="500GB",link="https://example.org",body="")
        rows=[row,dict(row,title="hidden",filter_reason="排除"),dict(row,title="empty",available=False)]
        for name in ["ppf","dmit"]:
            site=dict(type=name,mode="custom",include=[],exclude=[])
            state={"stock":{},"pending":[]}
            self.assertEqual(app.snapshot(site,rows,state,False),1)
            self.assertIn("LIFT S3",state["pending"][0])
            self.assertNotIn("hidden",state["pending"][0])
            self.assertNotIn("empty",state["pending"][0])
            self.assertEqual(app.snapshot(site,rows,json.loads(json.dumps(state)),False),0)
            self.assertEqual(app.snapshot(site,[],state,True),1)
            self.assertIn("有货 0 款",state["pending"][-1])
            self.assertGreater(app.snapshot(site,[row]*130,state,True),1)
            self.assertTrue(all(len(m.encode("utf-16-le"))<=8192 for m in state["pending"]))

    def test_event_limit(self):
        with patch.multiple(app,events=app.collections.deque(maxlen=200),stats={}):
            site=dict(id="ppf",name="PPF")
            for i in range(200):
                app.log(site,str(i))
            self.assertEqual(len(app.events),200)
            app.log(site,"next")
            self.assertEqual(len(app.events),1)
            self.assertEqual(app.events[0][3],"next")

    def test_snapshot_api(self):
        s=dict(type="ppf",id="ppf",name="PPF")
        with tempfile.TemporaryDirectory() as tmp, patch.multiple(app,BOT=Path(tmp)/"bot.json",
                sessions={"ok":app.time.time()+30},running={"ppf":(s,threading.Event(),None)},
                requests=set(),last_request={},events=app.collections.deque(maxlen=200)):
            app.BOT.touch()
            with self.assertRaises(app.c.Problem):
                app.api("snapshot",s,"")
            app.api("snapshot",s,"ok")
            self.assertEqual(app.requests,{"ppf"})
            with self.assertRaises(app.c.Problem):
                app.api("snapshot",s,"ok")

    def test_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            with patch.multiple(app, root=root, ADMIN=root/"admin.json", BOT=root/"bot.json",
                                CONFIG=root/"sites.json", sessions={}, pairing={}):
                server=app.ThreadingHTTPServer(("127.0.0.1",0),app.Handler)
                threading.Thread(target=server.serve_forever,daemon=True).start()
                self.addCleanup(server.server_close)
                self.addCleanup(server.shutdown)
                headers={"Host":"127.0.0.1:8179","Origin":"http://127.0.0.1:8179","X-Panel":"1"}
                def call(action,code=200,**body):
                    client=HTTPConnection(*server.server_address, timeout=5)
                    client.request("POST","/"+action,json.dumps(body),headers)
                    response=client.getresponse()
                    self.assertEqual(response.status,code,action)
                    if response.getheader("Set-Cookie"):
                        headers["Cookie"]=response.getheader("Set-Cookie").split(";")[0]
                    result=json.loads(response.read())
                    client.close()
                    return result
                self.assertTrue(call("status")["setup"])
                call("remove",400,id="ns")
                call("login",first=True,password="temporary-test-only")
                rows=call("status")["sites"]
                self.assertEqual(len(rows),7)
                dmit=next(x for x in rows if x["id"]=="dmit")
                call("save",id="dmit",site=dict(dmit,interval=90))
                self.assertEqual(next(x for x in call("status")["sites"] if x["type"]=="dmit")["id"],"dmit")
                with patch.object(app.sp,"dmit_diagnose",return_value=[dict(name="StockPing",ok=True,ms=12,detail="ok")]):
                    diag=call("dmit_diagnose")
                    self.assertIn("StockPing",diag["message"])
                sample=dict(rows[1],enabled=True)
                call("save",site=sample)
                saved=call("status")["sites"][-1]
                with patch.object(app.c,"request",return_value=b"<rss><channel><item><title>VPS</title><link>https://example.org/test</link></item></channel></rss>"):
                    self.assertIn("VPS",call("preview",site=saved)["message"])
                call("save",id=saved["id"],site=dict(saved,enabled=False))
                self.assertFalse(call("status")["sites"][-1]["enabled"])
                call("remove",id=saved["id"])
                with patch.object(app.c,"tg",side_effect=[{"username":"testbot"},{ }]):
                    code=call("pair",token="dummy")["link"].split("=")[-1]
                with patch.object(app.c,"tg",return_value=[{"message":{"chat":{"id":123,"type":"private"},"text":"/start "+code}}]),patch.object(app.c,"send") as sender:
                    call("confirm")
                    call("test")
                    self.assertEqual(sender.call_count,2)
                    self.assertNotIn("dummy",str(call("status")))
                call("password",old="temporary-test-only",password="new-password-test")
                call("logout")
                call("login",400,password="temporary-test-only")
                call("login",password="new-password-test")
                # Orphan state cleanup on URL change and remove
                board=dict(rows[2], enabled=False)
                call("save", site=board)
                saved_board=next(x for x in call("status")["sites"] if x["name"]==board["name"])
                old_state=root/("state-"+saved_board["id"]+".json")
                old_state.write_text("{}", encoding="utf-8")
                call("save", id=saved_board["id"], site=dict(saved_board, url="https://example.org/forum-new"))
                self.assertFalse(old_state.exists())
                new_board=next(x for x in call("status")["sites"] if x["name"]==board["name"])
                new_state=root/("state-"+new_board["id"]+".json")
                new_state.write_text("{}", encoding="utf-8")
                call("remove", id=new_board["id"])
                self.assertFalse(new_state.exists())
                headers["Origin"]="https://example.org"
                call("status",403)

    def test_deliver_skips_http_400_without_blocking(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            bot=root/"bot.json"
            state_path=root/"state-t.json"
            bot.write_text(json.dumps({"token":"dummy","chat_id":1}), encoding="utf-8")
            state={"pending":["bad-msg","good-msg"]}
            site=dict(id="t", name="Test")
            with patch.multiple(app, BOT=bot, send_after=0, events=app.collections.deque(maxlen=200)):
                with patch.object(app.c, "send", side_effect=[app.c.Problem("HTTP 400", status=400), None]):
                    retry,failures=app.deliver(site, threading.Event(), state, state_path, 0, 0)
                    self.assertEqual((retry, failures), (0, 0))
                    self.assertEqual(state["pending"], ["good-msg"])
                    app.send_after=0
                    retry,failures=app.deliver(site, threading.Event(), state, state_path, retry, failures)
                    self.assertEqual(state["pending"], [])


if __name__=="__main__":
    unittest.main()
