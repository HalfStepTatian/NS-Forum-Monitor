"""Persistent restock and sold-out history stored inside the data volume."""
import threading
from pathlib import Path
import core as c
import watch as w

PATH_NAME = "history.json"
MAX_ITEMS = 300
_LOCK = threading.Lock()


def load(root):
    path = Path(root) / PATH_NAME
    if not path.exists():
        return []
    try:
        data = c.load(path)
        return data if isinstance(data, list) else []
    except (OSError, ValueError, TypeError):
        return []


def record(root, site, plan, *, action, notified, via="", reason=""):
    raw_merchant = str(plan.get("merchant_name") or site.get("merchant") or site.get("type") or "")
    merchant = raw_merchant.upper() if site.get("type") in ("dmit", "ppf") else raw_merchant
    item = {
        "ts": plan.get("event_time") or w.dt.datetime.now(w.TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "site_id": str(site.get("id") or ""),
        "site_name": str(site.get("name") or ""),
        "merchant": merchant,
        "pid": str(plan.get("pid") or plan.get("id") or ""),
        "title": str(plan.get("title") or "")[:140],
        "price": str(plan.get("price") or "")[:60],
        "action": "restock" if action == "restock" else "soldout",
        "tags": [str(x)[:40] for x in (plan.get("tags") or [])[:6]],
        "link": str(plan.get("link") or "")[:500],
        "notified": bool(notified),
        "via": str(via or "")[:30],
        "reason": str(reason or "")[:100],
    }
    path = Path(root) / PATH_NAME
    with _LOCK:
        items = load(root)
        items.insert(0, item)
        if len(items) > MAX_ITEMS:
            items = items[:MAX_ITEMS]
        path.parent.mkdir(parents=True, exist_ok=True)
        c.put(path, items)
    return item


def clear(root):
    path = Path(root) / PATH_NAME
    with _LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        c.put(path, [])
