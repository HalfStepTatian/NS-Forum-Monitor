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

