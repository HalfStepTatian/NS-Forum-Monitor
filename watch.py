"""Multi-site notification service. No third-party packages."""
import datetime as dt
import hashlib
import ipaddress
import os
import re
import sys
import threading
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urldefrag
import xml.etree.ElementTree as ET
import core as c
import labels

DMIT = "https://stock.qixi.me/"
DMIT_BACKUP_URL = DMIT + "api/state"
PPF = "https://stockping.meowvps.com/v1/products?merchant=ppf"
DATA = Path(os.environ.get("PF_DATA_DIR", "/data"))
AUTH = DATA / "bot.json"
TZ = dt.timezone(dt.timedelta(hours=8))
MAX_PENDING = 100
ALLOW_PRIVATE_URLS = False
NOTIFY_STYLE = "card"
NOTIFY_SOLDOUT = False
RESTOCK_COOLDOWN = 0
QUIET_HOURS = ""
QUIET_MUTE_RESTOCK = False
STOCK_TYPES = ("dmit", "ppf", "stockping")
NODESEEK_BOARDS = [
    {"slug": "daily", "name": "日常", "aliases": ["daily", "日常"]},
    {"slug": "tech", "name": "技术", "aliases": ["tech", "技术"]},
    {"slug": "info", "name": "情报", "aliases": ["info", "情报"]},
    {"slug": "review", "name": "测评", "aliases": ["review", "测评"]},
    {"slug": "trade", "name": "交易", "aliases": ["trade", "交易", "交易区"]},
    {"slug": "carpool", "name": "拼车", "aliases": ["carpool", "拼车"]},
    {"slug": "promotion", "name": "推广", "aliases": ["promotion", "推广"]},
    {"slug": "life", "name": "生活", "aliases": ["life", "生活"]},
    {"slug": "dev", "name": "Dev", "aliases": ["dev", "开发"]},
    {"slug": "photo-share", "name": "贴图", "aliases": ["photo-share", "photo", "贴图"]},
    {"slug": "expose", "name": "曝光", "aliases": ["expose", "曝光"]},
    {"slug": "inside", "name": "内版", "aliases": ["inside", "insider", "内版"]},
    {"slug": "sandbox", "name": "沙盒", "aliases": ["sandbox", "沙盒"]},
]
_NS_BOARD_MAP = {c.norm(a): b["slug"] for b in NODESEEK_BOARDS for a in b["aliases"]}
_NS_BOARD_NAME = {b["slug"]: b["name"] for b in NODESEEK_BOARDS}


def ns_board(value):
    key = c.norm(str(value or ""))
    return _NS_BOARD_MAP.get(key, key)


def ns_board_label(value):
    raw = str(value or "").strip()
    slug = ns_board(raw)
    if slug in _NS_BOARD_NAME:
        return f"{_NS_BOARD_NAME[slug]} ({slug})"
    return raw


lock = threading.Lock()
next_send = 0


def now():
    return dt.datetime.now(TZ).strftime("%Y-%m-%d %H:%M")


def in_quiet_hours(now_dt=None):
    raw = str(QUIET_HOURS or "").strip()
    if not raw:
        return False
    m = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)", raw)
    if not m:
        return False
    sh, sm, eh, em = map(int, m.groups())
    start, end = sh * 60 + sm, eh * 60 + em
    if start == end:
        return False
    t = now_dt if now_dt is not None else dt.datetime.now(TZ)
    cur = t.hour * 60 + t.minute
    if start < end:
        return start <= cur < end
    return cur >= start or cur < end


def url_ok(url):
    u = urlsplit(url)
    if not (u.scheme in ("http", "https") and u.hostname and not u.username and len(url) <= 700):
        return False
    if ALLOW_PRIVATE_URLS:
        return True
    host = u.hostname.lower().rstrip(".")
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return True
    return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified)


