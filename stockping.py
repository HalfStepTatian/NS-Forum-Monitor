"""StockPing event transport and catalog reconciliation. No credentials required."""
import datetime as dt
import json
import email.utils
import urllib.parse
import queue
import random
import re
import threading
import time
import urllib.request
import urllib.error

import core as c
import labels
import watch as w

BASE = 'https://stockping.meowvps.com/v1/'
BACKUP = w.DMIT + 'api/state'


def stamp(value):
    t = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    if not t.tzinfo:
        raise ValueError('timezone required')
    return t.astimezone(w.TZ)


POPULAR_MERCHANTS = [
    {"id": "dmit", "name": "DMIT"},
    {"id": "ppf", "name": "PPFlight"},
    {"id": "vps", "name": "V.PS"},
    {"id": "bwh", "name": "BandwagonHost (搬瓦工)"},
    {"id": "gomami", "name": "GoMami"},
    {"id": "spartan", "name": "SpartanHost (斯巴达)"},
    {"id": "racknerd", "name": "RackNerd"},
    {"id": "misaka", "name": "Misaka"},
    {"id": "greencloud", "name": "GreenCloud"},
    {"id": "akile", "name": "Akile"},
    {"id": "lisahost", "name": "LisaHost"},
    {"id": "zgovps", "name": "ZgoVPS"},
    {"id": "buyvm", "name": "BuyVM"},
    {"id": "vmiss", "name": "VMISS"},
    {"id": "cloudcone", "name": "CloudCone"},
    {"id": "hostdare", "name": "HostDare"},
    {"id": "akko", "name": "AkkoCloud"},
    {"id": "cloudsilk", "name": "CloudSilk"},
]
_MERCHANTS_CACHE = (0, [])


def merchant_of(s):
    return s["merchant"] if s.get("type") == "stockping" else s["type"]


def merchants():
    global _MERCHANTS_CACHE
    now = time.monotonic()
    if _MERCHANTS_CACHE[1] and now - _MERCHANTS_CACHE[0] < 600:
        return _MERCHANTS_CACHE[1]
    try:
        data = json.loads(c.request(BASE + "merchants", timeout=8))
        raw = data.get("merchants") or []
        out = [
            {
                "id": str(x["id"]),
                "name": str(x.get("name") or x["id"]),
                "products": int(x.get("products") or 0),
                "in_stock": int(x.get("in_stock") or 0),
            }
            for x in raw
            if x.get("id") and re.fullmatch(r"[a-z0-9_-]{1,32}", str(x["id"]))
        ]
        if out:
            out.sort(key=lambda x: (-x["products"], x["id"]))
            _MERCHANTS_CACHE = (now, out)
            return out
    except Exception:
        pass
    return list(POPULAR_MERCHANTS)


