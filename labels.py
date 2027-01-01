import json
import re
import subprocess
import sys
import threading
from urllib.parse import parse_qs,urlsplit,quote
import core as c

_CLASSIFY_LOCK = threading.Lock()
_CLASSIFY_CACHE = {}

CITIES={"LAX":"美国洛杉矶","HKG":"中国香港","TYO":"日本东京"}
NETWORKS={"PRO":"Pro 精品线路 · 大陆优化","EB":"EB 宽带优化 · 尽力路由","T1":"T1 国际线路 · Tier 1"}
# 官网定价页 2026-12-27。空 PID 表示只核对到型号。
OFFICIAL={
    "HKG.AN5.EB.GIANT": "160",
    "HKG.AN5.EB.LARGE": "159",
    "HKG.AN5.EB.MEDIUM": "158",
    "HKG.AN5.EB.MICRO": "157",
    "HKG.AN5.EB.MINI": "156",
    "HKG.AN5.PRO.GIANT": "129",
    "HKG.AN5.PRO.LARGE": "128",
    "HKG.AN5.PRO.MEDIUM": "127",
    "HKG.AN5.PRO.MICRO": "126",
    "HKG.AN5.PRO.MINI": "125",
    "HKG.AS3.EB.MEDIUM": "214",
    "HKG.AS3.EB.MICRO": "213",
    "HKG.AS3.EB.MINI": "212",
    "HKG.AS3.EB.STARTER": "211",
    "HKG.AS3.EB.TINY": "210",
    "HKG.AS3.PRO.MEDIUM": "269",
    "HKG.AS3.PRO.MICRO": "268",
    "HKG.AS3.PRO.MINI": "267",
    "HKG.AS3.PRO.STARTER": "266",
    "HKG.AS3.PRO.TINY": "265",
    "HKG.AS3.T1.GIANT": "204",
    "HKG.AS3.T1.LARGE": "203",
    "HKG.AS3.T1.MEDIUM": "202",
    "HKG.AS3.T1.MICRO": "201",
    "HKG.AS3.T1.MINI": "200",
    "HKG.AS3.T1.STARTER": "199",
    "HKG.AS3.T1.TINY": "198",
    "HKG.AS3.T1.WEE": "197",
    "LAX.AN4.EB.GIANT": "",
    "LAX.AN4.EB.LARGE": "",
    "LAX.AN4.EB.MEDIUM": "",
    "LAX.AN4.EB.MICRO": "",
    "LAX.AN4.EB.MINI": "",
    "LAX.AN4.PRO.GIANT": "",
    "LAX.AN4.PRO.LARGE": "",
    "LAX.AN4.PRO.MEDIUM": "",
    "LAX.AN4.PRO.MICRO": "",
    "LAX.AN4.PRO.MINI": "",
    "LAX.AN5.EB.GIANT": "196",
    "LAX.AN5.EB.LARGE": "195",
    "LAX.AN5.EB.MEDIUM": "194",
    "LAX.AN5.EB.MICRO": "193",
    "LAX.AN5.EB.MINI": "192",
    "LAX.AN5.PRO.GIANT": "98",
    "LAX.AN5.PRO.LARGE": "61",
    "LAX.AN5.PRO.MEDIUM": "82",
    "LAX.AN5.PRO.MICRO": "81",
    "LAX.AN5.PRO.MINI": "58",
    "LAX.AN5.T1.G12C24G": "174",
    "LAX.AN5.T1.G16C32G": "175",
    "LAX.AN5.T1.G2C4G": "234",
    "LAX.AN5.T1.G4C8G": "235",
    "LAX.AN5.T1.G8C16G": "236",
    "LAX.AN5.T1.V12C24G": "173",
    "LAX.AN5.T1.V2C2G": "169",
    "LAX.AN5.T1.V2C4G": "170",
    "LAX.AN5.T1.V4C4G": "171",
    "LAX.AN5.T1.V4C8G": "180",
    "LAX.AN5.T1.V8C16G": "172",
    "LAX.AS3.EB.MEDIUM": "264",
    "LAX.AS3.EB.MICRO": "263",
    "LAX.AS3.EB.MINI": "262",
    "LAX.AS3.EB.POCKET": "260",
    "LAX.AS3.EB.STARTER": "261",
    "LAX.AS3.EB.TINY": "259",
    "LAX.AS3.PRO.MEDIUM": "258",
    "LAX.AS3.PRO.MICRO": "257",
    "LAX.AS3.PRO.MINI": "256",
    "LAX.AS3.PRO.POCKET": "254",
    "LAX.AS3.PRO.STARTER": "255",
    "LAX.AS3.PRO.TINY": "253",
    "LAX.AS3.T1.MICRO": "274",
    "LAX.AS3.T1.MINI": "273",
    "LAX.AS3.T1.STARTER": "272",
    "LAX.AS3.T1.TINY": "271",
    "LAX.AS3.T1.WEE": "270",
    "TYO.AS3.PRO.GIANT": "144",
    "TYO.AS3.PRO.LARGE": "143",
    "TYO.AS3.PRO.MEDIUM": "142",
    "TYO.AS3.PRO.MICRO": "141",
    "TYO.AS3.PRO.MINI": "140",
    "TYO.AS3.PRO.STARTER": "139",
    "TYO.AS3.PRO.TINY": "138",
    "TYO.AS3.T1.GIANT": "229",
    "TYO.AS3.T1.LARGE": "136",
    "TYO.AS3.T1.MEDIUM": "135",
    "TYO.AS3.T1.MICRO": "134",
    "TYO.AS3.T1.MINI": "133",
    "TYO.AS3.T1.STARTER": "132",
    "TYO.AS3.T1.TINY": "131",
    "TYO.AS3.T1.WEE": "228"
}


