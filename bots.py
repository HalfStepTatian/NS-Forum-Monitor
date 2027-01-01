"""Multi-Telegram-bot storage and per-site routing with legacy bot.json compatibility."""
import json
import os
import re
import secrets
from pathlib import Path
import core as c

TOKEN_RE = re.compile(r"[0-9]+:[A-Za-z0-9_-]{20,}")
ID_RE = re.compile(r"[a-zA-Z0-9_-]{1,40}")


def _legacy(root, legacy_path=None):
    return Path(legacy_path) if legacy_path is not None else Path(root) / "bot.json"


def _store_path(root):
    return Path(root) / "bots.json"


def _norm_scope(raw):
    val = str(raw or "all").strip().lower()
    if val not in ("all", "selected"):
        raise c.Problem("订阅模式应为 all 或 selected")
    return val


def _norm_sites(raw):
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise c.Problem("订阅站点列表应为数组")
    out = []
    seen = set()
    for x in raw:
        sid = str(x or "").strip()
        if ID_RE.fullmatch(sid) and sid not in seen:
            seen.add(sid)
            out.append(sid)
    return out


def _normalize_item(raw, index=1):
    if not isinstance(raw, dict):
        return None
    token = str(raw.get("token") or "").strip()
    if not token:
        return None
    chat_raw = str(raw.get("chat_id") if raw.get("chat_id") is not None else "").strip()
    if not re.fullmatch(r"-?[0-9]+", chat_raw):
        return None
    bid = str(raw.get("id") or "").strip()
    if not ID_RE.fullmatch(bid):
        bid = f"bot_{index}"
    name = str(raw.get("name") or "").strip() or "已绑定机器人"
    label = str(raw.get("label") or "").strip()[:40] or f"{index}号机器人"
    try:
        scope = _norm_scope(raw.get("scope", "all"))
    except c.Problem:
        scope = "all"
    try:
        sites = _norm_sites(raw.get("sites"))
    except c.Problem:
        sites = []
    return {
        "id": bid,
        "label": label,
        "name": name[:64],
        "token": token,
        "chat_id": int(chat_raw),
        "from_env": bool(raw.get("from_env")),
        "scope": scope,
        "sites": sites,
    }


def load_store(root, legacy_path=None):
    sp = _store_path(root)
    if sp.exists():
        try:
            raw = c.load(sp)
            if isinstance(raw, dict) and isinstance(raw.get("items"), list):
                items = []
                seen = set()
                for idx, entry in enumerate(raw["items"], 1):
                    item = _normalize_item(entry, idx)
                    if item and item["id"] not in seen:
                        seen.add(item["id"])
                        items.append(item)
                default = str(raw.get("default") or "")
                if items and default not in seen:
                    default = items[0]["id"]
                return {"default": default if items else "", "items": items}
        except (OSError, ValueError, TypeError):
            pass
    lp = _legacy(root, legacy_path)
    if lp.exists():
        try:
            bot = c.load(lp)
            item = _normalize_item(
                dict(bot, id=bot.get("id") or "default", label=bot.get("label") or "默认机器人"),
                1,
            )
            if item:
                return {"default": item["id"], "items": [item]}
        except (OSError, ValueError, TypeError):
            pass
    return {"default": "", "items": []}


def save_store(root, store, legacy_path=None):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    items = store.get("items") or []
    ids = {x["id"] for x in items}
    default = store.get("default", "")
    if items and default not in ids:
        default = items[0]["id"]
    elif not items:
        default = ""
    data = {"default": default, "items": items}
    c.put(_store_path(root), data)
    lp = _legacy(root, legacy_path)
    if items:
        chosen = next(x for x in items if x["id"] == default)
        c.put(lp, {
            "id": chosen["id"],
            "label": chosen["label"],
            "name": chosen["name"],
            "token": chosen["token"],
            "chat_id": chosen["chat_id"],
            "from_env": chosen["from_env"],
            "scope": chosen.get("scope", "all"),
            "sites": chosen.get("sites", []),
        })
    else:
        lp.unlink(missing_ok=True)
    return data


def has_any(root, legacy_path=None):
    return bool(load_store(root, legacy_path)["items"])