def normalize(s, products):
    if s['type'] == 'ppf':
        return w.read_site(s, json.dumps(dict(count=len(products),products=products)).encode())
    if s['type'] == 'stockping':
        m = merchant_of(s)
        rows = []
        seen = set()
        for x in products:
            raw_id = str(x.get('id') or '')
            pid = raw_id.removeprefix(m + ':')
            name = str(x.get('name') or '').strip()[:140]
            if (not name or x.get('merchant') != m or not raw_id.startswith(m + ':')
                    or pid in seen or type(x.get('in_stock')) != bool
                    or x.get('status') != ('in_stock' if x['in_stock'] else 'sold_out')):
                raise c.Problem(f'StockPing {m} 数据不完整')
            seen.add(pid)
            spec = x.get('spec') or {}
            ram = spec.get('ram_mb') or 0
            mem = (f'{ram//1024}GB' if ram % 1024 == 0 else f'{ram}MB') if ram else '?'
            specs = x.get('spec_text') or f"{spec.get('cpu') or '?'}C/{mem}/{spec.get('disk_gb') or '?'}GB"
            traffic = '不限流量' if spec.get('traffic_unlimited') else f"{spec.get('traffic_gb') or '?'}GB/月"
            traffic += f" / {spec.get('port_mbps') or '?'}Mbps"
            price = (x.get('price') or {}).get('text') or '价格待核实'
            checked_dt = stamp(x['last_checked'])
            qty = x.get('stock_qty')
            qty_text = '不限库存' if x.get('unlimited') else (f'余量 {qty}' if isinstance(qty, int) and qty >= 0 else '')
            last_change = ''
            if x.get('last_change'):
                try:
                    last_change = stamp(x['last_change']).strftime('%m-%d %H:%M')
                except (ValueError, TypeError):
                    last_change = ''
            line = str(x.get('line') or '').strip()[:60]
            mname = str(x.get('merchant_name') or s.get('name') or m).strip()[:40]
            link = str(x.get('url') or '').strip()
            if not link.startswith(('https://', 'http://')):
                link = ''
            tags = [mname] + ([line] if line else [])
            region = (name.split('.')[0] if '.' in name else name.split()[0]).upper()[:16]
            p = dict(id=pid, title=name, price=price, available=x['in_stock'], date=w.now(),
                     checked=checked_dt.strftime('%m-%d %H:%M:%S'), observed=checked_dt.timestamp(),
                     region=region, network=line or 'DEFAULT', specs=specs, traffic=traffic,
                     qty_text=qty_text, last_change=last_change, merchant_name=mname,
                     tags=tags, mapping='StockPing 实时库存', source='StockPing',
                     body=f'{mname} {region} {line} PID {pid} {price} {specs} {traffic}',
                     link=link)
            labels.enrich_generic(p)
            rows.append(p)
        labels.classify(s, rows)
        return rows
    rows = []
    seen = set()
    for x in products:
        pid = x['id'].removeprefix('dmit:')
        name = x['name'].strip()[:120]
        if (not name or x.get('merchant')!='dmit' or not re.fullmatch(r'dmit:[0-9]{1,9}',x['id'])
                or pid in seen or type(x['in_stock'])!=bool or
                x['status']!=('in_stock' if x['in_stock'] else 'sold_out')):
            raise c.Problem('StockPing DMIT 数据不完整')
        seen.add(pid)
        spec=x.get('spec') or {}
        ram=spec.get('ram_mb') or 0
        mem=(f'{ram//1024}GB' if ram%1024==0 else f'{ram}MB') if ram else '?'
        specs=f"{spec.get('cpu') or '?'} 核 · {mem} 内存 · {spec.get('disk_gb') or '?'}GB {spec.get('disk_type') or '硬盘'}"
        traffic='不限流量' if spec.get('traffic_unlimited') else f"{spec.get('traffic_gb') or '?'}GB/月"
        traffic+=f" / {spec.get('port_mbps') or '?'}Mbps"
        price=(x.get('price') or {}).get('text') or '价格待核实'
        region='SPECIAL' if len(name.split('.'))==3 else name.split('.')[0].upper()
        checked_dt=stamp(x['last_checked'])
        qty=x.get('stock_qty')
        qty_text='不限库存' if x.get('unlimited') else (f'余量 {qty}' if isinstance(qty,int) and qty>=0 else '')
        last_change=''
        if x.get('last_change'):
            try:
                last_change=stamp(x['last_change']).strftime('%m-%d %H:%M')
            except (ValueError,TypeError):
                last_change=''
        p=dict(id=pid,title=name,price=price,available=x['in_stock'],date=w.now(),
               checked=checked_dt.strftime('%m-%d %H:%M:%S'),observed=checked_dt.timestamp(),
               region=region,specs=specs,traffic=traffic,qty_text=qty_text,last_change=last_change,
               body=f'{region} PID {pid} {price} {traffic}',
               link='https://www.dmit.io/cart.php?a=add&pid='+pid)
        labels.decorate(p)
        p['mapping']='StockPing · '+p['mapping']
        rows.append(p)
    labels.classify(s,rows)
    return rows


PPF_URL = 'https://www.ppflight.com/api/public/v1/stock'


def by_pid(p):
    if not p.get('pid'):
        return None
    return dict(p, id=str(p['pid']), body=p['body']+f" PID {p['pid']}")


def migrate_ppf(state):
    """Only migrate the old StockPing key when its historical PID is known."""
    stock=state.get('stock',{})
    changed=False
    for key in list(stock):
        if not key.startswith('ppf:'):
            continue
        name=key[4:].upper()
        pid=90 if name=='SG.JH01 CORE S' else labels.PPF_PRODUCTS.get(name)
        if pid:
            stock.setdefault(str(pid),stock.pop(key))
            changed=True
    return changed


