"""Local web console. Publish the Docker port on loopback only."""
import collections
import hashlib
import hmac
import json
import secrets
import signal
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import watch as w
import stockping as sp
import core as c

guard = threading.RLock()
outbox = threading.Lock()
sessions = {}
attempts = collections.deque()
events = collections.deque(maxlen=200)
requests = set()
last_request = {}
stats = {}
latest = {}
streams = {}
running = {}
pairing = {}
send_after = 0
_panel_cache = (None, b"")
root = w.DATA
ADMIN = root / "admin.json"
CONFIG = root / "sites.json"
BOT = root / "bot.json"


def panel_bytes():
    global _panel_cache
    p = Path("panel.html")
    mtime = p.stat().st_mtime_ns
    if _panel_cache[0] != mtime:
        _panel_cache = (mtime, p.read_bytes())
    return _panel_cache[1]


def log(s, text, kind="检查", detail=""):
    now = w.dt.datetime.now(w.TZ).strftime("%Y-%m-%d %H:%M:%S")
    with guard:
        if len(events) >= events.maxlen:
            events.clear()
        events.appendleft([now, s["name"], kind, text, detail])
        if kind in ("检查","异常"):
            stats[s["id"]] = [now, text]


def snapshot(s, rows, state, manual):
    if not manual and state.get("initial_summary"):
        return 0
    live = [p for p in rows if p["available"] and w.match(s,p)]
    label = "手动查询" if manual else "首次启动"
    heading = f"🧭 探路者 · {s['type'].upper()} 当前库存\n{label} · 关注范围内有货 {len(live)} 款\n{w.now()} 北京时间 · 第三方数据，以官网为准"
    if s['type']=='ppf' and rows:
        heading=heading.replace('第三方数据，以官网为准',rows[0].get('source','PPF')+' · 以官网为准')
    chunks = [heading]
    for p in sorted(live, key=lambda p:p["title"]):
        line = f"\n\n{p['title']}  {p['price']}\n{' · '.join(p['tags'])}\n{p['specs']} · {p['traffic']}\n上游检查 {p.get('checked','未知')}\n{p['link']}"[:1500]
        if p.get('pid') and s['type']=='ppf':
            line=line.replace(p['title'],p['title']+f" · PID {p['pid']}",1)
        if len(chunks[-1])+len(line)>1900:
            chunks.append(heading)
        chunks[-1] += line
    state["pending"].extend(chunks)
    if len(state["pending"]) > w.MAX_PENDING:
        state["pending"] = state["pending"][-w.MAX_PENDING:]
    state["initial_summary"] = True
    return len(chunks)


def configs():
    rows=c.load(CONFIG if CONFIG.exists() else Path("config/sites.json"))
    for s in rows:
        if s.get('type')=='ppf':
            s['interval']=15
    return rows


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
    if s["type"] in ("dmit","ppf"):
        return sp.catalog(s)[0]
    rows = w.read_site(s, c.request(s["url"]))
    if not rows:
        raise c.Problem("没有条目，请检查地址和规则")
    return rows


def problem(exc):
    return str(exc) if isinstance(exc, c.Problem) else type(exc).__name__


def deliver(s,stop,state,path,retry,failures):
    global send_after
    if state.get("pending") and time.monotonic() >= retry:
        with outbox:
            if not stop.is_set() and time.monotonic() >= send_after:
                try:
                    msg = state["pending"][0]
                    c.send(c.load(BOT), msg)
                except Exception as exc:
                    if getattr(exc, "status", 0) == 400:
                        failures = 0
                        retry = 0
                        state["pending"].pop(0)
                        c.put(path, state)
                        log(s, "已跳过不可发送消息（HTTP 400），防止阻塞队列", "异常", msg)
                    else:
                        failures += 1
                        retry = time.monotonic() + min(900,10*2**min(failures,7))
                        send_after = time.monotonic() + getattr(exc,"retry",0) + 1.2
                        log(s, f"推送失败 · {problem(exc)} · 第 {failures} 次 · {int(max(retry,send_after)-time.monotonic())+1} 秒后重试","异常",msg)
                else:
                    failures = 0
                    send_after = time.monotonic() + 1.2
                    state["pending"].pop(0)
                    c.put(path, state)
                    log(s, f"Telegram 已发送 · 剩余 {len(state['pending'])} 条","发送",msg)
    return retry,failures