# 常见特价/活动系列已知型号与 PID（官网常规价格页通常不展示，用于中文线路与 PID 核对）。
SPECIAL_OFFICIAL={
    "HKG.AS3.EB.WEE": "209",
    "HKG.PRO.LOKMACHAU": "187",
    "HKG.PRO.MONGKOK": "217",
    "HKG.PRO.TSUENWAN": "233",
    "HKG.PRO.VICTORIA": "178",
    "LAX.EB.CORONA": "218",
    "LAX.EB.FONTANA": "219",
    "LAX.EB.INTRO": "231",
    "LAX.EB.WEE": "188",
    "LAX.PRO.IRVINE": "181",
    "LAX.PRO.MALIBU": "186",
    "LAX.PRO.PALMSPRING": "182",
    "LAX.PRO.WEE": "183",
    "TYO.PRO.SHINAGAWA": "179",
}


def parse_official_pricing(raw):
    """离线解析用户从浏览器保存的 DMIT 官网定价页 HTML，提取型号与 PID 映射。"""
    text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
    found = {}
    # 兼容 cart.php?a=add&pid=123 与紧邻型号文本的多种常见 HTML 结构
    model_re = re.compile(r"\b(?:LAX|HKG|TYO)\.(?:(?:AN[45]|AS3)\.)?(?:PRO|EB|T1)\.[A-Z0-9_-]{2,20}\b", re.I)
    for m in re.finditer(r"cart\.php\?[^\"'<>]*?\bpid=([0-9]{1,9})\b", text, re.I):
        pid = m.group(1)
        before = model_re.findall(text[max(0, m.start() - 600):m.start()])
        if before:
            found[before[-1].upper()] = pid
        else:
            after = model_re.findall(text[m.end():min(len(text), m.end() + 200)])
            if after:
                found[after[0].upper()] = pid
    for name in model_re.findall(text):
        found.setdefault(name.upper(), "")
    return dict(sorted(found.items()))


def diff_official(parsed):
    """对比离线解析结果与内置 OFFICIAL 映射表，返回新增、PID 变更与仅存在于旧表的条目。"""
    added, changed, removed = {}, {}, []
    for k, v in parsed.items():
        if k not in OFFICIAL:
            added[k] = v
        elif v and OFFICIAL[k] != v:
            changed[k] = (OFFICIAL[k], v)
    for k in OFFICIAL:
        if k not in parsed:
            removed.append(k)
    return dict(added=added, changed=changed, removed=removed)


def validate(s):
    for k,name in [('allow_re','包含'),('deny_re','排除')]:
        pattern=s.get(k,'')
        if not isinstance(pattern,str) or len(pattern)>180:
            raise c.Problem(name+'正则最多 180 个字符')
        try:
            re.compile(pattern,re.I)
        except (re.error,OverflowError,RecursionError) as exc:
            raise c.Problem(name+'正则有误，位置 '+str(getattr(exc,'pos','未知'))) from None