def sites(config=None):
    active = []
    ids = set()
    for s in (c.load(Path("config/sites.json")) if config is None else config):
        if type(s.get("enabled", True)) is not bool:
            raise c.Problem("enabled 应为 true 或 false")
        if not s.get("enabled", True):
            continue
        sid = s["id"]
        if not re.fullmatch("[a-z0-9_-]{1,40}", sid) or sid in ids:
            raise c.Problem("id 必须唯一且只含小写字母、数字、横线或下划线")
        ids.add(sid)
        s = dict({"include": [], "exclude": [], "interval": 120, "strict": False}, **s)
        if s["type"] == "nodeseek":
            s["url"] = c.RSS
        if s["type"] in STOCK_TYPES:
            if s["type"] == "stockping":
                merchant = str(s.get("merchant") or "").strip().lower()
                if not re.fullmatch(r"[a-z0-9_-]{1,32}", merchant):
                    raise c.Problem(sid + " 请填写有效的 StockPing 商家 ID（小写字母、数字、横线或下划线）")
                s["merchant"] = merchant
                base = PPF.rsplit("products?", 1)[0]
                s["url"] = base + "products?merchant=" + merchant
                if any(x["type"] == "stockping" and x.get("merchant") == merchant for x in active):
                    raise c.Problem("同一商家只能启用一个任务，请编辑已有任务")
            else:
                s["url"] = PPF if s["type"]=="ppf" else DMIT_BACKUP_URL
                if any(x["type"] == s["type"] for x in active):
                    raise c.Problem("同一商家只能启用一个任务，请编辑已有任务")
            labels.validate(s)
            if s["type"]=="ppf":
                s["interval"]=15
            elif type(s["interval"]) != int or s["interval"] < 60:
                raise c.Problem("补货检查间隔最短 60 秒")
        if (s["type"] not in ("feed", "nodeseek", "links", "page") + STOCK_TYPES
                or not url_ok(s["url"]) or type(s["interval"]) is not int
                or not (15 if s["type"]=="ppf" else 30) <= s["interval"] <= 86400 or type(s["strict"]) is not bool
                or not isinstance(s["name"], str) or not 1 <= len(s["name"]) <= 60):
            raise c.Problem(sid + " 类型、网址、名称或间隔不正确")
        if (s.get("mode","all") not in ("all","custom","sale")
                or s.get("scope","both") not in ("both","title","body")
                or s.get("logic","any") not in ("any","all")):
            raise c.Problem("请选择有效的筛选规则")
        s.setdefault("bot_id", "")
        if s["bot_id"] and (not isinstance(s["bot_id"], str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", s["bot_id"])):
            raise c.Problem(sid + " 机器人 ID 格式不正确")
        for key in ("include", "exclude", "categories", "authors"):
            s.setdefault(key, [])
            if not isinstance(s[key], list) or not all(isinstance(x,str) and c.norm(x) for x in s[key]):
                raise c.Problem(sid + " 关键词应为字符串数组")
        if s["type"] == "links" and not s.get("path_prefix", "").startswith("/"):
            raise c.Problem(sid + " 需填写以 / 开头的 path_prefix")
        active.append(s)
    if not active and config is None:
        raise c.Problem("没有启用的站点")
    return active


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def entry(uid, title, link, body="", author=""):
    return dict(id=digest(uid), title=title[:240], link=link, body=body[:1100], author=author[:60], date=now())


def feed(raw, url):
    if b"<!DOCTYPE" in raw.upper():
        raise c.Problem("不支持的 XML 文档声明")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        raise c.Problem("返回内容不是有效的 RSS 或 Atom") from None
    for node in root.iter():
        node.tag = node.tag.split("}")[-1]
    rows = []
    for item in root.findall(".//item") + root.findall("entry"):
        def text(key):
            child = item.find(key)
            return c.clean(" ".join(child.itertext())) if child is not None else ""
        link = next((a.get("href") or a.text for a in item.findall("link")
                     if a.get("rel", "alternate") == "alternate"), "") or ""
        target = urljoin(url, link.strip())
        title = text("title")
        if title and link.strip() and url_ok(target):
            body = max((text(k) for k in ("encoded", "content", "description", "summary")), key=len)
            rows.append(entry(text("guid") or text("id") or target, title, target, body,
                              text("creator") or text("author/name") or text("author")))
    return rows[::-1]


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.skip = []
        self.parts, self.links, self.anchor = [], [], None

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "template", "noscript", "head"):
            self.skip.append(tag)
        if not self.skip and tag == "a":
            self.anchor = (dict(attrs).get("href") or "", [])

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)
            if self.anchor:
                self.anchor[1].append(data)

    def handle_endtag(self, tag):
        if self.skip and tag == self.skip[-1]:
            self.skip.pop()
        if tag == "a" and self.anchor:
            href, parts = self.anchor
            self.links.append((href, " ".join(" ".join(parts).split())))
            self.anchor = None


class StockPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.plans = {}

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        d = dict(attrs)
        pid = d.get("data-pid") or ""
        title = (d.get("data-name") or "").strip()
        flag = d.get("data-stock")
        if not re.fullmatch("[0-9]{1,9}", pid) or not title or flag not in ("0","1"):
            return
        if pid in self.plans and self.plans[pid]["available"] != (flag=="1"):
            raise c.Problem("同一套餐库存冲突，跳过本轮")
        region = (d.get("data-region") or "").upper()[:20]
        price = (d.get("data-price") or "价格待确认")[:60]
        self.plans[pid] = dict(id=pid, title=title[:120], region=region,
            price=price, available=flag=="1", body=f"{region} PID {pid} {price}",
            date=now(), link="https://www.dmit.io/cart.php?a=add&pid=" + pid)


def read_site(s, raw):
    kind, url = s["type"], s["url"]
    if kind == "nodeseek":
        return c.parse(raw)
    if kind == "ppf":
        rows = labels.read_ppf(raw, now())
        labels.classify(s, rows)
        return rows
    if kind == "dmit":
        if raw.lstrip().startswith(b'{'):
            rows = [labels.decorate(p) for p in labels.read_json(raw, now())]
            labels.classify(s, rows)
            return rows
        parser = StockPage()
        parser.feed(raw.decode("utf-8", errors="replace"))
        parser.close()
        if not parser.plans:
            raise c.Problem("DMIT 库存页缺少有效套餐，本轮保留原库存")
        rows = [labels.decorate(p) for p in parser.plans.values()]
        labels.classify(s, rows)
        return rows
    if kind == "feed":
        return feed(raw, url)
    page = Page()
    page.feed(raw.decode(s.get("encoding", "utf-8"), errors="replace"))
    page.close()
    if kind == "links":
        rows = []
        for href, title in page.links:
            link = urldefrag(urljoin(url, href)).url
            u = urlsplit(link)
            if (href and not href.startswith("#") and title and url_ok(link)
                    and u.netloc == urlsplit(url).netloc and u.path.startswith(s["path_prefix"])):
                rows.append(entry(link, title, link))
        return rows[::-1]
    content = " ".join(" ".join(page.parts).split())
    for key in ("start", "end"):
        marker = s.get(key)
        if marker:
            left, sep, right = content.partition(marker)
            if not sep:
                raise c.Problem("找不到页面标记 " + key)
            content = (right if key == "start" else left).strip()
    if not content:
        raise c.Problem("未读到页面正文")
    row = entry(content, "页面内容更新", url, content)
    row["body"] = content
    return [row]


def reason(s, p):
    """Empty means matched. Legacy NodeSeek configurations default to all boards."""
    if p.get("stale"):
        return "备用数据过期"
    ns = s["type"] == "nodeseek"
    mode = s.get("mode", "sale" if ns and s.get("strict") else "custom")
    if mode == "all":
        return ""
    if s["type"] in STOCK_TYPES and p.get("filter_reason"):
        return p["filter_reason"]
    if ns and mode == "sale" and not c.matches(p, dict(s, include=[], exclude=[])):
        return "不符合 VPS 出售规则"
    if ns and mode == "custom" and s.get("categories"):
        if ns_board(p.get("category", "")) not in {ns_board(x) for x in s["categories"]}:
            return "版块不符"
    if ns and s.get("authors") and c.norm(p.get("author","")) not in {c.norm(x) for x in s["authors"]}:
        return "作者不符"
    scope = s.get("scope","both")
    text = " ".join(c.norm(p[k]) for k in ("title","body") if scope in ("both",k))
    for word in s["exclude"]:
        if c.norm(word) in text:
            return "排除 · " + word
    check = all if s.get("logic") == "all" else any
    if s["include"] and not check(c.norm(x) in text for x in s["include"]):
        return "关键词不符"
    return ""


def match(s, p):
    return not reason(s, p)


