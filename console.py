"""Local web console. Publish the Docker port on loopback only."""
import collections
import hashlib
import hmac
import json
import os
import re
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
import settings
import bots
import history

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
send_after_map = {}
STARTED_AT = time.time()
HEALTH_ALERT = True
HEALTH_THRESHOLD = 5
site_health = {}
SESSION_TTL = 43200
SEND_INTERVAL = 1.2
PANEL_REFRESH = 10
PORT = settings.server_port()
_panel_cache = (None, b"")
root = w.DATA
ADMIN = root / "admin.json"
CONFIG = root / "sites.json"
BOT = root / "bot.json"


def apply_runtime():
    global SESSION_TTL, SEND_INTERVAL, PANEL_REFRESH, HEALTH_ALERT, events
    vals, meta = settings.resolve(root)
    with guard:
        w.TZ = w.dt.timezone(w.dt.timedelta(hours=vals["tz_offset"]))
        w.MAX_PENDING = vals["max_pending"]
        w.ALLOW_PRIVATE_URLS = vals["allow_private_urls"]
        c.DEFAULT_TIMEOUT = vals["http_timeout"]
        c.SEND_INTERVAL = vals["send_interval"]
        c.RSS = vals["nodeseek_rss"]
        sp.BASE = vals["dmit_stockping_base"]
        sp.BACKUP = vals["dmit_backup_url"]
        sp.DMIT_NEWS_RSS = vals["dmit_news_rss"]
        sp.PPF_URL = vals["ppf_official_url"]
        w.DMIT_BACKUP_URL = vals["dmit_backup_url"]
        w.PPF = vals["dmit_stockping_base"] + "products?merchant=ppf"
        SESSION_TTL = vals["session_ttl"]
        SEND_INTERVAL = vals["send_interval"]
        PANEL_REFRESH = vals["panel_refresh"]
        w.NOTIFY_STYLE = vals["notify_style"]
        w.NOTIFY_SOLDOUT = vals["notify_soldout"]
        w.RESTOCK_COOLDOWN = vals["restock_cooldown"]
        w.QUIET_HOURS = vals["quiet_hours"]
        w.QUIET_MUTE_RESTOCK = vals["quiet_mute_restock"]
        HEALTH_ALERT = vals["health_alert"]
        if events.maxlen != vals["log_limit"]:
            events = collections.deque(events, maxlen=vals["log_limit"])
    return vals, meta


def bootstrap():
    root.mkdir(parents=True, exist_ok=True)
    apply_runtime()
    env_pwd = os.environ.get("PF_ADMIN_PASSWORD", "")
    if env_pwd and not ADMIN.exists():
        store_password(env_pwd)
    bots.bootstrap_env(root, legacy_path=BOT)
    env_sites = os.environ.get("PF_SITES_JSON", "").strip()
    if env_sites and not CONFIG.exists():
        rows = json.loads(env_sites)
        if not isinstance(rows, list):
            raise c.Problem("PF_SITES_JSON 应为 JSON 数组")
        for s in rows:
            checked(s)
        w.sites(rows)
        c.put(CONFIG, rows)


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
    merchant_label = (
        ((rows[0].get("merchant_name") if rows else "") or s.get("merchant") or s["type"].upper())
        if s["type"] == "stockping"
        else s["type"].upper()
    )
    heading = f"🧭 探路者 · {merchant_label} 当前库存\n{label} · 关注范围内有货 {len(live)} 款\n{w.now()} 北京时间 · 第三方数据，以官网为准"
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
    from_file = CONFIG.exists()
    rows=c.load(CONFIG if from_file else Path("config/sites.json"))
    interval_envs = {"dmit": "PF_DMIT_INTERVAL", "ns": "PF_NS_INTERVAL", "dmit-news": "PF_DMIT_NEWS_INTERVAL"}
    for s in rows:
        if s.get('type')=='ppf':
            s['interval']=15
        elif not from_file and s.get('id') in interval_envs:
            raw = os.environ.get(interval_envs[s['id']], '').strip()
            if raw.isdigit():
                lo = 60 if s.get('type') == 'dmit' else 30
                val = int(raw)
                if lo <= val <= 86400:
                    s['interval'] = val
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
    if s["type"] in w.STOCK_TYPES:
        return sp.catalog(s)[0]
    rows = w.read_site(s, c.request(s["url"]))
    if not rows:
        raise c.Problem("没有条目，请检查地址和规则")
    return rows