def classify(s,rows):
    if s.get('mode')!='custom':
        return
    patterns=[s.get('allow_re',''),s.get('deny_re','')]
    if not any(patterns):
        return
    key=(patterns[0],patterns[1],tuple(p['title'] for p in rows))
    with _CLASSIFY_LOCK:
        cached=_CLASSIFY_CACHE.get(key)
    if cached is not None:
        for p,value in zip(rows,cached):
            p['filter_reason']=['','未命中包含正则','命中排除正则'][value]
        return
    # Run untrusted expressions in a bounded helper, never in the monitor thread.
    program="""import sys,json,re
patterns,names=json.load(sys.stdin)
yes,no=[re.compile(x,re.I) if x else None for x in patterns]
print(json.dumps([2 if no and no.search(n) else 1 if yes and not yes.search(n) else 0 for n in names]))"""
    try:
        r=subprocess.run([sys.executable,'-I','-S','-c',program],
            input=json.dumps([patterns,[p['title'] for p in rows]]).encode(),
            capture_output=True,timeout=2,check=True)
    except (subprocess.TimeoutExpired,subprocess.CalledProcessError):
        raise c.Problem('正则执行超时或失败，请简化表达式') from None
    result=json.loads(r.stdout)
    with _CLASSIFY_LOCK:
        if len(_CLASSIFY_CACHE)>=32:
            _CLASSIFY_CACHE.clear()
        _CLASSIFY_CACHE[key]=result
    for p,value in zip(rows,result):
        p['filter_reason']=['','未命中包含正则','命中排除正则'][value]


def decorate(p):
    name=p['title']
    parts=name.upper().split('.')
    loc=parts[0]
    net=next((x for x in parts[1:] if x in NETWORKS),'')
    hw=next((x for x in parts[1:] if x in ('AS3','AN4','AN5')),'')
    label=NETWORKS.get(net,'线路待核实')
    if loc=='LAX':
        label={'PRO':'Pro 精品线路 · CN2 GIA','EB':'EB 大陆优化 · CMIN2 尽力路由'}.get(net,label)
    key=name.upper()
    ref=OFFICIAL.get(key)
    special=False
    if ref is None and key in SPECIAL_OFFICIAL:
        ref=SPECIAL_OFFICIAL[key]
        special=True
    if ref is None:
        source='按型号推断'
    elif not ref:
        source='官网同名 · PID 待核'
    elif ref==p['id']:
        source='特价系列 · PID 一致' if special else '官网型号与 PID 一致'
    else:
        source='PID 不同 · 待核实'
    if ref is None or (ref and ref!=p['id']):
        label={'PRO':'Pro 精品线路（推断）','EB':'EB 宽带优化（推断）','T1':'T1 国际线路（推断）'}.get(net,'线路待核实')
    p['network']=net or 'OTHER'
    tags=[CITIES.get(loc,'地区待核实'),label]
    if hw:
        tags.append(hw)
    elif p['region']=='SPECIAL' or special:
        tags.append('特价系列')
    p['tags']=tags
    p['mapping']=source
    p['body']+=' '+' '.join(tags)+' '+p.get('specs','')
    return p


GENERIC_REGIONS = [
    ("HKG", "香港", ("hkg",), ("hong kong", "hongkong", "香港", "hk.")),
    ("TYO", "东京", ("tyo", "nrt"), ("tokyo", "东京", "jp.")),
    ("OSA", "大阪", ("osa", "kix"), ("osaka", "大阪")),
    ("SIN", "新加坡", ("sin", "sgp"), ("singapore", "新加坡", "sg.")),
    ("LAX", "洛杉矶", ("lax",), ("los angeles", "losangeles", "洛杉矶")),
    ("SJC", "圣何塞", ("sjc",), ("san jose", "sanjose", "圣何塞")),
    ("SEA", "西雅图", ("sea",), ("seattle", "西雅图")),
    ("NYC", "纽约", ("nyc", "ewr"), ("new york", "newyork", "纽约")),
    ("DAL", "达拉斯", ("dal",), ("dallas", "达拉斯")),
    ("MIA", "迈阿密", ("mia",), ("miami", "迈阿密")),
    ("FRA", "法兰克福", ("fra",), ("frankfurt", "法兰克福")),
    ("AMS", "阿姆斯特丹", ("ams",), ("amsterdam", "阿姆斯特丹")),
    ("LON", "伦敦", ("lon", "lhr"), ("london", "伦敦")),
    ("SEL", "首尔", ("sel", "icn"), ("seoul", "首尔")),
    ("TPE", "台北", ("tpe",), ("taipei", "taiwan", "台北", "台湾")),
    ("SYD", "悉尼", ("syd",), ("sydney", "悉尼")),
    ("YYZ", "多伦多", ("yyz",), ("toronto", "多伦多")),
    ("CDG", "巴黎", ("cdg",), ("paris", "巴黎")),
]