def official_rows(data,meta):
    if (data.get('schema')!='ppflight.public-stock.v1' or type(data.get('sales_open'))!=bool
            or not isinstance(data.get('data'),list) or not data['data']):
        raise c.Problem('官方库存响应无效')
    checked=stamp(data['updated_at'])
    rows={}
    for x in data['data']:
        pid=x['pid']
        key=str(pid)
        name=x['name'].strip()
        region=x['region'].strip()
        status=x['state']
        if (type(pid)!=int or pid<=0 or key in rows or not name or not region
                or status not in ('available','sold_out','temporarily_unavailable')
                or type(x['available'])!=bool or (status=='available')!=x['available']):
            raise c.Problem('官方 PID 或库存字段异常')
        title=region+' '+name
        active=data['sales_open'] and x['available']
        extra=meta.get(key)
        if extra and extra['title'].casefold()==title.casefold():
            p=dict(extra)
            mapping='PPF 官方库存 · StockPing 配置'
        else:
            city='美国洛杉矶' if region.startswith('US.LAX') else '新加坡' if region.startswith('SG.') else region
            p=dict(pid=pid,id=key,region=region,network='待核实',tags=[city,region,'线路待核实'],
                   price='价格待核实',specs='配置待核实',traffic='待核实',
                   body=f'{city} {region} PID {pid}',
                   link='https://www.ppflight.com/buy?locale=zh_CN#:~:text='+urllib.parse.quote(name,safe=''))
            mapping='PPF 官方库存 · 暂无匹配配置'
        p.update(title=title,available=active,source='PPF 官方',mapping=mapping,
                 checked=checked.strftime('%m-%d %H:%M:%S'),observed=checked.timestamp(),
                 stale=status=='temporarily_unavailable',date=w.now())
        rows[key]=p
    return list(rows.values())


class PPFSource:
    """Share one rate budget across polling, rule previews and manual refresh."""
    def __init__(self):
        self.lock=threading.Lock()
        self.next_poll=self.next_meta=0
        self.etag=''
        self.data=None
        self.meta={}
        self.error=''

    def refresh(self):
        now=time.monotonic()
        if now<self.next_poll:
            return
        self.next_poll=now+15
        headers={'Accept':'application/json','User-Agent':'Pathfinder/3.0'}
        if self.etag:
            headers['If-None-Match']=self.etag
        try:
            req=urllib.request.Request(PPF_URL,headers=headers)
            with urllib.request.urlopen(req,timeout=6) as response:
                data=json.loads(response.read(524288))
                official_rows(data,{})
                when=stamp(data['updated_at']).timestamp()
                if not -30<=time.time()-when<=90 or (self.data and when<stamp(self.data['updated_at']).timestamp()):
                    raise c.Problem('官方快照过期或时间回退')
                self.data,self.etag=data,response.headers.get('ETag','')
        except urllib.error.HTTPError as exc:
            if exc.code in (429,503):
                delay=exc.headers.get('Retry-After','')
                try:
                    wait=int(delay) if delay.isdigit() else email.utils.parsedate_to_datetime(delay).timestamp()-time.time()
                except (ValueError,TypeError,OverflowError):
                    wait=60
                self.next_poll=max(self.next_poll,time.monotonic()+wait)
            if exc.code!=304 or not self.etag or not self.data:
                raise
        self.error=''

    def catalog(self,s):
        with self.lock:
            try:
                self.refresh()
            except Exception as exc:
                self.error=describe(exc)
            warnings=[]
            now=time.monotonic()
            if now>=self.next_meta:
                self.next_meta=now+60
                try:
                    products=json.loads(c.request(BASE+'products?merchant=ppf',timeout=5))
                    items=products['products']
                    if not items or len(items)!=products['count']:
                        raise c.Problem('配置清单不完整')
                    meta={}
                    for x in items:
                        p=by_pid(labels.read_ppf(json.dumps(dict(count=1,products=[x])),w.now())[0])
                        if p and p['id'] not in meta:
                            meta[p['id']]=dict(p,observed=stamp(x['last_checked']).timestamp())
                    if meta:
                        self.meta=meta
                except Exception as exc:
                    warnings.append('StockPing 配置刷新失败 '+describe(exc))
                    self.next_meta=now+15
            if not self.error and self.data:
                rows=official_rows(self.data,self.meta)
                source='PPF 官方 API'
                if not self.data['sales_open']:
                    warnings.append('官方暂停销售')
            else:
                warnings.append('官方接口 '+self.error)
                source='StockPing 备用'
                rows=[dict(p,source=source) for p in self.meta.values()
                      if -30<=time.time()-p['observed']<=90]
                if not rows:
                    raise c.Problem('；'.join(warnings)+' · 无可用快照，等待备用 SSE')
        labels.classify(s,rows)
        return rows,source,'；'.join(warnings)