def resolve_bot(root, bot_id="", legacy_path=None):
    store = load_store(root, legacy_path)
    items = store["items"]
    if not items:
        raise c.Problem("请先绑定 Telegram 机器人")
    if bot_id:
        for item in items:
            if item["id"] == bot_id:
                return item
    default_id = store["default"]
    for item in items:
        if item["id"] == default_id:
            return item
    return items[0]


def resolve_targets(root, site, legacy_path=None):
    """Return ordered list of bots subscribed to receive notifications for `site`."""
    store = load_store(root, legacy_path)
    items = store["items"]
    if not items:
        return []
    sid = str((site or {}).get("id") or "")
    preferred_bid = str((site or {}).get("bot_id") or "")
    explicit = []
    seen = set()
    for b in items:
        if b.get("scope") == "selected" and sid and sid in (b.get("sites") or []):
            explicit.append(b)
            seen.add(b["id"])
    if preferred_bid and preferred_bid not in seen:
        pref = next((b for b in items if b["id"] == preferred_bid), None)
        if pref and not (pref.get("scope") == "selected" and sid not in (pref.get("sites") or [])):
            explicit.append(pref)
            seen.add(pref["id"])
    if explicit:
        return explicit
    # Fallback to default bot if it accepts unassigned sites, else first catch-all bot.
    catch_all = [b for b in items if b.get("scope", "all") != "selected"]
    if not catch_all:
        return []
    default_id = store["default"]
    for b in catch_all:
        if b["id"] == default_id:
            return [b]
    return [catch_all[0]]


def public_list(root, legacy_path=None):
    store = load_store(root, legacy_path)
    default_id = store["default"]
    return [
        {
            "id": x["id"],
            "label": x["label"],
            "name": x["name"],
            "chat_id": str(x["chat_id"]),
            "is_default": x["id"] == default_id,
            "from_env": bool(x.get("from_env")),
            "scope": x.get("scope", "all"),
            "sites": list(x.get("sites") or []),
        }
        for x in store["items"]
    ]


def upsert(root, *, bot_id="", label="", name="", token="", chat_id=0,
           from_env=False, set_default=False, scope=None, sites=None, legacy_path=None):
    token = str(token or "").strip()
    if not token:
        raise c.Problem("Token 不能为空")
    chat_raw = str(chat_id).strip()
    if not re.fullmatch(r"-?[0-9]+", chat_raw):
        raise c.Problem("Chat ID 应为整数（群组或频道可带负号）")
    store = load_store(root, legacy_path)
    items = list(store["items"])
    existing_idx = next((i for i, x in enumerate(items) if bot_id and x["id"] == bot_id), None)
    clean_scope = _norm_scope(scope) if scope is not None else None
    clean_sites = _norm_sites(sites) if sites is not None else None
    if existing_idx is not None:
        old = items[existing_idx]
        bid = old["id"]
        lbl = str(label or "").strip()[:40] or old["label"]
        items[existing_idx] = {
            "id": bid,
            "label": lbl,
            "name": (str(name or "").strip() or old["name"])[:64],
            "token": token,
            "chat_id": int(chat_raw),
            "from_env": bool(from_env),
            "scope": clean_scope if clean_scope is not None else old.get("scope", "all"),
            "sites": clean_sites if clean_sites is not None else list(old.get("sites") or []),
        }
    else:
        used = {x["id"] for x in items}
        bid = str(bot_id or "").strip()
        if not ID_RE.fullmatch(bid) or bid in used:
            n = len(items) + 1
            while f"bot_{n}" in used:
                n += 1
            bid = f"bot_{n}" if not bid else f"bot_{secrets.token_hex(3)}"
        lbl = str(label or "").strip()[:40] or f"{len(items) + 1}号机器人"
        items.append({
            "id": bid,
            "label": lbl,
            "name": (str(name or "").strip() or "已绑定机器人")[:64],
            "token": token,
            "chat_id": int(chat_raw),
            "from_env": bool(from_env),
            "scope": clean_scope if clean_scope is not None else "all",
            "sites": clean_sites if clean_sites is not None else [],
        })
    default = bid if (set_default or not store["default"] or len(items) == 1) else store["default"]
    save_store(root, {"default": default, "items": items}, legacy_path)
    return next(x for x in public_list(root, legacy_path) if x["id"] == bid)