GENERIC_ROUTES = [
    ("CN2 GIA", ("cn2 gia", "cn2-gia", "cn2gia")),
    ("CN2", ("cn2",)),
    ("CMIN2", ("cmin2",)),
    ("AS9929", ("as9929", "9929")),
    ("AS4837", ("as4837", "4837")),
    ("SoftBank", ("softbank", "软银")),
    ("IIJ", ("iij",)),
    ("BGP", ("bgp",)),
    ("EPYC", ("epyc",)),
    ("NVMe", ("nvme",)),
]


def enrich_generic(p):
    """Enrich generic StockPing products with Chinese city and route/hardware tags."""
    hay = " ".join(str(p.get(k) or "") for k in ("title", "network", "region", "specs", "body")).lower()
    tags = list(p.get("tags") or [])
    existing_lower = {t.lower() for t in tags}

    def add_tag(tag):
        if tag and tag.lower() not in existing_lower:
            tags.append(tag)
            existing_lower.add(tag.lower())

    for code, city, short_codes, phrases in GENERIC_REGIONS:
        if any(ph in hay for ph in phrases) or (
            short_codes and re.search(r"\b(?:" + "|".join(re.escape(sc) for sc in short_codes) + r")\b", hay)
        ):
            p["region"] = code
            add_tag(city)
            break

    matched_gia = False
    for label, keys in GENERIC_ROUTES:
        if label == "CN2" and matched_gia:
            continue
        if any(k in hay for k in keys):
            if label == "CN2 GIA":
                matched_gia = True
            add_tag(label)

    p["tags"] = tags
    extra_text = " ".join(tags)
    if extra_text and extra_text not in (p.get("body") or ""):
        p["body"] = (str(p.get("body") or "") + " " + extra_text).strip()
    return p


def read_json(raw,stamp):
    d=json.loads(raw)
    if d.get('ok') is not True or not d.get('items') or len(d['items'])!=d.get('count'):
        raise c.Problem('第三方套餐列表不完整，保留上次库存')
    plans={}
    for x in d['items'].values():
        pid=parse_qs(urlsplit(x.get('buy_link') or '').query).get('pid',[''])[0]
        name=(x.get('name') or '').strip()[:120]
        if not re.fullmatch('[0-9]{1,9}',pid) or pid in plans or not name or type(x.get('in_stock'))!=bool:
            raise c.Problem('库存编号或状态异常，本次不更新')
        def field(key):
            return ' '.join(str(x.get(key) or '待核实').split())[:70]
        price=field('price').replace(' USD','')
        region='SPECIAL' if len(name.split('.'))==3 else name.split('.')[0].upper()
        specs=f"{field('cpu')} · {field('memory')} 内存 · {field('disk')} 硬盘"
        bw=re.sub(r'\s*@\s*',' / ',field('bandwidth'))
        plans[pid]=dict(id=pid,title=name,price=price,available=x['in_stock'],
            date=stamp,checked=field('last_checked'),region=region,specs=specs,traffic=bw,
            body=f"{region} PID {pid} {price} {bw}",link="https://www.dmit.io/cart.php?a=add&pid="+pid)
    return list(plans.values())