ppf_source=PPFSource()

DMIT_NEWS_RSS='https://dmit.news/feed.xml'
DMIT_OFFICIAL_PRICING='https://www.dmit.io/pages/pricing'


class DMITSource:
    """Manage StockPing primary feed, backup cross-checking and stale-backup backoff."""
    def __init__(self):
        self.lock=threading.Lock()
        self.backup_retry_after=0
        self.backup_snapshot=[]

    def _read_backup(self,s):
        now=dt.datetime.now(w.TZ)
        items=[]
        for p in w.read_site(s,c.request(BACKUP)):
            p=dict(p)
            p['source']='DMIT 中文网'
            p['mapping']='DMIT 中文网 · '+p['mapping']
            try:
                checked=dt.datetime.strptime(f"{now.year}-{p['checked']}",'%Y-%m-%d %H:%M').replace(tzinfo=w.TZ)
                if checked>now+dt.timedelta(days=1):
                    checked=checked.replace(year=now.year-1)
                fresh=-120 <= (now-checked).total_seconds() <= 600
            except ValueError:
                fresh=False
            if not fresh:
                p['stale']=True
            items.append(p)
        return items

    def catalog(self,s,allow_backoff=False):
        primary,backup={},{}
        warnings=[]
        now_ts=time.time()
        try:
            data=json.loads(c.request(BASE+'products?merchant=dmit'))
            items=data['products']
            if not items or data['count']!=len(items):
                raise c.Problem('套餐列表不完整')
            normed=normalize(s,items)
            stale_primary=0
            for p in normed:
                if not -60 <= now_ts-p['observed'] <= 90:
                    p['stale']=True
                    stale_primary+=1
            if stale_primary==len(normed):
                raise c.Problem('上游检查已过期或服务器时间异常')
            if stale_primary:
                warnings.append(f'StockPing 有 {stale_primary} 款检查滞后')
            primary={p['id']:dict(p,source='StockPing') for p in normed}
        except Exception as exc:
            warnings.append('StockPing '+describe(exc))

        backup_items=[]
        use_cached=False
        with self.lock:
            if allow_backoff and primary and self.backup_snapshot and time.monotonic()<self.backup_retry_after:
                backup_items=[dict(p) for p in self.backup_snapshot]
                use_cached=True
        if not use_cached:
            try:
                backup_items=self._read_backup(s)
                has_fresh=any(not p.get('stale') for p in backup_items)
                with self.lock:
                    if not has_fresh and backup_items:
                        self.backup_snapshot=[dict(p) for p in backup_items]
                        self.backup_retry_after=time.monotonic()+600
                    else:
                        self.backup_snapshot=[]
                        self.backup_retry_after=0
            except Exception as exc:
                warnings.append('DMIT 中文网 '+describe(exc))

        diffs=0
        for p in backup_items:
            pid=p['id']
            if pid in primary:
                if not p.get('stale') and not primary[pid].get('stale') and p['available']!=primary[pid]['available']:
                    primary[pid]['cross_note']=('备用源显示有货' if p['available'] else '备用源显示缺货')+'（双源差异，请以官网为准）'
                    diffs+=1
                continue
            backup[pid]=p

        rows=list(primary.values())+list(backup.values())
        if not any(not p.get('stale') for p in rows):
            raise c.Problem('；'.join(warnings) or '没有新鲜库存数据')

        fresh_backup=sum(not p.get('stale') for p in backup.values())
        stale_backup=sum(bool(p.get('stale')) for p in backup.values())
        if primary:
            source='StockPing'
            if fresh_backup:
                source+=f' + 中文网补充 {fresh_backup} 款'
            elif stale_backup:
                warnings.append(f'备用源滞后（{stale_backup} 款特价仅参考）')
        else:
            source='DMIT 中文网备用'
            if stale_backup:
                warnings.append(f'{stale_backup} 款备用数据过期，暂停变更判断')
        if diffs:
            warnings.append(f'{diffs} 款与备用源存在库存差异')
        return rows,source,'；'.join(warnings)


dmit_source=DMITSource()