def stock_worker(s,stop,path,state):
    key=s['id']
    ppf=s['type']=='ppf'
    if ppf and sp.migrate_ppf(state):
        c.put(path,state)
    feed=sp.Feed(s,stop,state.get('seq'))
    state.setdefault('pending',[])
    feed.info['last_event']=state.get('last_event','')
    threading.Thread(target=feed.listen,daemon=True).start()
    poll=retry=failures=0
    deadline=time.monotonic()+8
    ready=ppf
    def report():
        info=feed.info.copy()
        info.update(pending=len(state['pending']),plans=len(feed.rows))
        with guard:
            streams[key]=info
        # Volatile, container-local diagnostics for deployment checks. No message bodies.
        try:
            if Path('/dev/shm').is_dir():
                c.put(Path('/dev/shm')/('pf-'+key+'.json'),info)
        except OSError:
            pass
    def publish():
        rows=[dict(p,reason=w.reason(s,p)[:100]) for p in feed.rows.values()]
        with guard:
            latest[key]=rows
        report()
    report()
    try:
        while not stop.is_set():
            if not feed.busy and (ready or time.monotonic()>=deadline):
                with guard:
                    manual=key in requests
                    requests.discard(key)
                if manual or time.monotonic()>=poll:
                    feed.poll(manual)
            try:
                item=feed.queue.get(timeout=.4)
            except sp.queue.Empty:
                item=None
            if stop.is_set():
                return
            if item:
                kind=item[0]
                now=w.dt.datetime.now(w.TZ).strftime('%Y-%m-%d %H:%M:%S')
                if kind=='base':
                    state['seq']=item[1]
                    c.put(path,state)
                    feed.info['cursor']=item[1]
                    log(s,f"StockPing 从事件 #{item[1]} 开始订阅","库存")
                elif kind=='mode':
                    feed.info['status']=item[1]
                    if item[1]=='等待心跳':
                        ready=True
                elif kind=='offline':
                    ready=True
                    feed.info['reconnects']+=1
                    feed.info['status']='重连中'
                    log(s,f"SSE 断线 · {item[1]} · {item[2]} 秒后重连并补漏","异常")
                    if feed.info['reconnects']==1:
                        poll=0
                elif kind in ('heartbeat','event'):
                    if kind=='heartbeat' or not item[2]:
                        if feed.info['status']!='已连接':
                            log(s,"StockPing SSE 已连接 · 自动断线续传","库存")
                        feed.info.update(status='已连接',heartbeat=now)
                    if kind=='event':
                        e=item[1]
                        result=feed.apply_event(state,e,item[2])
                        if result or ppf:
                            c.put(path,state)
                        if result:
                            p,sent=result
                            via='补漏' if item[2] else '实时'
                            action='补货' if p['available'] else '售罄'
                            note='已入队' if sent else (w.reason(s,p) or ('已知有货' if p['available'] else '仅更新状态'))
                            log(s,f"{via} #{e['seq']} · {action} · {p['title']} · {note}","库存",p['event_time']+' 北京时间')
                            publish()
                elif kind=='failed':
                    feed.busy=False
                    poll=time.monotonic()+min(60,s['interval'])
                    if ppf:
                        feed.backup=True
                        feed.info['source']='StockPing SSE 备用'
                        feed.rows={k:dict(v,stale=True) for k,v in feed.rows.items()}
                        publish()
                    feed.info['warning']=item[1]
                    log(s,('手动查询' if item[2] else '库存校准')+'失败 · '+item[1],"异常")
                elif kind=='catalog':
                    feed.busy=False
                    (_, (rows,source,warning),manual,revision)=item
                    poll=time.monotonic()+s['interval']
                    if ppf:
                        poll=min(poll,sp.ppf_source.next_poll)
                    valid,changed=feed.merge(state,rows,revision)
                    count=snapshot(s,valid,state,manual)
                    if changed or count:
                        c.put(path,state)
                    feed.info.update(source=source,warning=warning,checked=now)
                    live=[p for p in valid if p['available']]
                    detail='\n'.join(p['title']+' · '+p['price']+' · '+p['source']+' · '+p['checked'] for p in live)
                    if count:
                        log(s,('手动' if manual else '首次')+f'库存汇总已入队 · {count} 条','库存',detail)
                    log(s,f"{source} · {len(rows)} 款 · 有货 {len(live)} · 关注且有货 {sum(w.match(s,p) for p in live)} · 待发 {len(state['pending'])} 条"+(' · '+warning if warning else ''),'检查',detail)
                    publish()
                report()
            n=len(state['pending'])
            retry,failures=deliver(s,stop,state,path,retry,failures)
            if len(state['pending'])!=n:
                report()
    finally:
        feed.close()