# PPFlight direct product IDs, checked against the public catalog at www.ppflight.us.
PPF_PRODUCTS = {
    "US.LAX02 LITE S2":56, "US.LAX02 LITE M2":57, "US.LAX02 LITE L2":58,
    "US.LAX02 PLUS S2":59, "US.LAX02 PLUS M2":60, "US.LAX02 PLUS L2":61,
    "US.LAX02 GLIDE S3":70, "US.LAX02 GLIDE M3":71, "US.LAX02 GLIDE L3":72,
    "US.LAX02 LIFT S3":73, "US.LAX02 LIFT S3+":74, "US.LAX02 LIFT M3":75,
    "US.LAX02 LIFT L3":76, "US.LAX02 LIFT XL3":77,
    "US.LAX01 边角料 S":83, "US.LAX01 边角料 M":84, "US.LAX01 边角料 L":85,
}


def ppf_pid(name,line,price):
    key=" ".join(name.upper().split())
    if key=="SG.JH01 CORE S":
        if (line.upper()=="OVH" and price.get("currency")=="USD" and
                price.get("cycle")=="year" and str(price.get("amount")) in ("48.6","48.60")):
            return 90
        return None
    return PPF_PRODUCTS.get(key)


def read_ppf(raw,stamp):
    import datetime as dt
    data=json.loads(raw)
    products=data.get("products")
    if not isinstance(products,list) or not products or len(products)!=data.get("count"):
        raise c.Problem("PPF 套餐清单不完整，保留上次记录")
    rows={}
    for x in products:
        key=x.get("id","")
        name=(x.get("name") or "").strip()[:120]
        active=x.get("in_stock")
        if (x.get("merchant")!="ppf" or not key.startswith("ppf:") or key in rows
                or not name or type(active)!=bool
                or x.get("status")!=("in_stock" if active else "sold_out")):
            raise c.Problem("PPF 型号或库存标记异常，本轮跳过")
        region=name.split()[0].upper()
        city="美国洛杉矶" if region.startswith("US.LAX") else "新加坡" if region.startswith("SG.") else region
        line=(x.get("line") or "未标注")[:70]
        route={"SCRAP":"边角料 · 线路未标注","OVH":"OVH 网络",
               "CN2-GIA":"电信 CN2 GIA","CN2/CUGVIP/CMIN2":"CN2 / 联通 CUGVIP / 移动 CMIN2",
               "9929CMIN2/CUGVIP/CMIN2":"9929CMIN2 / 联通 CUGVIP / 移动 CMIN2"}.get(line,line)
        tags=[city,region,route]
        spec=x.get("spec") or {}
        ram=spec.get("ram_mb")
        mem=(f"{ram//1024}GB" if ram%1024==0 else f"{ram}MB") if isinstance(ram,int) and ram>0 else "未知"
        details=f"{spec.get('cpu') or '?'} 核 · {mem} 内存 · {spec.get('disk_gb') or '?'}GB {spec.get('disk_type') or '硬盘'}"
        traffic="不限流量" if spec.get('traffic_unlimited') else f"{spec.get('traffic_gb') or '?'}GB/月"
        traffic+=f" / {spec.get('port_mbps') or '?'}Mbps"
        price=(x.get('price') or {}).get('text') or '价格待核实'
        try:
            when=dt.datetime.fromisoformat(x['last_checked'])
            if not when.tzinfo:
                raise ValueError()
            checked=when.astimezone(dt.timezone(dt.timedelta(hours=8))).strftime('%m-%d %H:%M:%S')
        except (ValueError,TypeError,KeyError):
            checked='未知'
        pid=ppf_pid(name,line,x.get("price") or {})
        # Official catalog uses client-side filters. A text fragment only targets visible cards.
        card=" ".join(name.split()[1:])
        link="https://www.ppflight.com/buy?locale=zh_CN#:~:text="+quote(card,safe="") if pid and card else ""
        rows[key]=dict(id=key,title=name,region=region,network=line,tags=tags,price=price,pid=pid,
            available=active,specs=details,traffic=traffic,checked=checked,date=stamp,
            mapping='StockPing 第三方数据',link=link,
            body=' '.join(tags+[line,details,traffic,price]))
    return list(rows.values())


if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='sync':
        from pathlib import Path
        parsed=parse_official_pricing(Path(sys.argv[2]).read_bytes())
        diff=diff_official(parsed)
        print(json.dumps(dict(parsed_count=len(parsed),**diff),ensure_ascii=False,indent=2))
    else:
        sys.exit('用法: python labels.py sync <官网定价页.html>')
