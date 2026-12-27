"""StockPing event transport and catalog reconciliation. No credentials required."""
import datetime as dt
import json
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


def normalize(s, products):
    if s['type'] == 'ppf':
        return w.read_site(s, json.dumps(dict(count=len(products),products=products)).encode())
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
        p=dict(id=pid,title=name,price=price,available=x['in_stock'],date=w.now(),
               checked=stamp(x['last_checked']).strftime('%m-%d %H:%M:%S'),region=region,
               specs=specs,traffic=traffic,body=f'{region} PID {pid} {price} {traffic}',
               link='https://www.dmit.io/cart.php?a=add&pid='+pid)
        labels.decorate(p)
        p['mapping']='StockPing · '+p['mapping']
        rows.append(p)
    labels.classify(s,rows)
    return rows


def catalog(s):
    """Keep backup-only PIDs, never use an old backup reading to overturn fresh data."""
    primary,backup={},{}
    warnings=[]
    m=s['type']
    try:
        data=json.loads(c.request(BASE+'products?merchant='+m))
        items=data['products']
        if not items or data['count']!=len(items):
            raise c.Problem('套餐列表不完整')
        if any(not -60 <= time.time()-stamp(x['last_checked']).timestamp() <= 90 for x in items):
            raise c.Problem('上游检查已过期或服务器时间异常')
        primary={p['id']:dict(p,source='StockPing') for p in normalize(s,items)}
    except Exception as exc:
        warnings.append('StockPing '+describe(exc))
    if m=='dmit':
        try:
            now=dt.datetime.now(w.TZ)
            for p in w.read_site(s,c.request(BACKUP)):
                if p['id'] in primary:
                    continue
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
                backup[p['id']]=p
        except Exception as exc:
            warnings.append('DMIT 中文网 '+describe(exc))
    rows=list(primary.values())+list(backup.values())
    if not any(not p.get('stale') for p in rows):
        raise c.Problem('；'.join(warnings) or '没有新鲜库存数据')
    source='StockPing' if primary else 'DMIT 中文网备用'
    if backup and primary:
        source+=f" + 中文网补充 {len(backup)} 款"
    stale=sum(bool(p.get('stale')) for p in rows)
    if stale:
        warnings.append(f'{stale} 款备用数据过期，暂停变更判断')
    return rows,source,'；'.join(warnings)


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
    m=s['type']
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
    x['name']=x.get('name') or (key[4:] if m=='ppf' else 'DMIT PID '+key[5:])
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

    def emit(self,*args):
        while not self.stop.is_set():
            try:
                self.queue.put(args,timeout=1)
                return True
            except queue.Full:
                continue
        return False

    def listen(self):
        m=self.site['type']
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
                with connect(m,self.cursor) as response:
                    self.emit('mode','等待心跳')
                    for event in frames(response):
                        if self.stop.is_set():
                            return
                        if event is None:
                            self.emit('heartbeat')
                        elif event['seq']>self.cursor:
                            self.emit('event',event,False)
                            self.cursor=event['seq']
            except Exception as exc:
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
                self.emit('catalog',catalog(self.site),manual,revision)
            except Exception as exc:
                self.emit('failed',describe(exc),manual)
        threading.Thread(target=read,daemon=True).start()

    def apply_event(self,state,event,replayed):
        if event['seq']<=state.get('seq',-1):
            return None
        p=plan_for(self.site,event)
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
        if not event.get('product') and key in self.rows:
            self.rows[key]=dict(self.rows[key],available=p['available'],checked=p['checked'])
        else:
            self.rows[key]=p
        self.info.update(cursor=state['seq'],last_event=state['last_event'])
        return p,len(state['pending'])>before

    def merge(self,state,items,revision):
        # Don't let an in-flight HTTP response undo a newer transition.
        fresh={p['id']:p for p in items}
        for key,p in self.rows.items():
            if self.version.get(key,0)>revision:
                fresh[key]=p
        valid=[p for p in fresh.values() if not p.get('stale')]
        changed=w.update(self.site,valid,state)
        self.rows=fresh
        self.version={k:v for k,v in self.version.items() if v>revision}
        return valid,changed

