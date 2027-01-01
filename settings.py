"""Unified runtime configuration backed by environment variables and Web UI settings."""
import os
from pathlib import Path
from urllib.parse import urlsplit
import core as c

# (key, env_name, kind, default, min_val, max_val)
SPEC = [
    ("tz_offset", "PF_TZ_OFFSET", "int", 8, -12, 14),
    ("session_ttl", "PF_SESSION_TTL", "int", 43200, 300, 604800),
    ("panel_refresh", "PF_PANEL_REFRESH", "int", 10, 5, 120),
    ("log_limit", "PF_LOG_LIMIT", "int", 200, 50, 2000),
    ("http_timeout", "PF_HTTP_TIMEOUT", "int", 18, 5, 60),
    ("send_interval", "PF_SEND_INTERVAL", "float", 1.2, 0.5, 30.0),
    ("max_pending", "PF_MAX_PENDING", "int", 100, 10, 500),
    ("allow_private_urls", "PF_ALLOW_PRIVATE_URLS", "bool", False, None, None),
    ("dmit_stockping_base", "PF_DMIT_STOCKPING_BASE", "url", "https://stockping.meowvps.com/v1/", None, None),
    ("dmit_backup_url", "PF_DMIT_BACKUP_URL", "url", "https://stock.qixi.me/api/state", None, None),
    ("dmit_news_rss", "PF_DMIT_NEWS_RSS", "url", "https://dmit.news/feed.xml", None, None),
    ("ppf_official_url", "PF_PPF_OFFICIAL_URL", "url", "https://www.ppflight.com/api/public/v1/stock", None, None),
    ("nodeseek_rss", "PF_NODESEEK_RSS", "url", "https://rss.nodeseek.com/", None, None),
    ("notify_style", "PF_NOTIFY_STYLE", "choice", "card", ("card", "detail"), None),
    ("notify_soldout", "PF_NOTIFY_SOLDOUT", "bool", True, None, None),
    ("restock_cooldown", "PF_RESTOCK_COOLDOWN", "int", 60, 0, 86400),
    ("quiet_hours", "PF_QUIET_HOURS", "quiet", "", None, None),
    ("quiet_mute_restock", "PF_QUIET_MUTE_RESTOCK", "bool", False, None, None),
    ("health_alert", "PF_HEALTH_ALERT", "bool", True, None, None),
]

SPEC_BY_KEY = {item[0]: item for item in SPEC}


def parse_bool(raw):
    if type(raw) is bool:
        return raw
    if isinstance(raw, str):
        val = raw.strip().lower()
        if val in ("1", "true", "yes", "on"):
            return True
        if val in ("0", "false", "no", "off", ""):
            return False
    raise c.Problem("布尔配置项应为 true 或 false")


def validate_value(key, val):
    if key not in SPEC_BY_KEY:
        raise c.Problem("未知配置项：" + str(key))
    _, env_name, kind, _, lo, hi = SPEC_BY_KEY[key]
    if kind == "bool":
        return parse_bool(val)
    if kind == "int":
        if type(val) is bool:
            raise c.Problem(f"{env_name} 应为整数")
        try:
            n = int(str(val).strip()) if isinstance(val, str) else val
        except ValueError:
            raise c.Problem(f"{env_name} 应为整数") from None
        if type(n) is not int or not lo <= n <= hi:
            raise c.Problem(f"{env_name} 范围应为 {lo} 至 {hi}")
        return n
    if kind == "float":
        if type(val) is bool:
            raise c.Problem(f"{env_name} 应为数字")
        try:
            f = float(val)
        except (ValueError, TypeError):
            raise c.Problem(f"{env_name} 应为数字") from None
        if not lo <= f <= hi:
            raise c.Problem(f"{env_name} 范围应为 {lo} 至 {hi}")
        return round(f, 2)
    if kind == "url":
        if not isinstance(val, str):
            raise c.Problem(f"{env_name} 应为有效网址")
        s = val.strip()
        u = urlsplit(s)
        if u.scheme not in ("http", "https") or not u.hostname or u.username or len(s) > 700:
            raise c.Problem(f"{env_name} 应为有效的 http/https 地址")
        if key == "dmit_stockping_base" and not s.endswith("/"):
            s += "/"
        return s
    if kind == "choice":
        s = str(val or "").strip().lower()
        if s not in lo:
            raise c.Problem(f"{env_name} 应为 {' / '.join(lo)}")
        return s
    if kind == "quiet":
        import re
        s = str(val or "").strip()
        if not s:
            return ""
        m = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)", s)
        if not m:
            raise c.Problem(f"{env_name} 格式应为 HH:MM-HH:MM（如 23:00-07:00）或留空")
        sh, sm, eh, em = map(int, m.groups())
        if sh * 60 + sm == eh * 60 + em:
            raise c.Problem(f"{env_name} 格式应为 HH:MM-HH:MM（如 23:00-07:00）或留空")
        return s
    raise c.Problem("不支持的配置类型：" + kind)