def worker(s, stop):
    path = root / ("state-" + s["id"] + ".json")
    state = c.load(path) if path.exists() else {}
    if s["type"] in ("dmit","ppf"):
        return stock_worker(s,stop,path,state)
    poll = retry = errors = failures = 0
    while not stop.is_set():
        with guard:
            manual = s["id"] in requests
            requests.discard(s["id"])
        if manual or time.monotonic() >= poll:
            started = time.monotonic()
            delay = s["interval"]
            try:
                rows = fetch(s)
                if stop.is_set():
                    return
                if w.update(s,rows,state):
                    c.put(path, state)
                if s["type"] == "nodeseek":
                    with guard:
                        latest[s["id"]] = [dict(title=p["title"][:240], link=p["link"],
                            category=p["category"][:60], author=p["author"][:60], date=p["date"],
                            reason=w.reason(s,p)[:100]) for p in reversed(rows[-50:])]
                detail = f"读取 {len(rows)} 条 · 匹配 {sum(w.match(s,p) for p in rows)} 条"
                more = "\n".join(("排除 · "+w.reason(s,p) if w.reason(s,p) else "匹配")+
                                 " · "+p["title"][:240] for p in rows[:50]) if s["type"]=="nodeseek" else ""
                errors = 0
                log(s, f"{detail} · 待发 {len(state['pending'])} 条 · {time.monotonic()-started:.2f} 秒 · 间隔 {delay} 秒","检查",more)
            except Exception as exc:
                errors += 1
                delay = max(delay, getattr(exc,"retry",0), min(900,30*2**min(errors,5)))
                log(s, ("手动库存查询失败 · " if manual else "检查失败 · ")+f"{problem(exc)} · 连续 {errors} 次 · {delay} 秒后重试","异常")
            poll = time.monotonic() + delay
        retry,failures=deliver(s,stop,state,path,retry,failures)
        stop.wait(1)


def safe_worker(site, stop):
    try:
        worker(site, stop)
    except Exception as exc:
        log(site, "任务异常 · " + problem(exc),"异常")
        stop.wait(10)
    finally:
        stop.set()


