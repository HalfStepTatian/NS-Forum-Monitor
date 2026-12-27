import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from http.client import HTTPConnection
import console as app


class ConsoleTests(unittest.TestCase):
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
                self.assertEqual(len(rows),4)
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
                headers["Origin"]="https://example.org"
                call("status",403)


if __name__=="__main__":
    unittest.main()