def dmit_diagnose():
    """只读检测当前 VPS 到各 DMIT 数据源及官网的连通与拦截状态（不绕过反爬）。"""
    checks=[]
    # 1. StockPing DMIT
    t0=time.monotonic()
    try:
        data=json.loads(c.request(BASE+'products?merchant=dmit',timeout=8))
        items=data.get('products') or []
        now_ts=time.time()
        fresh=sum(-60<=now_ts-stamp(x['last_checked']).timestamp()<=90 for x in items if x.get('last_checked'))
        in_stock=sum(bool(x.get('in_stock')) for x in items)
        checks.append(dict(name='StockPing（主源）',ok=fresh>0,ms=int((time.monotonic()-t0)*1000),
                           detail=f'共 {len(items)} 款 · 新鲜 {fresh} 款 · 有货 {in_stock} 款'))
    except Exception as exc:
        checks.append(dict(name='StockPing（主源）',ok=False,ms=int((time.monotonic()-t0)*1000),detail=describe(exc)))

    # 2. DMIT Official News RSS
    t0=time.monotonic()
    try:
        rows=w.feed(c.request(DMIT_NEWS_RSS,timeout=8),DMIT_NEWS_RSS)
        latest_title=rows[-1]['title'][:60] if rows else '无条目'
        checks.append(dict(name='DMIT 官方公告 RSS',ok=bool(rows),ms=int((time.monotonic()-t0)*1000),
                           detail=f'读取 {len(rows)} 条 · 最新：{latest_title}'))
    except Exception as exc:
        checks.append(dict(name='DMIT 官方公告 RSS',ok=False,ms=int((time.monotonic()-t0)*1000),detail=describe(exc)))

    # 3. DMIT 中文网备用源
    t0=time.monotonic()
    try:
        s=dict(id='diag',type='dmit',url=BACKUP,mode='all',include=[],exclude=[])
        rows=dmit_source._read_backup(s)
        fresh=sum(not p.get('stale') for p in rows)
        note=f'共 {len(rows)} 款 · 新鲜 {fresh} 款' + ('（当前停更/滞后）' if rows and not fresh else '')
        checks.append(dict(name='DMIT 中文网（备用源）',ok=fresh>0,ms=int((time.monotonic()-t0)*1000),detail=note))
    except Exception as exc:
        checks.append(dict(name='DMIT 中文网（备用源）',ok=False,ms=int((time.monotonic()-t0)*1000),detail=describe(exc)))

    # 4. DMIT 官网定价页只读直连检测
    t0=time.monotonic()
    req=urllib.request.Request(DMIT_OFFICIAL_PRICING,headers={'User-Agent':'Pathfinder/3.0'})
    try:
        with urllib.request.urlopen(req,timeout=8) as resp:
            raw=resp.read(262144)
            parsed=labels.parse_official_pricing(raw)
            checks.append(dict(name='DMIT 官网直连检测',ok=True,ms=int((time.monotonic()-t0)*1000),
                               detail=f'HTTP {resp.status} 可访问 · 识别型号 {len(parsed)} 款'))
    except urllib.error.HTTPError as exc:
        cf=exc.headers.get('Server','').lower()=='cloudflare' or bool(exc.headers.get('CF-RAY'))
        mit=exc.headers.get('cf-mitigated','')
        reason=f'HTTP {exc.code}'+(' · Cloudflare 反爬拦截' if cf else '')+(f' ({mit})' if mit else '')
        checks.append(dict(name='DMIT 官网直连检测',ok=False,ms=int((time.monotonic()-t0)*1000),
                           detail=reason+' · 当前自动使用 StockPing + 官方公告 RSS'))
    except Exception as exc:
        checks.append(dict(name='DMIT 官网直连检测',ok=False,ms=int((time.monotonic()-t0)*1000),detail=describe(exc)))
    return checks


def catalog(s,allow_backoff=False):
    """Keep backup-only PIDs, never use an old backup reading to overturn fresh data."""
    if s['type']=='ppf':
        return ppf_source.catalog(s)
    if s['type']=='dmit':
        return dmit_source.catalog(s,allow_backoff=allow_backoff)
    if s['type']=='stockping':
        m=merchant_of(s)
        data=json.loads(c.request(BASE+'products?merchant='+m))
        items=data['products']
        if not items or data['count']!=len(items):
            raise c.Problem('套餐列表不完整')
        rows=normalize(s,items)
        now_ts=time.time()
        stale_n=0
        for p in rows:
            if not -60 <= now_ts-p['observed'] <= 120:
                p['stale']=True
                stale_n+=1
        if stale_n==len(rows):
            raise c.Problem('上游检查已过期或服务器时间异常')
        warn=f'有 {stale_n} 款检查滞后' if stale_n else ''
        return rows,'StockPing',warn
    raise c.Problem('不支持的库存站点类型')


