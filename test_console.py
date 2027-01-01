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
        with tempfile.TemporaryDirectory() as tmp, patch.multiple(app,root=Path(tmp),BOT=Path(tmp)/"bot.json",
                sessions={"ok":app.time.time()+30},running={"ppf":(s,threading.Event(),None)},
                requests=set(),last_request={},events=app.collections.deque(maxlen=200)):
            app.BOT.write_text(json.dumps({"token":"111111:aaaaaaaaaaaaaaaaaaaaaaaa","chat_id":1,"name":"@b"}),encoding="utf-8")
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

    def test_env_bootstrap_and_settings_and_direct_pair(self):
        import os
        dummy_token = "123456:abcdefghijklmnopqrstuvwxyz"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = {
                "PF_ADMIN_PASSWORD": "env-init-password-123",
                "PF_TG_TOKEN": dummy_token,
                "PF_TG_CHAT_ID": "-1009876543210",
                "PF_TG_BOT_NAME": "my_env_bot",
                "PF_SITES_JSON": json.dumps([{"id": "ns", "name": "NodeSeek", "type": "nodeseek", "mode": "all", "interval": 90}]),
                "PF_TZ_OFFSET": "9",
                "PF_LOG_LIMIT": "300",
            }
            with patch.dict(os.environ, env, clear=False), patch.multiple(
                app, root=root, ADMIN=root/"admin.json", BOT=root/"bot.json", CONFIG=root/"sites.json",
                sessions={}, pairing={}, events=app.collections.deque(maxlen=200),
            ):
                try:
                    app.bootstrap()
                    self.assertTrue(app.ADMIN.exists())
                    self.assertTrue(app.BOT.exists())
                    self.assertTrue(app.CONFIG.exists())
                    self.assertEqual(app.events.maxlen, 300)
                    self.assertEqual(app.c.load(app.BOT)["chat_id"], -1009876543210)
                    # Bootstrap does not overwrite existing password/bot/sites
                    with patch.dict(os.environ, {"PF_ADMIN_PASSWORD": "other-password-9999", "PF_TG_CHAT_ID": "111"}, clear=False):
                        app.bootstrap()
                    self.assertEqual(app.c.load(app.BOT)["chat_id"], -1009876543210)

                    sid = app.api("login", {"password": "env-init-password-123"}, "")["cookie"]
                    st = app.api("status", {}, sid)
                    self.assertEqual(st["settings"]["tz_offset"], 9)
                    self.assertEqual(st["bot_info"]["chat_id"], "-1009876543210")
                    self.assertTrue(st["bot_info"]["from_env"])
                    self.assertNotIn(dummy_token, json.dumps(st))

                    app.api("settings_save", {"settings": {"panel_refresh": 25, "tz_offset": 8}}, sid)
                    self.assertEqual(app.PANEL_REFRESH, 25)
                    app.api("settings_reset", {}, sid)
                    self.assertEqual(app.PANEL_REFRESH, 10)

                    with patch.object(app.c, "tg", return_value={"username": "directbot"}), patch.object(app.c, "send") as snd:
                        res = app.api("pair_direct", {"token": dummy_token, "chat_id": "-100123456", "set_default": True}, sid)
                        self.assertEqual(snd.call_count, 1)
                    self.assertEqual(res["bot"]["name"], "@directbot")
                    self.assertEqual(app.c.load(app.BOT)["name"], "@directbot")
                    self.assertFalse(app.c.load(app.BOT)["from_env"])
                    self.assertEqual(len(app.api("status", {}, sid)["bots"]), 2)

                    app.api("sites_import", {"sites": [{"id": "dmit", "name": "DMIT", "type": "dmit", "mode": "all", "interval": 120}]}, sid)
                    self.assertEqual([s["id"] for s in app.configs()], ["dmit"])
                    self.assertFalse((root / "state-ns.json").exists())
                finally:
                    app.settings.reset_web(root)
                    with patch.dict(os.environ, {}, clear=True):
                        app.apply_runtime()
                    app.w.RESTOCK_COOLDOWN = 0
                    app.w.NOTIFY_SOLDOUT = False
                    app.w.QUIET_HOURS = ""
                    app.w.QUIET_MUTE_RESTOCK = False
                    app.HEALTH_ALERT = True

    def test_multi_bot_routing_and_independent_throttle(self):
        tok1 = "111111:aaaaaaaaaaaaaaaaaaaaaaaa"
        tok2 = "222222:bbbbbbbbbbbbbbbbbbbbbbbb"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.multiple(
                app, root=root, ADMIN=root/"admin.json", BOT=root/"bot.json", CONFIG=root/"sites.json",
                sessions={}, pairing={}, send_after=0, send_after_map={},
                events=app.collections.deque(maxlen=200),
            ):
                sid = app.api("login", {"first": True, "password": "multi-bot-test-pass"}, "")["cookie"]
                with patch.object(app.c, "tg", side_effect=[{"username": "ns_bot"}, {"username": "stock_bot"}]), \
                     patch.object(app.c, "send"):
                    b1 = app.api("pair_direct", {"token": tok1, "chat_id": "1001", "label": "1号·NS"}, sid)["bot"]
                    b2 = app.api("pair_direct", {"token": tok2, "chat_id": "-1002", "label": "2号·补货"}, sid)["bot"]
                st = app.api("status", {}, sid)
                self.assertEqual(len(st["bots"]), 2)
                self.assertEqual(len(st["boards"]), 13)
                self.assertNotIn(tok1, json.dumps(st))
                self.assertNotIn(tok2, json.dumps(st))

                # Route NS to b1, DMIT & PPF to b2, verify independent throttling
                sent = []
                with patch.object(app.c, "send", side_effect=lambda auth, msg: sent.append((auth["id"], msg))):
                    app.deliver({"id": "ns", "name": "NS", "bot_id": b1["id"]}, threading.Event(), {"pending": ["m-ns"]}, root/"state-ns.json", 0, 0)
                    # Immediately send on b2 -> NOT blocked by b1 throttle
                    app.deliver({"id": "dmit", "name": "DMIT", "bot_id": b2["id"]}, threading.Event(), {"pending": ["m-dmit"]}, root/"state-dmit.json", 0, 0)
                self.assertEqual(sent, [(b1["id"], "m-ns"), (b2["id"], "m-dmit")])

                # Removing b2 clears bot_id on associated site
                app.api("save", {"id": "dmit", "site": {"name": "DMIT 补货", "type": "dmit", "mode": "all", "interval": 120, "bot_id": b2["id"]}}, sid)
                self.assertEqual(next(s for s in app.configs() if s["type"] == "dmit")["bot_id"], b2["id"])
                app.api("bot_remove", {"id": b2["id"]}, sid)
                dmit_site = next(s for s in app.configs() if s["type"] == "dmit")
                self.assertEqual(dmit_site["bot_id"], "")

    def test_bot_content_subscription_and_fanout_deliver(self):
        tok1 = "111111:aaaaaaaaaaaaaaaaaaaaaaaa"
        tok2 = "222222:bbbbbbbbbbbbbbbbbbbbbbbb"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.multiple(
                app, root=root, ADMIN=root/"admin.json", BOT=root/"bot.json", CONFIG=root/"sites.json",
                sessions={}, pairing={}, send_after=0, send_after_map={},
                events=app.collections.deque(maxlen=200),
            ):
                sid = app.api("login", {"first": True, "password": "sub-filter-test-pass"}, "")["cookie"]
                with patch.object(app.c, "tg", side_effect=[{"username": "b_ns"}, {"username": "b_stock"}]), \
                     patch.object(app.c, "send"):
                    b1 = app.api("pair_direct", {"token": tok1, "chat_id": "10", "label": "1号", "scope": "selected", "sites": ["ns"]}, sid)["bot"]
                    b2 = app.api("pair_direct", {"token": tok2, "chat_id": "20", "label": "2号", "scope": "selected", "sites": ["dmit", "ppf"]}, sid)["bot"]
                sent = []
                with patch.object(app.c, "send", side_effect=lambda auth, msg: sent.append((auth["id"], msg))):
                    app.deliver({"id": "dmit", "name": "DMIT"}, threading.Event(), {"pending": ["dmit-msg"]}, root/"s-dmit.json", 0, 0)
                    # Same bot (b2) is throttled immediately after sending dmit-msg
                    ppf_state = {"pending": ["ppf-msg"]}
                    app.deliver({"id": "ppf", "name": "PPF"}, threading.Event(), ppf_state, root/"s-ppf.json", 0, 0)
                    self.assertEqual(ppf_state["pending"], ["ppf-msg"])
                    # Different bot (b1) is NOT blocked by b2's throttle
                    app.deliver({"id": "ns", "name": "NS"}, threading.Event(), {"pending": ["ns-msg"]}, root/"s-ns.json", 0, 0)
                    # After b2 cooldown expires, ppf-msg delivers cleanly
                    app.send_after_map.pop(b2["id"], None)
                    app.deliver({"id": "ppf", "name": "PPF"}, threading.Event(), ppf_state, root/"s-ppf.json", 0, 0)
                    self.assertEqual(ppf_state["pending"], [])
                    unsub = {"pending": ["news-msg"]}
                    app.deliver({"id": "dmit-news", "name": "News"}, threading.Event(), unsub, root/"s-news.json", 0, 0)
                    self.assertEqual(unsub["pending"], [])
                self.assertEqual(sent, [(b2["id"], "dmit-msg"), (b1["id"], "ns-msg"), (b2["id"], "ppf-msg")])

                # Fan-out to both bots when both subscribe to dmit
                app.api("bot_update", {"id": b1["id"], "scope": "selected", "sites": ["ns", "dmit"]}, sid)
                sent.clear()
                app.send_after_map.clear()
                fan = {"pending": ["fanout"]}
                with patch.object(app.c, "send", side_effect=lambda auth, msg: sent.append((auth["id"], msg))):
                    app.deliver({"id": "dmit", "name": "DMIT"}, threading.Event(), fan, root/"s-fan.json", 0, 0)
                self.assertEqual(fan["pending"], [])
                self.assertEqual(sent, [(b1["id"], "fanout"), (b2["id"], "fanout")])

    def test_healthz_quiet_hours_health_alert_and_history_api(self):
        tok = "111111:aaaaaaaaaaaaaaaaaaaaaaaa"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.multiple(
                app, root=root, ADMIN=root/"admin.json", BOT=root/"bot.json", CONFIG=root/"sites.json",
                sessions={}, pairing={}, send_after=0, send_after_map={}, site_health={},
                HEALTH_ALERT=True, events=app.collections.deque(maxlen=200),
            ):
                sid = app.api("login", {"first": True, "password": "v6-console-test-pass"}, "")["cookie"]
                with patch.object(app.c, "tg", return_value={"username": "alertbot"}), patch.object(app.c, "send"):
                    app.api("pair_direct", {"token": tok, "chat_id": "123", "label": "主机器人"}, sid)

                # GET /healthz returns 200 JSON without secrets
                server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
                threading.Thread(target=server.serve_forever, daemon=True).start()
                self.addCleanup(server.server_close)
                self.addCleanup(server.shutdown)
                conn = HTTPConnection(*server.server_address, timeout=5)
                conn.request("GET", "/healthz")
                resp = conn.getresponse()
                body = resp.read().decode("utf-8")
                conn.close()
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")
                self.assertEqual(resp.getheader("X-Frame-Options"), "DENY")
                data = json.loads(body)
                self.assertTrue(data["ok"])
                self.assertIn("quiet_active", data)
                self.assertEqual(data["bots_count"], 1)
                self.assertNotIn(tok, body)
                self.assertNotIn("chat_id", body)

                # HEAD /healthz and HEAD / return 200 with empty body and security headers
                for path in ("/healthz", "/"):
                    conn = HTTPConnection(*server.server_address, timeout=5)
                    conn.request("HEAD", path)
                    hresp = conn.getresponse()
                    hbody = hresp.read()
                    conn.close()
                    self.assertEqual(hresp.status, 200, path)
                    self.assertEqual(hbody, b"")
                    self.assertEqual(hresp.getheader("X-Content-Type-Options"), "nosniff")
                    self.assertEqual(hresp.getheader("X-Frame-Options"), "DENY")

                # snapshot() shows merchant_name for generic stockping sites
                sp_site = dict(id="vps", name="V.PS 补货", type="stockping", merchant="vps", mode="all", include=[], exclude=[])
                sp_row = dict(available=True, title="Frankfurt EPYC", merchant_name="V.PS", price="€15.95/月",
                              tags=["法兰克福"], specs="2C", traffic="500GB", link="https://vps.hosting", body="")
                sp_state = {"stock": {}, "pending": []}
                self.assertEqual(app.snapshot(sp_site, [sp_row], sp_state, True), 1)
                self.assertIn("V.PS 当前库存", sp_state["pending"][0])
                self.assertNotIn("STOCKPING", sp_state["pending"][0])

                # Quiet hours defer non-restock, allow restock by default, defer both when quiet_mute_restock=True
                ns_state = {"pending": ["ns-msg"]}
                dm_state = {"pending": ["dm-msg"]}
                with patch.object(app.w, "in_quiet_hours", return_value=True), \
                     patch.object(app.w, "QUIET_MUTE_RESTOCK", False), \
                     patch.object(app.c, "send") as snd:
                    app.deliver({"id": "ns", "name": "NS", "type": "nodeseek"}, threading.Event(), ns_state, root/"ns.json", 0, 0)
                    self.assertEqual(ns_state["pending"], ["ns-msg"])
                    self.assertEqual(snd.call_count, 0)
                    app.deliver({"id": "dmit", "name": "DMIT", "type": "dmit"}, threading.Event(), dm_state, root/"dm.json", 0, 0)
                    self.assertEqual(dm_state["pending"], [])
                    self.assertEqual(snd.call_count, 1)

                dm_state2 = {"pending": ["dm-msg-2"]}
                app.send_after_map.clear()
                with patch.object(app.w, "in_quiet_hours", return_value=True), \
                     patch.object(app.w, "QUIET_MUTE_RESTOCK", True), \
                     patch.object(app.c, "send") as snd:
                    app.deliver({"id": "dmit", "name": "DMIT", "type": "dmit"}, threading.Event(), dm_state2, root/"dm2.json", 0, 0)
                    self.assertEqual(dm_state2["pending"], ["dm-msg-2"])
                    self.assertEqual(snd.call_count, 0)

                # Health alerts trigger once at threshold=5 and send recovery once
                sent_alerts = []
                done = threading.Event()
                def capture(_, msg):
                    sent_alerts.append(msg)
                    if len(sent_alerts) >= 2:
                        done.set()
                site = {"id": "s1", "name": "测试站点"}
                with patch.object(app.c, "send", side_effect=capture):
                    for _ in range(6):
                        app.notify_health(site, True, "HTTP 502")
                    app.time.sleep(0.1)
                    self.assertEqual(len(sent_alerts), 1)
                    self.assertIn("异常告警", sent_alerts[0])
                    app.notify_health(site, False)
                    app.notify_health(site, False)
                    done.wait(timeout=2)
                self.assertEqual(len(sent_alerts), 2)
                self.assertIn("已恢复", sent_alerts[1])

                # History exposed in status and cleared by history_clear
                app.history.record(root, site, {"id": "1", "title": "Plan A", "price": "$5", "tags": []}, action="restock", notified=True, via="实时")
                st = app.api("status", {}, sid)
                self.assertEqual(len(st["restock_history"]), 1)
                self.assertEqual(st["restock_history"][0]["title"], "Plan A")
                app.api("history_clear", {}, sid)
                self.assertEqual(app.api("status", {}, sid)["restock_history"], [])


if __name__=="__main__":
    unittest.main()