def flag_for(p):
    hay = " ".join(str(p.get(k) or "") for k in ("region", "title", "body")).lower()
    rules = [
        (("hkg", "hk"), ("hong kong", "hongkong", "香港", "hk."), "🇭🇰"),
        (("tyo", "nrt", "osa", "kix", "jp"), ("tokyo", "japan", "osaka", "东京", "大阪", "日本", "jp."), "🇯🇵"),
        (("sin", "sgp", "sg"), ("singapore", "新加坡", "sg."), "🇸🇬"),
        (("lax", "sjc", "sea", "nyc", "ewr", "ord", "mia", "dal", "usa", "us"), ("los angeles", "san jose", "seattle", "new york", "dallas", "miami", "洛杉矶", "圣何塞", "西雅图", "纽约", "美国", "us."), "🇺🇸"),
        (("fra", "deu", "de"), ("frankfurt", "germany", "法兰克福", "德国", "de."), "🇩🇪"),
        (("ams", "nld", "nl"), ("amsterdam", "netherlands", "阿姆斯特丹", "荷兰", "nl."), "🇳🇱"),
        (("lon", "lhr", "gbr", "uk"), ("london", "伦敦", "英国", "uk."), "🇬🇧"),
        (("sel", "icn", "kor", "kr"), ("seoul", "korea", "首尔", "韩国", "kr."), "🇰🇷"),
        (("tpe", "twn", "tw"), ("taiwan", "taipei", "台湾", "台北", "tw."), "🇹🇼"),
        (("syd", "aus", "au"), ("sydney", "悉尼", "澳大利亚", "au."), "🇦🇺"),
        (("yyz", "yvr", "can", "ca"), ("toronto", "vancouver", "多伦多", "温哥华", "加拿大", "ca."), "🇨🇦"),
        (("cdg", "par", "fr"), ("paris", "france", "巴黎", "法国", "fr."), "🇫🇷"),
    ]
    for codes, phrases, flag in rules:
        if any(ph in hay for ph in phrases):
            return flag
        if codes and re.search(r"\b(?:" + "|".join(re.escape(cd) for cd in codes) + r")\b", hay):
            return flag
    return "🌐"


def lg_for(s, p):
    if s["type"] == "dmit":
        return "https://lg.dmit.sh/"
    if s["type"] == "stockping" and s.get("merchant") == "vps":
        t = (p.get("title") or "").lower()
        for codes, phrases, url in [
            (("fra",), ("frankfurt",), "https://fra-premium.lg.xtom.com/"),
            (("ams",), ("amsterdam",), "https://ams.lg.xtom.com/"),
            (("tyo",), ("tokyo",), "https://tyo.lg.xtom.com/"),
            (("osa",), ("osaka",), "https://osa.lg.xtom.com/"),
            (("hkg",), ("hong kong", "hongkong"), "https://hkg.lg.xtom.com/"),
            (("sjc",), ("san jose",), "https://sjc.lg.xtom.com/"),
            (("sea",), ("seattle",), "https://sea.lg.xtom.com/"),
            (("nyc",), ("new york",), "https://nyc.lg.xtom.com/"),
            (("lon",), ("london",), "https://lon.lg.xtom.com/"),
            (("dus",), ("dusseldorf", "düsseldorf"), "https://dus.lg.xtom.com/"),
            (("syd",), ("sydney",), "https://syd.lg.xtom.com/"),
        ]:
            if any(ph in t for ph in phrases) or re.search(r"\b(?:" + "|".join(codes) + r")\b", t):
                return url
    return ""


def soldout_enabled(s):
    if isinstance(s, dict) and type(s.get("notify_soldout")) is bool:
        return s["notify_soldout"]
    return bool(NOTIFY_SOLDOUT)


