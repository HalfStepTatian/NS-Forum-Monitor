"""Multi-site notification service. No third-party packages."""
import datetime as dt
import hashlib
import re
import sys
import threading
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urldefrag
import xml.etree.ElementTree as ET
import core as c

DATA = Path("/data")
AUTH = DATA / "bot.json"
TZ = dt.timezone(dt.timedelta(hours=8))
lock = threading.Lock()
next_send = 0


def now():
    return dt.datetime.now(TZ).strftime("%Y-%m-%d %H:%M")


def url_ok(url):
    u = urlsplit(url)
    return u.scheme in ("http", "https") and u.hostname and not u.username and len(url) <= 700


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
        if (s["type"] not in ("feed", "nodeseek", "links", "page")
                or not url_ok(s["url"]) or type(s["interval"]) is not int
                or not 30 <= s["interval"] <= 86400 or type(s["strict"]) is not bool
                or not isinstance(s["name"], str) or not 1 <= len(s["name"]) <= 60):
            raise c.Problem(sid + " 类型、网址、名称或间隔不正确")
        for key in ("include", "exclude"):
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
    root = ET.fromstring(raw)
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


def read_site(s, raw):
    kind, url = s["type"], s["url"]
    if kind == "nodeseek":
        return c.parse(raw)
    if kind == "feed":
        return feed(raw, url)
    page = Page()
    page.feed(raw.decode(s.get("encoding", "utf-8")))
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


def match(s, p):
    if s["type"] == "nodeseek":
        return c.matches(p, s)
    text = c.norm(p["title"] + " " + p["body"])
    return (not s["include"] or any(c.norm(x) in text for x in s["include"])) and not any(
        c.norm(x) in text for x in s["exclude"])


def message(s, p):
    if s["type"] == "nodeseek":
        return c.render(p)
    return "\n".join(x for x in ("🔔 " + s["name"], p["title"], p["author"],
                        "发现时间 " + p["date"] + " 北京时间", p["body"][:900], "🔗 " + p["link"]) if x)


def update(s, rows, state):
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
