import io
import json
import threading
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import stockping as sp
import console as app

def task(m='dmit'):
    return next(s for s in app.w.sites() if s['type']==m)

def event(n,kind='restock'):
    # Historical product data may have the opposite status or be absent.
    return dict(seq=n,type=kind,id='dmit:253',merchant='dmit',ts='2026-12-22T10:20:22+08:00',
                product=dict(name='LAX.AS3.Pro.TINY',id='dmit:253',merchant='dmit',
                             in_stock=False,status='sold_out',last_checked=app.w.dt.datetime.now(app.w.TZ).isoformat()))

class LiveTests(unittest.TestCase):
    def setUp(self):
        self.feed=sp.Feed(task(),threading.Event(),12)
        self.state=dict(stock={'253':False},pending=[],seq=12)

    def test_restart_duplicate_and_quick_sellout(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'state.json'
            self.feed.apply_event(self.state,event(14),True)
            app.c.put(path,self.state)
            state=app.c.load(path)
            resumed=sp.Feed(task(),threading.Event(),state['seq'])
            self.assertIsNone(resumed.apply_event(state,event(14),True))
            resumed.apply_event(state,event(16,'soldout'),True)
            self.assertFalse(state['stock']['253'])
            self.assertEqual(len(state['pending']),1)
            self.assertIn('断线补发',state['pending'][0])
            self.assertIn('洛杉矶',state['pending'][0])
            self.assertIn('2026-12-22 10:20:22',state['pending'][0])
            resumed.apply_event(state,event(21),False)
            self.assertEqual(len(state['pending']),2)

    def test_snapshot_race_and_backup(self):
        p=sp.plan_for(task(),event(13))
        self.feed.merge(self.state,[dict(p,source='DMIT 中文网')],0)
        self.feed.apply_event(self.state,event(13),False)
        self.assertEqual(len(self.state['pending']),1)
        self.feed.apply_event(self.state,event(14,'soldout'),False)
        self.feed.merge(self.state,[p],1)
        self.assertFalse(self.state['stock']['253'])
        self.assertEqual(len(self.state['pending']),1)

    def test_filter_and_missing_product(self):
        self.feed.site.update(mode='custom',deny_re='tiny')
        self.feed.apply_event(self.state,event(13),True)
        self.assertFalse(self.state['pending'])
        e=dict(event(14,'soldout'),product=None)
        self.feed.apply_event(self.state,e,True)
        self.assertEqual(self.state['seq'],14)
        self.assertFalse(self.state['stock']['253'])

    def test_frames_and_interrupted_data(self):
        src=io.BytesIO(b'id: 99\r\n\r\n: ping\n\nid: 102\nevent: restock\ndata: {"seq":\ndata: 102}\n\ndata: {"seq":103}')
        data=sp.frames(src)
        self.assertIsNone(next(data))
        self.assertEqual(next(data)['seq'],102)
        with self.assertRaises(EOFError):
            next(data)

    def test_primary_and_fallback(self):
        backup=[dict(id='253',title='LAX.AS3.Pro.TINY',available=True,mapping='old',checked=app.w.now()[5:]),
                dict(id='300',title='extra',available=True,mapping='old',checked=app.w.now()[5:]),
                dict(id='301',title='old',available=True,mapping='old',checked='?')]
        prod=event(4)['product']
        with patch.object(app.w,'read_site',return_value=backup), patch.object(app.c,'request',
                side_effect=[json.dumps(dict(count=1,products=[prod])),b'backup',TimeoutError(),b'backup']):
            first,source,_=sp.catalog(task())
            self.assertEqual(len(first),3)
            self.assertFalse(first[0]['available'])
            self.assertFalse(app.w.match(task(),first[-1]))
            later,source,_=sp.catalog(task())
            self.assertTrue(later[0]['available'])
            self.assertIn('备用',source)

    def test_reconnect_from_latest_committed_seq(self):
        calls=[]
        def catchup(m,seq):
            calls.append(seq)
            return [event(13)] if seq==12 else [event(19)]
        def broken(m,seq):
            if seq==19:
                self.feed.stop.set()
            raise TimeoutError()
        with patch.object(sp,'replay',side_effect=catchup),patch.object(sp,'connect',side_effect=broken),patch.object(self.feed.stop,'wait',return_value=False):
            self.feed.listen()
        self.assertEqual(calls,[12,13])
        self.assertEqual([e[1]['seq'] for e in self.feed.queue.queue if e[0]=='event'],[13,19])

    def test_replay_pages(self):
        items=[event(i) for i in range(1,202)]
        with patch.object(app.c,'request',side_effect=[json.dumps(dict(count=len(q),events=q)) for q in (items[:200],items[200:])]) as get:
            self.assertEqual(len(list(sp.replay('dmit',0))),201)
            self.assertIn('since=200&',get.call_args.args[0])

    def test_ppf_old_event(self):
        e=dict(event(17),merchant='ppf',id='ppf:US.LAX02 LIFT S3',product={})
        p=sp.plan_for(task('ppf'),e)
        self.assertEqual(p['pid'],73)
        self.assertIn('www.ppflight.com/buy',p['link'])
        self.assertTrue(p['available'])



class OfficialPPFTests(unittest.TestCase):
    def setUp(self):
        self.s=task('ppf')
        self.when=sp.dt.datetime.now(sp.w.TZ).isoformat()
        self.prod=dict(merchant='ppf',name='SG.JH01 Core S',id='ppf:SG.JH01 Core S',
            in_stock=True,status='in_stock',last_checked=self.when,line='OVH',
            price=dict(amount=48.6,currency='USD',cycle='year',text='$48.6/年'),spec=dict(cpu=1))
        self.data=dict(schema='ppflight.public-stock.v1',updated_at=self.when,sales_open=True,
            data=[dict(pid=88,name='Core S',region='SG.JH01',state='sold_out',available=False),
                  dict(pid=90,name='Core S',region='SG.JH01',state='available',available=True)])
        self.meta={'90':sp.by_pid(sp.normalize(self.s,[self.prod])[0])}

    def test_pid_split_migration(self):
        state=dict(stock={self.prod['id']:True},pending=['prior'])
        self.assertTrue(sp.migrate_ppf(state))
        self.assertFalse(sp.migrate_ppf(state))
        rows=sp.official_rows(self.data,self.meta)
        self.assertEqual([p['id'] for p in rows],['88','90'])
        self.assertNotIn('48.6',rows[0]['price'])
        self.assertIn('48.6',rows[1]['price'])
        sp.w.update(self.s,rows,state)
        self.assertEqual(state['pending'],['prior'])
        self.data['data'][0].update(available=True,state='available')
        for _ in range(2):
            sp.w.update(self.s,sp.official_rows(self.data,self.meta),state)
        self.assertEqual(len(state['pending']),2)
        self.assertIn('PID 88',state['pending'][1])

    def test_safety(self):
        self.data['sales_open']=False
        self.assertFalse(any(p['available'] for p in sp.official_rows(self.data,self.meta)))
        self.data['data'][0]['state']='temporarily_unavailable'
        self.assertTrue(sp.official_rows(self.data,{})[0]['stale'])
        self.data['data'][0]['pid']=90
        with self.assertRaises(sp.c.Problem):
            sp.official_rows(self.data,{})

    def test_recovery(self):
        f=sp.Feed(self.s,threading.Event(),1)
        state={'pending':[],'stock':{'90':False},'seq':1}
        e=dict(seq=2,ts=self.when,merchant='ppf',id=self.prod['id'],type='restock',product=self.prod)
        self.assertIsNone(f.apply_event(state,e,False))
        self.assertFalse(state['stock']['90'])
        f.backup=True
        f.apply_event(state,dict(e,seq=3),False)
        f.apply_event(state,dict(e,seq=4),True)
        f.merge(state,sp.official_rows(self.data,self.meta),0)
        self.assertFalse(f.backup)
        self.assertEqual(len(state['pending']),1)
        self.assertIn('PID 90',state['pending'][0])
        f.apply_event(state,dict(e,seq=5,type='soldout'),False)
        self.assertTrue(state['stock']['90'])

    def test_shared_cache_and_backoff(self):
        src=sp.PPFSource()
        response=io.BytesIO(json.dumps(self.data).encode())
        response.headers={'ETag':'abc'}
        def error(code):
            return sp.urllib.error.HTTPError(sp.PPF_URL,code,'',{'Retry-After':'120'},None)
        with patch.object(sp.urllib.request,'urlopen',side_effect=[response,error(304),error(429)]) as get, patch.object(
                sp.c,'request',return_value=json.dumps(dict(count=1,products=[self.prod])).encode()):
            for _ in range(3):
                self.assertEqual(len(src.catalog(self.s)[0]),2)
            self.assertEqual(get.call_count,1)
            src.next_poll=0
            self.assertEqual(src.catalog(self.s)[1],'PPF 官方 API')
            self.assertEqual(get.call_args.args[0].get_header('If-none-match'),'abc')
            src.next_poll=0
            self.assertIn('备用',src.catalog(self.s)[1])
            self.assertGreater(src.next_poll-sp.time.monotonic(),115)
            self.assertEqual(src.catalog(self.s)[0][0]['id'],'90')
            self.assertEqual(get.call_count,3)

    def test_metadata_outage(self):
        src=sp.PPFSource()
        response=io.BytesIO(json.dumps(self.data).encode())
        response.headers={}
        with patch.object(sp.urllib.request,'urlopen',return_value=response),patch.object(sp.c,'request',side_effect=TimeoutError()):
            rows,source,_=src.catalog(self.s)
        self.assertEqual(source,'PPF 官方 API')
        self.assertTrue(rows[1]['available'])
        self.assertIn('待核实',rows[1]['price'])