def env_override():
    raw = os.environ.get("PF_ENV_OVERRIDE", "")
    try:
        return parse_bool(raw)
    except c.Problem:
        return False


def server_host():
    return (os.environ.get("PF_HOST") or "0.0.0.0").strip()


def server_port():
    raw = os.environ.get("PF_PORT", "8179").strip()
    try:
        port = int(raw)
    except ValueError:
        raise c.Problem("PF_PORT 应为 1 至 65535 的整数") from None
    if not 1 <= port <= 65535:
        raise c.Problem("PF_PORT 应为 1 至 65535 的整数")
    return port


def env_values():
    out = {}
    for key, env_name, _, _, _, _ in SPEC:
        if env_name in os.environ and os.environ[env_name].strip() != "":
            try:
                out[key] = validate_value(key, os.environ[env_name])
            except c.Problem:
                continue
    return out


def _load_web(root):
    path = Path(root) / "settings.json"
    if not path.exists():
        return {}
    try:
        raw = c.load(path)
        if not isinstance(raw, dict):
            return {}
    except (OSError, ValueError, TypeError):
        return {}
    out = {}
    for key, val in raw.items():
        if key in SPEC_BY_KEY:
            try:
                out[key] = validate_value(key, val)
            except c.Problem:
                continue
    return out


def resolve(root):
    """Return (effective_values, meta) respecting PF_ENV_OVERRIDE."""
    envs = env_values()
    web = _load_web(root)
    locked = env_override()
    values = {}
    meta = {}
    for key, env_name, kind, default, lo, hi in SPEC:
        if locked and key in envs:
            val, src = envs[key], "env_locked"
        elif key in web:
            val, src = web[key], "web"
        elif key in envs:
            val, src = envs[key], "env"
        else:
            val, src = default, "default"
        values[key] = val
        meta[key] = dict(env=env_name, source=src, default=default, kind=kind, min=lo, max=hi)
    return values, meta


def save_web(root, patch):
    if not isinstance(patch, dict):
        raise c.Problem("配置格式不正确")
    envs = env_values()
    locked = env_override()
    current = _load_web(root)
    for key, raw in patch.items():
        if key not in SPEC_BY_KEY:
            continue
        if locked and key in envs:
            env_name = SPEC_BY_KEY[key][1]
            cur_env = envs[key]
            try:
                parsed = validate_value(key, raw)
            except c.Problem:
                parsed = None
            if parsed != cur_env:
                raise c.Problem(f"{env_name} 已由环境变量锁定（PF_ENV_OVERRIDE=true），请先在容器环境修改")
            continue
        current[key] = validate_value(key, raw)
    path = Path(root) / "settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    c.put(path, current)
    return resolve(root)


def reset_web(root):
    path = Path(root) / "settings.json"
    path.unlink(missing_ok=True)
    return resolve(root)


def compose_env_snippet(values):
    lines = [
        "environment:",
        "  # 初始化凭据（仅在数据卷为空时自动写入，不会覆盖已有配置）",
        '  # PF_ADMIN_PASSWORD: "请改为至少12位强密码"',
        '  # PF_TG_TOKEN: "123456:your-bot-token"',
        '  # PF_TG_CHAT_ID: "123456789"',
        '  # 多机器人示例（覆盖上面单机器人初始化）：',
        '  # PF_BOTS_JSON: \'[{"id":"bot_ns","label":"1号·论坛","token":"...","chat_id":123},{"id":"bot_stock","label":"2号·补货","token":"...","chat_id":456}]\'',
        '  # PF_ENV_OVERRIDE: "false"  # 设为 true 可强制锁定以下环境变量',
    ]
    for key, env_name, kind, _, _, _ in SPEC:
        val = values.get(key)
        if kind == "bool":
            rendered = "true" if val else "false"
        else:
            rendered = str(val)
        lines.append(f'  {env_name}: "{rendered}"')
    return "\n".join(lines)
