"""Local web console. Publish the Docker port on loopback only."""
import collections
import hashlib
import hmac
import json
import secrets
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import watch as w
import core as c

guard = threading.RLock()
outbox = threading.Lock()
sessions = {}
attempts = collections.deque()
events = collections.deque(maxlen=150)
stats = {}
running = {}
pairing = {}
send_after = 0
root = w.DATA
ADMIN = root / "admin.json"
CONFIG = root / "sites.json"
BOT = root / "bot.json"


def log(s, text):
    with guard:
        events.appendleft([w.now(), s["name"], text])
        stats[s["id"]] = [w.now(), text]
        print(w.now(), s["id"], text)


def configs():
    return c.load(CONFIG if CONFIG.exists() else Path("config/sites.json"))


def checked(s):
    if not isinstance(s, dict):
        raise c.Problem("站点格式不正确")
    w.sites([{**s, "enabled": True}])
    if type(s.get("enabled", True)) is not bool:
        raise c.Problem("启用状态无效")
    if s.get("encoding","utf-8") not in ("utf-8","gb18030","big5"):
        raise c.Problem("请选择支持的编码")
    return s


def fetch(s):
    rows = w.read_site(s, c.request(s["url"]))
    if not rows:
        raise c.Problem("没有条目，请检查地址和规则")
    return rows


def problem(exc):
    return str(exc) if isinstance(exc, c.Problem) else type(exc).__name__


def worker(s, stop):
    global send_after
    path = root / ("state-" + s["id"] + ".json")
    state = c.load(path) if path.exists() else {}
    poll = retry = errors = failures = 0
    while not stop.is_set():
        if time.monotonic() >= poll:
            delay = s["interval"]
            try:
                rows = fetch(s)
                if stop.is_set():
                    return
                if w.update(s, rows, state):
                    c.put(path, state)
                errors = 0
                log(s, f"读取 {len(rows)} 条 · 待发 {len(state['pending'])} 条")
            except Exception as exc:
                errors += 1
                delay = max(delay, getattr(exc,"retry",0), min(900,30*2**min(errors,5)))
                log(s, f"检查失败 · {problem(exc)} · {delay} 秒后重试")
            poll = time.monotonic() + delay
        if state.get("pending") and time.monotonic() >= retry:
            with outbox:
                if not stop.is_set() and time.monotonic() >= send_after:
                    try:
                        c.send(c.load(BOT), state["pending"][0])
                    except Exception as exc:
                        failures += 1
                        retry = time.monotonic() + min(900,10*2**min(failures,7))
                        send_after = time.monotonic() + getattr(exc,"retry",0) + 1.2
                        log(s, "推送失败 · " + problem(exc))
                    else:
                        failures = 0
                        send_after = time.monotonic() + 1.2
                        state["pending"].pop(0)
                        c.put(path, state)
                        log(s, "Telegram 已发送")
        stop.wait(1)


def safe_worker(site, stop):
    try:
        worker(site, stop)
    except Exception as exc:
        log(site, "任务异常 · " + problem(exc))
        stop.wait(60)


def scheduler():
    while True:
        with guard:
            desired = {s["id"]:s for s in w.sites(configs())} if BOT.exists() else {}
            for key, (old, stop, thread) in list(running.items()):
                if old != desired.get(key):
                    stop.set()
                if not thread.is_alive():
                    del running[key]
            for key, site in desired.items():
                if key not in running:
                    stop = threading.Event()
                    t = threading.Thread(target=safe_worker,args=(site,stop),daemon=True)
                    running[key] = (site,stop,t)
                    t.start()
        time.sleep(2)


def store_password(password):
    if not isinstance(password,str) or not 12 <= len(password) <= 200:
        raise c.Problem("密码请使用 12 到 200 个字符")
    salt = secrets.token_hex(16)
    c.put(ADMIN, {"salt":salt,"hash":derive(password,salt)})
    sessions.clear()


def derive(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 600000).hex()


def check(password):
    now = time.monotonic()
    while attempts and attempts[0] < now-60:
        attempts.popleft()
    if len(attempts) >= 6:
        raise c.Problem("尝试过多，请一分钟后再试")
    attempts.append(now)
    account = c.load(ADMIN)
    if not hmac.compare_digest(derive(password,account["salt"]),account["hash"]):
        raise c.Problem("密码错误")
    attempts.clear()