def problem(exc):
    return str(exc) if isinstance(exc, c.Problem) else type(exc).__name__


def notify_health(site, failed, detail=""):
    sid = site["id"]
    send_msg = None
    log_text = ""
    log_kind = "异常"
    with guard:
        st = site_health.setdefault(sid, {"errors": 0, "alerted": False})
        if failed:
            st["errors"] += 1
            if st["errors"] == HEALTH_THRESHOLD and not st["alerted"] and HEALTH_ALERT and bots.has_any(root, legacy_path=BOT):
                st["alerted"] = True
                log_text = f"连续失败 {st['errors']} 次，已发送异常告警"
                send_msg = (
                    f"⚠️ 探路者 · 站点异常告警\n"
                    f"站点：{site['name']}\n"
                    f"连续失败：{st['errors']} 次\n"
                    f"原因：{detail or '未知错误'}\n"
                    f"时间：{w.now()} 北京时间"
                )
        else:
            was_alerted = st["alerted"]
            st["errors"] = 0
            st["alerted"] = False
            if was_alerted and HEALTH_ALERT and bots.has_any(root, legacy_path=BOT):
                log_kind = "发送"
                log_text = "站点已恢复正常，已发送恢复通知"
                send_msg = (
                    f"✅ 探路者 · 站点已恢复\n"
                    f"站点：{site['name']}\n"
                    f"状态：读取已恢复正常\n"
                    f"时间：{w.now()} 北京时间"
                )
    if send_msg:
        log(site, log_text, log_kind, detail)
        def _send():
            try:
                target = bots.resolve_bot(root, "", legacy_path=BOT)
                c.send(target, send_msg)
            except Exception as exc:
                log(site, "健康告警推送失败 · " + problem(exc), "异常")
        threading.Thread(target=_send, daemon=True).start()


def health_payload():
    with guard:
        stream_summary = {
            k: {
                "status": v.get("status", ""),
                "source": v.get("source", ""),
                "pending": int(v.get("pending") or 0),
                "plans": int(v.get("plans") or 0),
                "reconnects": int(v.get("reconnects") or 0),
                "heartbeat": v.get("heartbeat", ""),
            }
            for k, v in streams.items()
        }
        active_count = len(running)
    try:
        total_sites = len(configs())
    except Exception:
        total_sites = 0
    try:
        bots_count = len(bots.load_store(root, legacy_path=BOT)["items"])
    except Exception:
        bots_count = 0
    return {
        "ok": True,
        "uptime_s": int(max(0, time.time() - STARTED_AT)),
        "active_sites": active_count,
        "total_sites": total_sites,
        "bots_count": bots_count,
        "quiet_active": w.in_quiet_hours(),
        "streams": stream_summary,
    }