def update_meta(root, bot_id, *, label=None, set_default=False, scope=None, sites=None, legacy_path=None):
    store = load_store(root, legacy_path)
    items = list(store["items"])
    target = next((x for x in items if x["id"] == bot_id), None)
    if not target:
        raise c.Problem("未找到指定的机器人")
    if label is not None:
        lbl = str(label).strip()[:40]
        if not lbl:
            raise c.Problem("机器人别名不能为空")
        target["label"] = lbl
    if scope is not None:
        target["scope"] = _norm_scope(scope)
    if sites is not None:
        target["sites"] = _norm_sites(sites)
    default = bot_id if set_default else store["default"]
    save_store(root, {"default": default, "items": items}, legacy_path)
    return next(x for x in public_list(root, legacy_path) if x["id"] == bot_id)


def remove(root, bot_id, legacy_path=None):
    store = load_store(root, legacy_path)
    items = [x for x in store["items"] if x["id"] != bot_id]
    if len(items) == len(store["items"]):
        raise c.Problem("未找到指定的机器人")
    default = store["default"] if any(x["id"] == store["default"] for x in items) else (items[0]["id"] if items else "")
    save_store(root, {"default": default, "items": items}, legacy_path)
    return public_list(root, legacy_path)


def bootstrap_env(root, legacy_path=None):
    if _store_path(root).exists() or _legacy(root, legacy_path).exists():
        return False
    raw_multi = os.environ.get("PF_BOTS_JSON", "").strip()
    if raw_multi:
        entries = json.loads(raw_multi)
        if not isinstance(entries, list) or not entries:
            raise c.Problem("PF_BOTS_JSON 应为非空 JSON 数组")
        items = []
        seen = set()
        for idx, entry in enumerate(entries, 1):
            if not isinstance(entry, dict):
                raise c.Problem("PF_BOTS_JSON 条目格式有误")
            tok = str(entry.get("token") or "").strip()
            chat = str(entry.get("chat_id") if entry.get("chat_id") is not None else "").strip()
            if not TOKEN_RE.fullmatch(tok):
                raise c.Problem("PF_BOTS_JSON 中存在格式错误的 Token")
            if not re.fullmatch(r"-?[0-9]+", chat):
                raise c.Problem("PF_BOTS_JSON 中 chat_id 应为整数")
            bid = str(entry.get("id") or f"bot_{idx}").strip()
            if not ID_RE.fullmatch(bid) or bid in seen:
                raise c.Problem("PF_BOTS_JSON 中机器人 id 无效或重复")
            seen.add(bid)
            name = str(entry.get("name") or "").strip() or "环境变量绑定"
            if name != "环境变量绑定" and not name.startswith("@"):
                name = "@" + name
            items.append({
                "id": bid,
                "label": str(entry.get("label") or f"{idx}号机器人").strip()[:40],
                "name": name[:64],
                "token": tok,
                "chat_id": int(chat),
                "from_env": True,
                "scope": _norm_scope(entry.get("scope", "all")),
                "sites": _norm_sites(entry.get("sites")),
            })
        save_store(root, {"default": items[0]["id"], "items": items}, legacy_path)
        return True

    env_token = os.environ.get("PF_TG_TOKEN", "").strip()
    env_chat = os.environ.get("PF_TG_CHAT_ID", "").strip()
    if env_token and env_chat:
        if not TOKEN_RE.fullmatch(env_token):
            raise c.Problem("PF_TG_TOKEN 格式有误")
        if not re.fullmatch(r"-?[0-9]+", env_chat):
            raise c.Problem("PF_TG_CHAT_ID 应为整数（群组或频道可带负号）")
        name = os.environ.get("PF_TG_BOT_NAME", "").strip() or "环境变量绑定"
        if name != "环境变量绑定" and not name.startswith("@"):
            name = "@" + name
        label = os.environ.get("PF_TG_BOT_LABEL", "").strip() or "1号机器人"
        save_store(root, {
            "default": "bot_1",
            "items": [{
                "id": "bot_1",
                "label": label[:40],
                "name": name[:64],
                "token": env_token,
                "chat_id": int(env_chat),
                "from_env": True,
                "scope": "all",
                "sites": [],
            }],
        }, legacy_path)
        return True
    return False