def describe(exc):
    if isinstance(exc,c.Problem):
        return str(exc)
    if isinstance(exc,urllib.error.HTTPError):
        return f'HTTP {exc.code}'
    return type(exc).__name__


def anchor(m):
    n=json.loads(c.request(BASE+f'events?limit=1&merchant={m}'))['next']
    if type(n)!=int or n<0:
        raise c.Problem('事件起点无效')
    return n


def replay(m,cursor):
    while True:
        page=json.loads(c.request(BASE+f'events?since={cursor}&limit=200&merchant={m}'))
        batch=page['events']
        if len(batch)!=page['count']:
            raise c.Problem('补漏列表不完整')
        for event in batch:
            if event['seq']<=cursor:
                raise c.Problem('补漏序号未递增')
            yield event
            cursor=event['seq']
        if len(batch)<200:
            return


def frames(response):
    """Ignore the initial id-only block. A partial frame must be replayed."""
    data=[]
    size=0
    while True:
        line=response.readline(262145)
        if not line:
            raise EOFError('stream closed')
        size+=len(line)
        if size>262144:
            raise c.Problem('SSE 事件过大')
        line=line.decode('utf-8').rstrip('\r\n')
        if not line:
            if data:
                yield json.loads('\n'.join(data))
            data=[]
            size=0
        elif line.startswith(':'):
            yield None
        elif line.startswith('data:'):
            data.append(line[5:].lstrip())


def connect(m,cursor):
    req=urllib.request.Request(BASE+f'stream?since={cursor}&merchant={m}',
        headers={'Accept':'text/event-stream','Accept-Encoding':'identity',
                 'Cache-Control':'no-cache','User-Agent':'Pathfinder/2.0'})
    resp=urllib.request.urlopen(req,timeout=65)
    if resp.headers.get_content_type()!='text/event-stream':
        resp.close()
        raise c.Problem('上游未返回 SSE')
    return resp


def plan_for(s,e):
    # Replayed product metadata describes the latest state, not the historical transition.
    m=merchant_of(s)
    key=e['id']
    if (e.get('merchant')!=m or not key.startswith(m+':') or
            e['type'] not in ('restock','soldout') or type(e['seq'])!=int):
        raise c.Problem('商家或事件字段异常')
    available=e['type']=='restock'
    when=stamp(e['ts'])
    x=dict(e.get('product') or {})
    if x.get('id',key)!=key or x.get('merchant',m)!=m:
        raise c.Problem('事件产品标识不一致')
    x.update(id=key,merchant=m,in_stock=available,status='in_stock' if available else 'sold_out',
             last_checked=e['ts'])
    x['name']=x.get('name') or (key[len(m)+1:] if s['type']!='dmit' else 'DMIT PID '+key[5:])
    p=normalize(s,[x])[0]
    p.update(source='StockPing',event_time=when.strftime('%Y-%m-%d %H:%M:%S'),
             event_seq=e['seq'],date=when.strftime('%Y-%m-%d %H:%M:%S'))
    return p


