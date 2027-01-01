#!/usr/bin/env python3
"""NodeSeek 交易区 VPS 出售提醒。Python 3.9+，仅使用标准库。"""

import datetime as dt
import email.utils
import getpass
import gzip
import html
import http.client
import io
import json
import os
from pathlib import Path
import re
import secrets


import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

RSS = "https://rss.nodeseek.com/"
DEFAULT_TIMEOUT = 18
SEND_INTERVAL = 1.2


class Problem(Exception):
    def __init__(self, msg, retry=0, status=0):
        super().__init__(msg)
        self.retry = retry
        self.status = status


def request(url, data=None, *, timeout=None):
    if timeout is None:
        timeout = DEFAULT_TIMEOUT
    req = urllib.request.Request(url, headers={"User-Agent": "NSWatch/1.0 RSS reader", "Accept-Encoding": "gzip"})
    if data is not None:
        req.add_header("Content-Type", "application/json")
        req.data = json.dumps(data).encode()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            raw = res.read(2097153)
            if len(raw) > 2097152:
                raise Problem("响应过大")
            if res.headers.get("Content-Encoding", "").lower() == "gzip":
                try:
                    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as gz:
                        raw = gz.read(2097153)
                except (OSError, EOFError):
                    raise Problem("响应解压失败") from None
                if len(raw) > 2097152:
                    raise Problem("响应过大")
            return raw
    except urllib.error.HTTPError as exc:
        retry = exc.headers.get("Retry-After", "")
        wait = int(retry) if retry.isdigit() else 0
        if exc.code == 429 and data is not None:
            try:
                wait = max(wait, int(json.loads(exc.read(16384))["parameters"]["retry_after"]))
            except (KeyError, ValueError, TypeError):
                pass
        hint = {401: "检查 Token", 403: "检查访问权限或机器人是否被屏蔽",
                409: "检查是否有 webhook 或另一个程序在接收消息",
                429: "请求过多"}.get(exc.code, "检查网络与服务状态")
        raise Problem(f"HTTP {exc.code}，{hint}", wait, status=exc.code) from None
    except (OSError, ValueError, http.client.HTTPException) as exc:
        raise Problem("网络请求失败 " + type(exc).__name__) from None


def tg(token, method, **data):
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]{20,}", token):
        raise Problem("Token 格式有误，请从 @BotFather 复制完整 Token")
    try:
        result = json.loads(request("https://api.telegram.org/bot" + token + "/" + method, data))
        if result["ok"]:
            return result["result"]
    except (KeyError, TypeError, ValueError):
        pass
    raise Problem("Telegram 未返回成功结果")