def scheduler():
    while True:
        try:
            with guard:
                desired = {s["id"]:s for s in w.sites(configs())} if BOT.exists() else {}
                for key, (old, stop, thread) in list(running.items()):
                    if old != desired.get(key):
                        stop.set()
                    if not thread.is_alive():
                        del running[key]
                        latest.pop(key, None)
                        streams.pop(key,None)
                        requests.discard(key)
                for key, site in desired.items():
                    if key not in running:
                        stop = threading.Event()
                        t = threading.Thread(target=safe_worker,args=(site,stop),daemon=True)
                        running[key] = (site,stop,t)
                        t.start()
        except Exception as exc:
            log(dict(id="system", name="系统调度"), "调度异常 · " + problem(exc), "异常")
            time.sleep(5)
            continue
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
                        streams=streams.copy(), latest=latest.copy(), stats=stats.copy(), events=list(events), active=list(running))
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
        if action == "snapshot":
            key = data.get("id")
            task = running.get(key)
            if not BOT.exists() or not task or task[1].is_set() or task[0]["type"] not in ("ppf","dmit"):
                raise c.Problem("请先绑定 Telegram 并启动该库存监控")
            now = time.monotonic()
            if key in requests or now-last_request.get(key,-60)<30:
                raise c.Problem("已提交，请间隔 30 秒再试")
            requests.add(key)
            last_request[key] = now
            log(task[0],"已请求重新抓取并推送关注范围内的当前库存","库存")
            return {"message":"已提交库存查询，发送结果请查看运行日志"}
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
                same = old and (s.get("type")==old.get("type") in ("ppf","dmit","nodeseek") or all(s.get(k)==old.get(k) for k in ("url","type","path_prefix","start","end")))
                s["id"] = old_id if same else secrets.token_hex(8)
                checked(s)
                if old:
                    rows[rows.index(old)] = s
                else:
                    rows.append(s)
            w.sites(rows)
            c.put(CONFIG, rows)
            if action == "remove" or (old and s["id"] != old_id):
                try:
                    (root / ("state-" + old_id + ".json")).unlink(missing_ok=True)
                except OSError:
                    pass
            log(old if action=="remove" else s,"已移除站点" if action=="remove" else "已保存监控规则","设置")
            return {"message":"设置已保存，监控将自动更新"}
        if action == "dmit_diagnose":
            now = time.monotonic()
            if now - last_request.get("_dmit_diag", -60) < 30:
                raise c.Problem("请间隔 30 秒再重新检测数据源")
            last_request["_dmit_diag"] = now
        if action == "confirm":
            if pairing.get("until",0) < time.time() or pairing.get("sid")!=sid:
                raise c.Problem("请重新发起绑定")
            pair = pairing.copy()
    if action == "dmit_diagnose":
        checks = sp.dmit_diagnose()
        lines = [f"{'✅' if x['ok'] else '⚠️'} {x['name']}（{x['ms']} ms）：{x['detail']}" for x in checks]
        return {"checks": checks, "message": "\n".join(lines)}
    if action == "preview":
        site = checked(dict(data["site"],id="preview",enabled=True))
        s = w.sites([site])[0]
        rows = fetch(s)
        hits = [p for p in rows if w.match(s,p)]
        if s["type"] in ("dmit","ppf"):
            live = [p for p in hits if p["available"] and not p.get("stale")]
            return {"message": f"共 {len(rows)} 个套餐，关注 {len(hits)} 个，显示有货 {len(live)} 个。预览不推送。\n" +
                    "\n".join(("排除 · "+w.reason(s,p) if w.reason(s,p) else "关注") +
                        " · " + p["title"] + " · " + " / ".join(p["tags"])
                        for p in sorted(rows,key=lambda p:(not w.match(s,p),p["title"])))}
        why = collections.Counter(r for p in rows if (r := w.reason(s,p)))
        details = " · ".join(f"{r} {n} 条" for r,n in why.most_common(6))
        return {"message":f"读取 {len(rows)} 条，匹配 {len(hits)} 条\n{details}\n"+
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
                    c.send(auth,"✅ 探路者 · Telegram 私聊绑定成功")
                    c.put(BOT,auth)
                    pairing.clear()
                return {"message":"绑定成功，已发送测试通知"}
        raise c.Problem("还没收到配对请求，请通过上面的链接打开机器人并点击开始")
    if action=="test" and BOT.exists():
        test_site = dict(id="telegram",name="Telegram")
        try:
            c.send(c.load(BOT),"✅ 探路者 · 测试消息\n"+w.now()+" 北京时间")
        except Exception as exc:
            log(test_site,"测试失败 · "+problem(exc),"异常")
            raise
        log(test_site,"测试消息已发送","发送")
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
        self.connection.settimeout(15)
        if self.path=="/":
            self.reply(panel_bytes())
        else:
            self.reply({},404)

    def do_POST(self):
        try:
            size = int(self.headers.get("Content-Length",0))
            if not 0 < size <= 65536:
                return self.reply({},413)
            self.connection.settimeout(15)
            payload = self.rfile.read(size)
            host = self.headers.get("Host","")
            if (host not in ("127.0.0.1:8179","localhost:8179","[::1]:8179")
                or self.headers.get("Origin")!="http://"+host or self.headers.get("X-Panel")!="1"):
                return self.reply({"error":"请通过本机 127.0.0.1:8179 或 SSH 隧道访问"},403)
            jar=SimpleCookie(self.headers.get("Cookie",""))
            result=api(self.path.lstrip("/"), json.loads(payload), jar["ns"].value if "ns" in jar else "")
        except Exception as exc:
            return self.reply({"error":problem(exc)},400)
        self.reply(result)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


if __name__=="__main__":
    server = Server(("0.0.0.0",8179),Handler)
    def _shutdown(signum, frame):
        with guard:
            for _, stop, _ in running.values():
                stop.set()
        threading.Thread(target=server.shutdown, daemon=True).start()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, _shutdown)
    threading.Thread(target=scheduler,daemon=True).start()
    print("探路者 · 控制台 http://127.0.0.1:8179")
    server.serve_forever()