class Feed:
    """Readers do I/O only. The console worker owns state, disk and the send queue."""
    def __init__(self,site,stop,cursor):
        self.site,self.stop,self.cursor=site,stop,cursor
        self.queue=queue.Queue(maxsize=512)
        self.busy=False
        self.info=dict(status='连接中',cursor=cursor,heartbeat='',source='等待清单',warning='',reconnects=0)
        self.rows={}
        self.version={}
        self.revision=0
        self.last_check=0
        self.backup=False
        self._resp=None
        self._resp_lock=threading.Lock()

    def close(self):
        with self._resp_lock:
            resp=self._resp
            self._resp=None
        if resp is not None:
            try:
                resp.close()
            except Exception:
                pass

    def emit(self,*args):
        while not self.stop.is_set():
            try:
                self.queue.put(args,timeout=1)
                return True
            except queue.Full:
                continue
        return False

    def listen(self):
        m=merchant_of(self.site)
        errors=0
        while not self.stop.is_set():
            started=time.monotonic()
            try:
                if self.cursor is None:
                    self.cursor=anchor(m)
                    self.emit('base',self.cursor)
                self.emit('mode','补漏中')
                for event in replay(m,self.cursor):
                    if not self.emit('event',event,True):
                        return
                    self.cursor=event['seq']
                if self.stop.is_set():
                    return
                resp=connect(m,self.cursor)
                with self._resp_lock:
                    self._resp=resp
                try:
                    self.emit('mode','等待心跳')
                    for event in frames(resp):
                        if self.stop.is_set():
                            return
                        if event is None:
                            self.emit('heartbeat')
                        elif event['seq']>self.cursor:
                            self.emit('event',event,False)
                            self.cursor=event['seq']
                finally:
                    with self._resp_lock:
                        if self._resp is resp:
                            self._resp=None
                    try:
                        resp.close()
                    except Exception:
                        pass
            except Exception as exc:
                if self.stop.is_set():
                    return
                errors=1 if time.monotonic()-started>60 else errors+1
                delay=min(60,2**min(errors,6))+random.random()
                if isinstance(exc,urllib.error.HTTPError) and exc.code==429:
                    value=exc.headers.get('Retry-After','')
                    delay=max(delay,int(value) if value.isdigit() else 60)
                self.emit('offline',describe(exc),round(delay))
                self.stop.wait(delay)

    def poll(self,manual):
        self.busy=True
        revision=self.revision
        def read():
            try:
                self.emit('catalog',catalog(self.site,allow_backoff=not manual),manual,revision)
            except Exception as exc:
                self.emit('failed',describe(exc),manual)
        threading.Thread(target=read,daemon=True).start()

    def apply_event(self,state,event,replayed):
        if event['seq']<=state.get('seq',-1):
            return None
        p=plan_for(self.site,event)
        if self.site['type']=='ppf':
            p=by_pid(p)
            ts=stamp(event['ts']).timestamp()
            if (not self.backup or not p or ts<=state.get('ppf_seen',{}).get(p['id'],0)):
                state['seq']=event['seq']
                self.info['cursor']=state['seq']
                return None
            state.setdefault('ppf_seen',{})[p['id']]=ts
            if not event.get('product') and p['id'] in self.rows:
                old=self.rows[p['id']]
                p.update({k:old[k] for k in ('price','specs','traffic','network','tags','body','link')})
            p.update(source='StockPing 备用',observed=ts, mapping='StockPing 备用')
            labels.classify(self.site,[p])
        key=p['id']
        historic=replayed or time.time()-stamp(event['ts']).timestamp()>30
        if historic:
            p['mapping']+=' · 断线补发，库存可能已变化'
        p['mapping']+=' · 事件 #'+str(event['seq'])
        # A catalog result can precede its matching SSE notification. The stock
        # transition guard suppresses it. A soldout in between resets that guard.
        state.setdefault('stock',{})
        before=len(state.setdefault('pending',[]))
        w.update(self.site,[p],state)
        state['seq']=event['seq']
        state['last_event']=p['event_time']
        self.revision+=1
        self.version[key]=self.revision
        if self.site['type']!='ppf' and not event.get('product') and key in self.rows:
            self.rows[key]=dict(self.rows[key],available=p['available'],checked=p['checked'])
        else:
            self.rows[key]=p
        self.info.update(cursor=state['seq'],last_event=state['last_event'])
        return p,len(state['pending'])>before

    def merge(self,state,items,revision):
        # Don't let an in-flight HTTP response undo a newer transition.
        fresh={p['id']:p for p in items}
        if self.site['type']=='ppf':
            self.backup=items[0]['source']!='PPF 官方'
            seen=state.setdefault('ppf_seen',{})
            if self.backup:
                for key,p in list(fresh.items()):
                    if p['observed']<=seen.get(key,0):
                        if key in self.rows:
                            fresh[key]=self.rows[key]
                        elif key in state.get('stock',{}):
                            fresh[key]=dict(p,available=state['stock'][key],stale=True)
                for key,p in self.rows.items():
                    fresh.setdefault(key,dict(p,stale=True))
            else:
                self.version.clear()
            for key,p in fresh.items():
                if not p.get('stale') and p['observed']>seen.get(key,0):
                    seen[key]=p['observed']
        for key,p in self.rows.items():
            if self.version.get(key,0)>revision:
                fresh[key]=p
        valid=[p for p in fresh.values() if not p.get('stale')]
        changed=w.update(self.site,valid,state)
        self.rows=fresh
        self.version={k:v for k,v in self.version.items() if v>revision}
        return valid,changed