def message(s, p):
    if s["type"] in STOCK_TYPES:
        is_avail = bool(p.get("available", True))
        merchant = (p.get("merchant_name") or s.get("merchant") or s["type"]).strip()
        if s["type"] in ("dmit", "ppf"):
            merchant = s["type"].upper()
        tag_slug = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fa5]+", "", merchant) or "VPS"
        model = p["title"] if s["type"] != "dmit" else f"{p['title']} · PID {p['id']}"
        if s["type"] == "ppf" and p.get("pid") and f"PID {p['pid']}" not in model:
            model = f"{model} · PID {p['pid']}"
        price_line = f"{p['price']}" + (f" · {p['qty_text']}" if p.get("qty_text") else "")
        specs_compact = f"{p.get('specs','待核实')} · {p.get('traffic','待核实')}"
        route_line = " ｜ ".join(p.get("tags") or [])
        lg_url = lg_for(s, p)
        buy_link = p.get("link") or ""
        extra = []
        if p.get("last_change"):
            extra.append(f"上次变动  {p['last_change']}")
        if p.get("cross_note"):
            extra.append(f"交叉比对  {p['cross_note']}")

        if NOTIFY_STYLE == "card":
            flag = flag_for(p)
            status_tags = "#有货" if is_avail else "#缺货"
            if "断线补发" in (p.get("mapping") or ""):
                status_tags += " #断线补发"
            time_str = p.get("event_time") or f"{now()}（上游 {p.get('checked','时间未知')}）"
            head = f"VPS主机补货通知 · {merchant} 补货" if is_avail else f"VPS主机售罄通知 · {merchant} 售罄"
            hash_line = f"#库存监控 #{'补货通知' if is_avail else '售罄通知'} #{tag_slug}"
            body = [
                head,
                hash_line,
                "",
                f"{merchant} - {flag} {model}",
                price_line,
                specs_compact,
                route_line,
            ]
            if lg_url:
                body.append(f"测试：{lg_url}")
            if extra:
                body.extend(extra)
            body.append("")
            if is_avail:
                body.append(f"✅ 直接买：{buy_link}" if buy_link else "暂未核实该型号直达地址")
            else:
                body.append(f"❌ 已售罄（查看套餐）：{buy_link}" if buy_link else "❌ 该套餐当前已售罄")
            body.append("")
            body.append(f"{time_str} {status_tags}")
            return "\n".join(body)

        hint = "库存以官网为准"
        if s["type"]=="ppf":
            route = "" if p.get("network")=="SCRAP" else " → "+p.get("network","")
            hint = (f"PID {p['pid']} · " if p.get("pid") else "") + "PPFlight 官网套餐筛选 · "+p["region"]+route
        if p.get("event_time"):
            ev_label = "补货" if is_avail else "售罄"
            hint=f"{ev_label}发生于 "+p["event_time"]+" 北京时间 · "+hint
        extra_block = ("\n" + "\n".join(extra)) if extra else ""
        title_label = "补货提醒" if is_avail else "售罄提醒"
        return (f"🧭 探路者 · {merchant} {title_label}\n{model}\n"
                f"{route_line}\n"
                f"配置  {p.get('specs','待核实')}\n流量 / 带宽  {p.get('traffic','待核实')}\n"
                f"价格  {price_line}\n标签依据  {p['mapping']}\n"
                f"上游检查  {p.get('checked','时间未知')}{extra_block}\n发现时间  {now() if p.get('event_time') else p['date']} 北京时间\n"
                f"{hint}\n{buy_link or '暂未核实该型号直达地址'}")
    if s["type"] == "nodeseek":
        return c.render(p, "🔔 NodeSeek · " + (ns_board_label(p.get("category")) or "新帖")[:60])
    return "\n".join(x for x in ("🔔 " + s["name"], p["title"], p["author"],
                        "发现时间 " + p["date"] + " 北京时间", p["body"][:900], "🔗 " + p["link"]) if x)


def update(s, rows, state):
    if s["type"] in STOCK_TYPES:
        initial = "stock" not in state
        stock = state.setdefault("stock", {})
        pending = state.setdefault("pending", [])
        changed = initial
        for plan in rows:
            pid, available = plan["id"], plan["available"]
            prev_avail = stock.get(pid)
            if prev_avail == available:
                continue
            if not initial and available and match(s, plan):
                if RESTOCK_COOLDOWN > 0:
                    cooldowns = state.setdefault("cooldown", {})
                    now_ts = time.time()
                    if now_ts - float(cooldowns.get(pid, 0)) >= RESTOCK_COOLDOWN:
                        pending.append(message(s, plan))
                        cooldowns[pid] = now_ts
                        if len(cooldowns) > 200:
                            cutoff = now_ts - RESTOCK_COOLDOWN
                            state["cooldown"] = {k: v for k, v in cooldowns.items() if float(v) >= cutoff}
                else:
                    pending.append(message(s, plan))
            elif not initial and prev_avail is True and not available and soldout_enabled(s) and match(s, plan):
                if RESTOCK_COOLDOWN > 0:
                    cooldowns = state.setdefault("cooldown", {})
                    now_ts = time.time()
                    ckey = "soldout:" + pid
                    if now_ts - float(cooldowns.get(ckey, 0)) >= RESTOCK_COOLDOWN:
                        pending.append(message(s, plan))
                        cooldowns[ckey] = now_ts
                        if len(cooldowns) > 200:
                            cutoff = now_ts - RESTOCK_COOLDOWN
                            state["cooldown"] = {k: v for k, v in cooldowns.items() if float(v) >= cutoff}
                else:
                    pending.append(message(s, plan))
            stock[pid] = available
            changed = True
        if len(pending) > MAX_PENDING:
            state["pending"] = pending[-MAX_PENDING:]
        return changed
    fresh = []
    known = set(state.get("seen", []))
    for p in rows:
        if p["id"] not in known:
            known.add(p["id"])
            fresh.append(p)
    if "seen" not in state:
        print(now(), s["id"], "首次建立基线，跳过", len(fresh), "条")
        state["pending"] = []
    else:
        state["pending"].extend(message(s,p) for p in fresh if match(s,p))
        if len(state["pending"]) > MAX_PENDING:
            state["pending"] = state["pending"][-MAX_PENDING:]
    size = 1 if s["type"] == "page" else 5000
    state["seen"] = (state.get("seen", []) + [p["id"] for p in fresh])[-size:]
    return bool(fresh)