def deliver(s,stop,state,path,retry,failures):
    global send_after
    if state.get("pending") and w.in_quiet_hours() and (s.get("type") not in w.STOCK_TYPES or w.QUIET_MUTE_RESTOCK):
        return retry, failures
    if state.get("pending") and time.monotonic() >= retry:
        head = state["pending"][0]
        if isinstance(head, dict):
            msg = str(head.get("text") or "")
            rem_ids = list(head.get("targets") or [])
            store_items = {b["id"]: b for b in bots.load_store(root, legacy_path=BOT)["items"]}
            targets = [store_items[bid] for bid in rem_ids if bid in store_items]
        else:
            msg = str(head)
            targets = bots.resolve_targets(root, s, legacy_path=BOT)
        if not targets:
            state["pending"].pop(0)
            c.put(path, state)
            log(s, "当前无机器人订阅该站点，已跳过推送", "库存", msg)
            return 0, 0
        rem_ids = [b["id"] for b in targets]
        with outbox:
            if stop.is_set():
                return retry, failures
            sent_any = False
            for idx, auth in enumerate(list(targets)):
                bid = auth["id"]
                next_at = max(send_after, send_after_map.get(bid, 0))
                if time.monotonic() < next_at:
                    continue
                try:
                    c.send(auth, msg)
                except Exception as exc:
                    if getattr(exc, "status", 0) == 400:
                        rem_ids = [x for x in rem_ids if x != bid]
                        failures = 0
                        retry = 0
                        sent_any = True
                        log(s, f"已跳过不可发送消息（HTTP 400 · {auth['label']}），防止阻塞队列", "异常", msg)
                    else:
                        failures += 1
                        retry = time.monotonic() + min(900,10*2**min(failures,7))
                        send_after_map[bid] = time.monotonic() + getattr(exc,"retry",0) + SEND_INTERVAL
                        log(s, f"推送失败 [{auth['label']}] · {problem(exc)} · 第 {failures} 次 · {int(max(retry,send_after_map[bid])-time.monotonic())+1} 秒后重试","异常",msg)
                else:
                    failures = 0
                    send_after_map[bid] = time.monotonic() + SEND_INTERVAL
                    rem_ids = [x for x in rem_ids if x != bid]
                    sent_any = True
                    log(s, f"Telegram [{auth['label']}] 已发送 · 剩余队列 {len(state['pending']) - (0 if rem_ids else 1)} 条","发送",msg)
            if sent_any:
                if rem_ids:
                    state["pending"][0] = {"text": msg, "targets": rem_ids}
                else:
                    state["pending"].pop(0)
                c.put(path, state)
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
                            if sent:
                                note='已入队'
                            elif p['available']:
                                note=w.reason(s,p) or ('冷却期内跳过' if w.RESTOCK_COOLDOWN > 0 else '已知有货')
                            else:
                                note=(w.reason(s,p) or ('售罄通知未开启' if not w.soldout_enabled(s) else ('冷却期内跳过' if w.RESTOCK_COOLDOWN > 0 else '仅更新状态')))
                            history.record(
                                root, s, p,
                                action='restock' if p['available'] else 'soldout',
                                notified=sent, via=via,
                                reason='' if sent else note,
                            )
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
                    notify_health(s, True, item[1])
                    log(s,('手动查询' if item[2] else '库存校准')+'失败 · '+item[1],"异常")
                elif kind=='catalog':
                    feed.busy=False
                    (_, (rows,source,warning),manual,revision)=item
                    poll=time.monotonic()+s['interval']
                    if ppf:
                        poll=min(poll,sp.ppf_source.next_poll)
                    had_stock='stock' in state
                    prev_stock=dict(state.get('stock',{}))
                    merge_ts=time.time()
                    valid,changed=feed.merge(state,rows,revision)
                    if had_stock:
                        cooldowns=state.get('cooldown',{})
                        for p in valid:
                            pid=p['id']
                            if prev_stock.get(pid)==p['available']:
                                continue
                            if p['available']:
                                matched=w.match(s,p)
                                cooled=w.RESTOCK_COOLDOWN<=0 or float(cooldowns.get(pid,0))>=merge_ts
                                sent=matched and cooled
                                reason_txt='' if sent else (w.reason(s,p) or '冷却期内跳过')
                                history.record(root,s,p,action='restock',notified=sent,via='快照校准',reason=reason_txt)
                            else:
                                was_avail=prev_stock.get(pid) is True
                                matched=w.match(s,p)
                                enabled=w.soldout_enabled(s)
                                cooled=w.RESTOCK_COOLDOWN<=0 or float(cooldowns.get('soldout:'+pid,0))>=merge_ts
                                sent=was_avail and enabled and matched and cooled
                                reason_txt='' if sent else (w.reason(s,p) or ('售罄通知未开启' if not enabled else ('冷却期内跳过' if was_avail else '仅更新状态')))
                                history.record(root,s,p,action='soldout',notified=sent,via='快照校准',reason=reason_txt)
                    notify_health(s, False)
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
    if s["type"] in w.STOCK_TYPES:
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
                notify_health(s, False)
                log(s, f"{detail} · 待发 {len(state['pending'])} 条 · {time.monotonic()-started:.2f} 秒 · 间隔 {delay} 秒","检查",more)
            except Exception as exc:
                errors += 1
                delay = max(delay, getattr(exc,"retry",0), min(900,30*2**min(errors,5)))
                notify_health(s, True, problem(exc))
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
                desired = {s["id"]:s for s in w.sites(configs())} if bots.has_any(root, legacy_path=BOT) else {}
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
            bot_list = bots.public_list(root, legacy_path=BOT)
            primary = next((b for b in bot_list if b["is_default"]), bot_list[0] if bot_list else None)
            vals, meta = settings.resolve(root)
            bot_info = {
                "bound": bool(primary),
                "name": primary["name"] if primary else "",
                "chat_id": primary["chat_id"] if primary else "",
                "from_env": bool(primary["from_env"]) if primary else False,
            }
            return dict(sites=configs(), bot=bot_info["name"], bot_info=bot_info, bots=bot_list,
                        boards=[{"slug": b["slug"], "name": b["name"]} for b in w.NODESEEK_BOARDS],
                        popular_merchants=sp.POPULAR_MERCHANTS,
                        settings=vals, settings_meta=meta, env_override=settings.env_override(),
                        env_snippet=settings.compose_env_snippet(vals),
                        quiet_active=w.in_quiet_hours(),
                        restock_history=history.load(root)[:150],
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
            if not bots.has_any(root, legacy_path=BOT) or not task or task[1].is_set() or task[0]["type"] not in w.STOCK_TYPES:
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
        if action == "settings_save":
            vals, meta = settings.save_web(root, data.get("settings") or {})
            apply_runtime()
            log(dict(id="system", name="系统设置"), "已保存系统配置并热生效", "设置")
            return {"message": "系统设置已保存并立即生效", "settings": vals, "settings_meta": meta}
        if action == "settings_reset":
            vals, meta = settings.reset_web(root)
            apply_runtime()
            log(dict(id="system", name="系统设置"), "已恢复为环境变量 / 默认配置", "设置")
            return {"message": "已恢复为环境变量 / 默认值", "settings": vals, "settings_meta": meta}
        if action == "history_clear":
            history.clear(root)
            log(dict(id="system", name="补货历史"), "已清空补货历史记录", "设置")
            return {"message": "补货历史已清空"}
        if action == "bot_update":
            updated = bots.update_meta(
                root,
                str(data.get("id") or ""),
                label=data.get("label") if "label" in data else None,
                set_default=bool(data.get("set_default")),
                scope=data.get("scope") if "scope" in data else None,
                sites=data.get("sites") if "sites" in data else None,
                legacy_path=BOT,
            )
            note = "（设为默认）" if data.get("set_default") else ""
            if "scope" in data or "sites" in data:
                note += "（订阅已更新）"
            log(dict(id="telegram", name="Telegram"), f"已更新机器人「{updated['label']}」{note}", "设置")
            return {"message": f"已更新机器人「{updated['label']}」{note}", "bot": updated}
        if action == "bot_remove":
            bid = str(data.get("id") or "")
            remaining = bots.remove(root, bid, legacy_path=BOT)
            rows = configs()
            changed = False
            for row in rows:
                if row.get("bot_id") == bid:
                    row["bot_id"] = ""
                    changed = True
            if changed:
                w.sites(rows)
                c.put(CONFIG, rows)
            log(dict(id="telegram", name="Telegram"), f"已移除机器人（ID: {bid}）", "设置")
            return {"message": "已移除机器人" + ("，原关联站点已回退至默认机器人" if changed else ""), "bots": remaining}
        if action == "sites_import":
            rows = data.get("sites")
            if not isinstance(rows, list) or not rows:
                raise c.Problem("请提供有效的站点 JSON 数组")
            cleaned = []
            for item in rows:
                s = dict(item)
                if not s.get("id"):
                    s["id"] = secrets.token_hex(8)
                cleaned.append(checked(s))
            w.sites(cleaned)
            old_ids = {x["id"] for x in configs()}
            new_ids = {x["id"] for x in cleaned}
            c.put(CONFIG, cleaned)
            for oid in old_ids - new_ids:
                site_health.pop(oid, None)
                try:
                    (root / ("state-" + oid + ".json")).unlink(missing_ok=True)
                except OSError:
                    pass
            log(dict(id="system", name="站点配置"), f"已导入 {len(cleaned)} 个站点配置", "设置")
            return {"message": f"已导入 {len(cleaned)} 个站点，监控将自动更新"}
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
                same = old and (
                    (s.get("type") == old.get("type") in ("ppf", "dmit", "nodeseek"))
                    or (s.get("type") == old.get("type") == "stockping" and s.get("merchant") == old.get("merchant"))
                    or all(s.get(k) == old.get(k) for k in ("url", "type", "path_prefix", "start", "end"))
                )
                s["id"] = old_id if same else secrets.token_hex(8)
                checked(s)
                if old:
                    rows[rows.index(old)] = s
                else:
                    rows.append(s)
            w.sites(rows)
            c.put(CONFIG, rows)
            if action == "remove" or (old and s["id"] != old_id):
                site_health.pop(old_id, None)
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
    if action == "merchants":
        return {"merchants": sp.merchants()}
    if action == "dmit_diagnose":
        checks = sp.dmit_diagnose()
        lines = [f"{'✅' if x['ok'] else '⚠️'} {x['name']}（{x['ms']} ms）：{x['detail']}" for x in checks]
        return {"checks": checks, "message": "\n".join(lines)}
    if action == "preview":
        site = checked(dict(data["site"],id="preview",enabled=True))
        s = w.sites([site])[0]
        rows = fetch(s)
        hits = [p for p in rows if w.match(s,p)]
        if s["type"] in w.STOCK_TYPES:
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
        token = str(data.get("token") or "").strip()
        name = c.tg(token,"getMe")["username"]
        if c.tg(token,"getWebhookInfo").get("url"):
            raise c.Problem("已有 webhook，请使用专用机器人")
        code = secrets.token_hex(12)
        with guard:
            pairing.update(
                sid=sid,
                token=token,
                name=name,
                code=code,
                label=str(data.get("label") or "").strip()[:40],
                bot_id=str(data.get("bot_id") or "").strip(),
                set_default=bool(data.get("set_default")),
                scope=data.get("scope", "all"),
                sites=data.get("sites") if isinstance(data.get("sites"), list) else [],
                until=time.time()+300,
            )
        return {"link":f"https://t.me/{name}?start={code}"}
    if action == "pair_direct":
        token = str(data.get("token") or "").strip()
        raw_chat = str(data.get("chat_id") or "").strip()
        if not re.fullmatch(r"-?[0-9]+", raw_chat):
            raise c.Problem("Chat ID 应为整数（群组或频道可带负号）")
        chat_id = int(raw_chat)
        label = str(data.get("label") or "").strip()[:40]
        bot_id = str(data.get("bot_id") or "").strip()
        set_default = bool(data.get("set_default"))
        scope = data.get("scope", "all")
        sites = data.get("sites") if isinstance(data.get("sites"), list) else []
        bots._norm_scope(scope)
        bots._norm_sites(sites)
        name = c.tg(token, "getMe")["username"]
        auth = dict(token=token, chat_id=chat_id, name="@" + name, from_env=False)
        c.send(auth, f"✅ 探路者 · Telegram 绑定成功{('（' + label + '）') if label else '（直填模式）'}")
        with guard:
            if sid not in sessions:
                raise c.Problem("登录已过期，请刷新页面")
            saved = bots.upsert(
                root,
                bot_id=bot_id,
                label=label,
                name="@" + name,
                token=token,
                chat_id=chat_id,
                from_env=False,
                set_default=set_default,
                scope=scope,
                sites=sites,
                legacy_path=BOT,
            )
            pairing.clear()
        log(dict(id="telegram", name="Telegram"), f"已添加机器人「{saved['label']}」({saved['name']})", "设置")
        return {"message": f"已绑定「{saved['label']}」并发送测试通知", "bot": saved}
    if action == "confirm":
        for update in reversed(c.tg(pair["token"],"getUpdates",timeout=0,limit=100)):
            msg = update.get("message",{})
            chat = msg.get("chat",{})
            if chat.get("type")=="private" and msg.get("text")=="/start "+pair["code"]:
                auth = dict(token=pair["token"],chat_id=chat["id"],name="@"+pair["name"])
                with guard:
                    if pair!=pairing or sid not in sessions:
                        raise c.Problem("绑定已失效")
                    c.send(auth,f"✅ 探路者 · Telegram 私聊绑定成功{('（' + pair['label'] + '）') if pair.get('label') else ''}")
                    saved = bots.upsert(
                        root,
                        bot_id=pair.get("bot_id", ""),
                        label=pair.get("label", ""),
                        name="@"+pair["name"],
                        token=pair["token"],
                        chat_id=chat["id"],
                        from_env=False,
                        set_default=bool(pair.get("set_default")),
                        scope=pair.get("scope", "all"),
                        sites=pair.get("sites", []),
                        legacy_path=BOT,
                    )
                    pairing.clear()
                log(dict(id="telegram", name="Telegram"), f"已通过私聊配对绑定「{saved['label']}」({saved['name']})", "设置")
                return {"message":f"绑定成功「{saved['label']}」，已发送测试通知", "bot": saved}
        raise c.Problem("还没收到配对请求，请通过上面的链接打开机器人并点击开始")
    if action=="test" and bots.has_any(root, legacy_path=BOT):
        target = bots.resolve_bot(root, str(data.get("id") or ""), legacy_path=BOT)
        test_site = dict(id="telegram",name="Telegram")
        try:
            c.send(target, f"✅ 探路者 · 测试消息 [{target['label']}]\n" + w.now() + " 北京时间")
        except Exception as exc:
            log(test_site, f"测试失败 [{target['label']}] · " + problem(exc), "异常")
            raise
        log(test_site, f"测试消息已发送 [{target['label']}]", "发送")
        return {"message": f"已通过「{target['label']}」发送测试消息"}
    raise c.Problem("请检查操作或先绑定 Telegram")


def new_session():
    key = secrets.token_urlsafe(32)
    sessions[key] = time.time()+SESSION_TTL
    return {"cookie":key}


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def reply(self, obj, status=200, head_only=False):
        self.send_response(status)
        if isinstance(obj,bytes):
            self.send_header("Content-Type","text/html; charset=utf-8")
            raw = obj
        else:
            if "cookie" in obj:
                key = obj.pop("cookie")
                self.send_header("Set-Cookie", f"ns={key}; Path=/; HttpOnly; SameSite=Strict; Max-Age={SESSION_TTL if key else 0}")
            raw = json.dumps(obj,ensure_ascii=False).encode()
            self.send_header("Content-Type","application/json; charset=utf-8")
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Security-Policy","default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Length",str(len(raw)))
        self.end_headers()
        if not head_only:
            self.wfile.write(raw)

    def do_HEAD(self):
        self.connection.settimeout(15)
        path = self.path.split("?", 1)[0]
        if path == "/":
            self.reply(panel_bytes(), head_only=True)
        elif path == "/healthz":
            self.reply(health_payload(), head_only=True)
        else:
            self.reply({}, 404, head_only=True)

    def do_GET(self):
        self.connection.settimeout(15)
        path = self.path.split("?", 1)[0]
        if path == "/":
            self.reply(panel_bytes())
        elif path == "/healthz":
            self.reply(health_payload())
        else:
            self.reply({}, 404)

    def do_POST(self):
        try:
            size = int(self.headers.get("Content-Length",0))
            if not 0 < size <= 65536:
                return self.reply({},413)
            self.connection.settimeout(15)
            payload = self.rfile.read(size)
            host = self.headers.get("Host","")
            allowed_hosts = ("127.0.0.1:8179","localhost:8179","[::1]:8179",
                             f"127.0.0.1:{PORT}",f"localhost:{PORT}",f"[::1]:{PORT}")
            if (host not in allowed_hosts
                or self.headers.get("Origin")!="http://"+host or self.headers.get("X-Panel")!="1"):
                return self.reply({"error":f"请通过本机 127.0.0.1:{PORT} 或 SSH 隧道访问"},403)
            jar=SimpleCookie(self.headers.get("Cookie",""))
            result=api(self.path.lstrip("/"), json.loads(payload), jar["ns"].value if "ns" in jar else "")
        except Exception as exc:
            return self.reply({"error":problem(exc)},400)
        self.reply(result)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


if __name__=="__main__":
    bootstrap()
    bind_host = settings.server_host()
    server = Server((bind_host, PORT), Handler)
    def _shutdown(signum, frame):
        with guard:
            for _, stop, _ in running.values():
                stop.set()
        threading.Thread(target=server.shutdown, daemon=True).start()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, _shutdown)
    threading.Thread(target=scheduler,daemon=True).start()
    print(f"探路者 · 控制台 http://127.0.0.1:{PORT}")
    server.serve_forever()