def api(action, data, sid):
    with guard:
        for key in list(sessions):
            if sessions[key] < time.time():
                del sessions[key]
        if action == "status":
            if sid not in sessions:
                return {"setup":not ADMIN.exists()}
            bot = c.load(BOT) if BOT.exists() else {}
            return dict(sites=configs(), bot=bot.get("name","已绑定" if bot else ""),
                        stats=stats.copy(), events=list(events), active=list(running))
        if action == "login":
            if ADMIN.exists():
                check(data["password"])
            elif data.get("first"):
                store_password(data["password"])
            else:
                raise c.Problem("请先设置密码")
            return new_session()
        if sid not in sessions:
            raise c.Problem("登录已过期，请刷新页面")
        if action == "logout":
            sessions.pop(sid,None)
            return {"cookie":""}
        if action == "password":
            check(data["old"])
            store_password(data["password"])
            return new_session()
        if action in ("save","remove"):
            rows = configs()
            old_id = data.get("id")
            old = next((s for s in rows if s["id"]==old_id),None)
            if old_id and not old:
                raise c.Problem("站点已更改，请刷新页面")
            if action == "remove":
                if not old:
                    raise c.Problem("站点不存在")
                rows.remove(old)
            else:
                s = dict(data["site"])
                same = old and all(s.get(k)==old.get(k) for k in ("url","type","path_prefix","start","end"))
                s["id"] = old_id if same else secrets.token_hex(8)
                checked(s)
                if old:
                    rows[rows.index(old)] = s
                else:
                    rows.append(s)
            w.sites(rows)
            c.put(CONFIG, rows)
            return {"message":"设置已保存，监控将自动更新"}
        if action == "confirm":
            if pairing.get("until",0) < time.time() or pairing.get("sid")!=sid:
                raise c.Problem("请重新发起绑定")
            pair = pairing.copy()
    if action == "preview":
        site = checked(dict(data["site"],id="preview",enabled=True))
        s = w.sites([site])[0]
        rows = fetch(s)
        hits = [p for p in rows if w.match(s,p)]
        return {"message":f"读取 {len(rows)} 条，匹配 {len(hits)} 条\n\n"+
                "\n\n".join(w.message(s,p) for p in hits[-3:])}
    if action == "pair":
        token = data["token"].strip()
        name = c.tg(token,"getMe")["username"]
        if c.tg(token,"getWebhookInfo").get("url"):
            raise c.Problem("已有 webhook，请使用专用机器人")
        code = secrets.token_hex(12)
        with guard:
            pairing.update(sid=sid,token=token,name=name,code=code,until=time.time()+300)
        return {"link":f"https://t.me/{name}?start={code}"}
    if action == "confirm":
        for update in reversed(c.tg(pair["token"],"getUpdates",timeout=0,limit=100)):
            msg = update.get("message",{})
            chat = msg.get("chat",{})
            if chat.get("type")=="private" and msg.get("text")=="/start "+pair["code"]:
                auth = dict(token=pair["token"],chat_id=chat["id"],name="@"+pair["name"])
                with guard:
                    if pair!=pairing or sid not in sessions:
                        raise c.Problem("绑定已失效")
                    c.send(auth,"✅ NS论坛监控 · Telegram 私聊绑定成功")
                    c.put(BOT,auth)
                    pairing.clear()
                return {"message":"绑定成功，已发送测试通知"}
        raise c.Problem("还没收到配对请求，请通过上面的链接打开机器人并点击开始")
    if action=="test" and BOT.exists():
        c.send(c.load(BOT),"✅ NS论坛监控 · 测试消息\n"+w.now()+" 北京时间")
        return {"message":"测试消息已发送"}
    raise c.Problem("请检查操作或先绑定 Telegram")


def new_session():
    key = secrets.token_urlsafe(32)
    sessions[key] = time.time()+43200
    return {"cookie":key}


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def reply(self, obj, status=200):
        self.send_response(status)
        if isinstance(obj,bytes):
            self.send_header("Content-Type","text/html; charset=utf-8")
            raw = obj
        else:
            if "cookie" in obj:
                key = obj.pop("cookie")
                self.send_header("Set-Cookie", f"ns={key}; Path=/; HttpOnly; SameSite=Strict; Max-Age={43200 if key else 0}")
            raw = json.dumps(obj,ensure_ascii=False).encode()
            self.send_header("Content-Type","application/json; charset=utf-8")
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Security-Policy","default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Length",str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path=="/":
            self.reply(Path("panel.html").read_bytes())
        else:
            self.reply({},404)

    def do_POST(self):
        try:
            host = self.headers.get("Host","")
            if (host not in ("127.0.0.1:8179","localhost:8179","[::1]:8179")
                or self.headers.get("Origin")!="http://"+host or self.headers.get("X-Panel")!="1"):
                return self.reply({"error":"请通过本机 127.0.0.1:8179 或 SSH 隧道访问"},403)
            size = int(self.headers.get("Content-Length",0))
            if not 0 < size <= 65536:
                return self.reply({},413)
            jar=SimpleCookie(self.headers.get("Cookie",""))
            result=api(self.path.lstrip("/"), json.loads(self.rfile.read(size)), jar["ns"].value if "ns" in jar else "")
        except Exception as exc:
            return self.reply({"error":problem(exc)},400)
        self.reply(result)


if __name__=="__main__":
    threading.Thread(target=scheduler,daemon=True).start()
    print("NS论坛监控 · 控制台 http://127.0.0.1:8179")
    ThreadingHTTPServer(("0.0.0.0",8179),Handler).serve_forever()