def send(auth, message):
    options = {}
    truncated = False
    if len(message.encode("utf-16-le")) // 2 > 4096:
        suffix = "\n…（消息过长已截断）"
        limit = 4000
        while len(message.encode("utf-16-le")) // 2 > limit:
            message = message[: max(1, int(len(message) * limit / (len(message.encode("utf-16-le")) // 2)) - 1)]
        message += suffix
        truncated = True
    lines = message.splitlines()
    buy_m = re.search(r"(?:✅\s*直接买|❌\s*已售罄（查看套餐）)：(https?://[^\s]+)", message)
    lg_m = re.search(r"测试：(https?://[^\s]+)", message)
    is_restock = bool(lines and ("补货通知" in lines[0] or "补货提醒" in lines[0]))
    is_soldout = bool(lines and ("售罄通知" in lines[0] or "售罄提醒" in lines[0]))
    is_stock_msg = is_restock or is_soldout
    buy_url = buy_m.group(1) if buy_m else (lines[-1].strip() if is_stock_msg and lines[-1].strip().startswith(("https://", "http://")) else "")
    if not truncated and buy_url and "www.ppflight.com/buy?locale=zh_CN#:~:text=" in buy_url:
        model_line = ""
        for ln in lines[1:]:
            if " - " in ln and ("PPF" in ln or "US." in ln or "SG." in ln):
                model_line = ln.split(" - ", 1)[1].strip()
                break
        if not model_line and len(lines) >= 2:
            model_line = lines[1].strip()
        target_name = model_line.lstrip("🇺🇸🇭🇰🇯🇵🇸🇬🇩🇪🇳🇱🇬🇧🇰🇷🇹🇼🇨🇦🇦🇺🇫🇷🌐 ").split(" · PID ")[0].strip()
        pos = message.find(target_name) if target_name else -1
        if pos >= 0:
            options["entities"] = [dict(
                type="text_link",
                url=buy_url,
                offset=len(message[:pos].encode("utf-16-le")) // 2,
                length=len(target_name.encode("utf-16-le")) // 2,
            )]
    if is_stock_msg and buy_url:
        label_src = ""
        for ln in lines[1:]:
            if " - " in ln and any(ch in ln for ch in "🇺🇸🇭🇰🇯🇵🇸🇬🇩🇪🇳🇱🇬🇧🇰🇷🇹🇼🇨🇦🇦🇺🇫🇷🌐"):
                label_src = ln.split(" - ", 1)[1].strip()
                break
        if not label_src and len(lines) >= 2:
            label_src = lines[1].strip()
        clean_label = re.sub(r"\s*·\s*PID\s+\S+", "", label_src).strip()
        clean_label = clean_label.lstrip("🇺🇸🇭🇰🇯🇵🇸🇬🇩🇪🇳🇱🇬🇧🇰🇷🇹🇼🇨🇦🇦🇺🇫🇷🌐 ").strip()[:36]
        btn_text = f"🔥 {clean_label or '立即购买'}" if is_restock else f"📦 查看 {clean_label or '套餐详情'}"
        row = [{"text": btn_text, "url": buy_url}]
        if lg_m:
            row.append({"text": "🌐 线路测速", "url": lg_m.group(1)})
        options["reply_markup"] = {"inline_keyboard": [row]}
    tg(auth["token"], "sendMessage", chat_id=auth["chat_id"], text=message,
       link_preview_options={"is_disabled": True}, **options)


def clean(value):
    value = re.sub(r"(?i)<(?:br\s*/?|/p|/div|/li)>", "\n", value)
    value = html.unescape(re.sub(r"<[a-zA-Z/!][^>]*>", "", value))
    value = re.sub(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]", "", value)
    return "\n".join(" ".join(line.split()) for line in value.splitlines() if line.strip())


def parse(raw):
    try:
        if b"<!DOCTYPE" in raw.upper():
            raise Problem("RSS 包含不支持的文档声明")
        root = ET.fromstring(raw)
    except ET.ParseError:
        raise Problem("返回内容不是有效的 RSS") from None
    posts = {}
    for item in root.findall("./channel/item"):
        link = (item.findtext("link") or "").strip()
        match = re.fullmatch(r"https://(?:www\.)?nodeseek\.com/post-(\d+)(?:-\d+)?/?", link)
        title = clean(item.findtext("title") or "").replace("\n", " ")
        if not match or not title:
            continue
        pid = match[1]
        summary = clean(item.findtext("description") or "")
        content = clean(item.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or "")
        creator = item.findtext("{http://purl.org/dc/elements/1.1/}creator") or item.findtext("author")
        try:
            date = email.utils.parsedate_to_datetime(item.findtext("pubDate") or "")
            stamp = date.astimezone(dt.timezone(dt.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
        except (ValueError, TypeError, OverflowError):
            stamp = "时间未知"
        posts[pid] = dict(id=pid, title=title, body=max((content, summary), key=len),
                          author=clean(creator or "未知").replace("\n", " "), date=stamp,
                          category=(item.findtext("category") or "").strip().lower(),
                          link="https://www.nodeseek.com/post-" + pid + "-1")
    if not posts:
        raise Problem("没有读到有效帖子，请检查 RSS")
    return sorted(posts.values(), key=lambda p: int(p["id"]))


def norm(s):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s).lower())


# 优先看标题意图。允许新商家和只有套餐代号的标题，不设品牌白名单。
SOLD = re.compile(r"已[经]?出(?!售中)|出掉了|出完了|已售|售罄|已卖|已转让|已收|不出了|停售|封贴|结贴|sold\b")
BUY = re.compile(r"求购|求收|求一|蹲一|有[人无没].{0,8}出|谁出|求.*出|收(?!费|款|益|到|入|录|据|割|尾|货|件|藏)")
SELL = re.compile(r"(?<!退)(?<!推)(?<!输)(?<!导)(?<!支)(?<!发)(?<!超)(?<!租)(?<!提)出(?!口|站|海|差|现|问题|错|事|了啥|租|价|售完)|转让|转手|甩卖|甩掉|抛售|卖掉|卖个|卖一|清仓|清鸡|清理闲置|割爱|回血|转卖|低价甩")
OTHER = re.compile(r"域名|出米|卖米|收米|转米|靓号|手机号|手机卡|电话卡|礼品卡|流量卡|激活码|邀请码|兑换码|会员|合租|车位|机场|邮箱号|游戏号|出号|出个号|出一[个只]号|chatgpt|claude|netflix|spotify|youtube|gemini|gpt[-+0-9]|openai|cursor|tg号|微信号|esim|绿钻|网盘|宽带|路由器|显卡|笔记本|二手手机|流媒体|代理ip|住宅ip|收款码")
VPS = re.compile(r"vps|小[鸡鶏]|[母鸡]鸡|云主机|云服|服务器|独服|杜甫|裸金属|落地机|中转机|轻量|大盘机|年付鸡|nat鸡|机器|搬瓦工|瓦工|斯巴达|甲骨文|腾讯云|阿里云|[一-龥]{2}云|dmit|racknerd|vir[m]?ach|hosthatch|netcup|hetzner|buyvm|bandwagon|cloudcone|ppf|vmrack|vmr|greencloud|justhost|akile|vultr|linode|lightsail|oraclecloud|ovh|ccs|rn\d|[0-9]核|\d+c\d+g|\d+g内存|\d+[mg]bps|kvm|cn2|cmin2|9929|4837|gia|软银|双isp|ipv[46]|流量\d+t")


def matches(p, conf):
    if p["category"] not in ("trade", "交易", "交易区"):
        return False
    title, body = norm(p["title"]), norm(p["body"])
    both = title + " " + body
    if any(norm(x) in both for x in conf["exclude"]):
        return False
    if conf["include"] and not any(norm(x) in both for x in conf["include"]):
        return False
    if SOLD.search(title) or re.match(r"^[【(\[]?(?:已出|已售|已卖|已转让)", body):
        return False
    sale, buy = SELL.search(title), BUY.search(title)
    if buy and (not sale or buy.start() < sale.start()):
        return False
    evidence = VPS.search(both)
    if OTHER.search(title) and not VPS.search(title):
        return False
    if not evidence and OTHER.search(body[:60]):
        return False
    if not evidence and re.search(r"账号|帐号|账户|成品号|[a-z0-9-]+\.[a-z]{2,}\b", title):
        return False
    if sale:
        return bool(evidence or not conf["strict"])
    return bool(evidence and not BUY.search(body[:35]) and
                (SELL.search(body[:60]) or re.search(r"包push|明盘|原价走|剩余价值走", both)))


def render(p, heading="🐔 NodeSeek · VPS 出售"):
    body = p["body"] or "订阅源未提供正文，请打开原帖查看。"
    if len(body) > 1450:
        body = body[:1450] + "…"
    return (f"{heading}\n{p['title'][:250]}\n"
            f"👤 {p['author'][:64]} · {p['date']} 北京时间\n\n"
            f"正文摘要\n{body}\n\n🔗 原帖 {p['link']}")


def save(path, data, mode=0o600):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
    try:
        os.chmod(tmp.name, mode)
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def put(path, obj):
    save(path, (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode())


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def pair():
    if not sys.stdin.isatty():
        raise Problem("请在交互式 SSH 终端运行安装命令")
    print("用 Telegram 私聊 @BotFather，发送 /newbot 建一个专用机器人。")
    token = getpass.getpass("粘贴机器人 Token（不会回显），按回车：").strip()
    user = tg(token, "getMe")["username"]
    if tg(token, "getWebhookInfo").get("url"):
        raise Problem("该机器人已使用 webhook，请另建专用机器人")
    code = secrets.token_hex(5)
    print(f"打开 https://t.me/{user} ，点击开始，私聊发送下面这串字符：\n\n{code}\n")
    input("发送后回这里按回车，程序会向匹配的私聊发送一条测试通知。")
    for _ in range(3):
        updates = tg(token, "getUpdates", timeout=5, limit=100)
        for update in reversed(updates):
            msg = update.get("message", {})
            chat = msg.get("chat", {})
            if chat.get("type") == "private" and msg.get("text", "").strip() == code:
                auth = {"token": token, "chat_id": chat["id"]}
                send(auth, "✅ 多站点监控绑定测试成功。新帖提醒将包含标题、作者、北京时间、正文摘要和原帖链接。")
                if input("你收到测试消息了吗？输入 y 确认绑定：").strip().lower() != "y":
                    raise Problem("已取消，本次绑定未保存")
                return auth
    raise Problem("未找到匹配的私聊，请使用专用机器人，重新配对并发送新的配对码")