def report(s, src, err):
    print(now(), s["id"], src, str(err) if isinstance(err, c.Problem) else type(err).__name__)


def worker(s, auth):
    global next_send
    path = DATA / ("state-" + s["id"] + ".json")
    state = c.load(path) if path.exists() else {}
    poll = retry = errors = failures = 0
    while True:
        if time.monotonic() >= poll:
            delay = s["interval"]
            try:
                if s["type"]=="ppf":
                    import stockping
                    rows = [p for p in stockping.catalog(s)[0] if not p.get("stale")]
                    if stockping.migrate_ppf(state):
                        c.put(path,state)
                else:
                    rows = read_site(s, c.request(s["url"]))
                if not rows:
                    raise c.Problem("无条目，请核对订阅地址或网页规则")
                changed = update(s, rows, state)
                errors = 0
                print(now(), s["id"], "读取", len(rows), "条，待发", len(state["pending"]))
            except Exception as exc:
                report(s, "读取失败", exc)
                errors += 1
                delay = max(delay, getattr(exc, "retry", 0), min(900, 30 * 2**min(errors,5)))
            else:
                if changed:
                    c.put(path, state)
            poll = time.monotonic() + delay
        if state.get("pending") and time.monotonic() >= retry:
            with lock:
                if time.monotonic() >= next_send:
                    try:
                        c.send(auth, state["pending"][0])
                    except Exception as exc:
                        report(s, "推送失败", exc)
                        failures += 1
                        retry = time.monotonic() + min(900, 10 * 2**min(failures,7))
                        next_send = time.monotonic() + getattr(exc, "retry", 0) + 1.2
                    else:
                        next_send = time.monotonic() + 1.2
                        failures = 0
                        state["pending"].pop(0)
                        c.put(path, state)
                        print(now(), s["id"], "发送成功")
        time.sleep(1)


def main(cmd):
    active = sites()
    if cmd == "setup":
        c.put(AUTH, c.pair())
        print("已保存绑定，请启动服务")
    elif cmd == "preview":
        failed = False
        for s in active:
            try:
                if s["type"]=="ppf":
                    import stockping
                    rows = [p for p in stockping.catalog(s)[0] if not p.get("stale")]
                else:
                    rows = read_site(s, c.request(s["url"]))
                if not rows:
                    raise c.Problem("没有条目，请核对配置")
                hits = [p for p in rows if match(s,p)]
                print(s["name"], "读取", len(rows), "匹配", len(hits))
                for p in hits[-3:]:
                    print(message(s,p))
            except Exception as exc:
                failed = True
                report(s, "预览失败", exc)
        if failed:
            sys.exit(1)
    elif cmd == "run":
        if not AUTH.exists():
            raise c.Problem("请先运行 docker compose run --rm watch setup")
        auth = c.load(AUTH)
        workers = [threading.Thread(target=worker,args=(s,auth),daemon=True) for s in active]
        for t in workers:
            t.start()
        while all(t.is_alive() for t in workers):
            time.sleep(5)
        sys.exit("站点进程异常，检查数据卷和状态文件")
    else:
        sys.exit("preview | setup | run")


if __name__ == "__main__":
    try:
        main(sys.argv[1] if len(sys.argv)>1 else "run")
    except (c.Problem, ValueError, KeyError, TypeError, OSError) as exc:
        sys.exit(str(exc))
