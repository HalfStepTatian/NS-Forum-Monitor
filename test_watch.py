import watch as w
import unittest
from unittest.mock import patch
from pathlib import Path
import tempfile
import json


class Tests(unittest.TestCase):
    def setUp(self):
        raw = w.c.load(Path("config/sites.json"))
        self.ns = w.sites()[0]
        self.feed, self.links, self.page = raw[1:4]

    def test_rss(self):
        p = w.read_site(self.feed,b"<rss><channel><item><title>VPS</title><link>https://test.net/a</link><description>hello</description></item></channel></rss>")[0]
        self.assertTrue(w.match(self.feed,p))
        self.assertIn("hello",w.message(self.feed,p))

    def test_atom(self):
        p = w.read_site(self.feed,b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>9</id><title>VPS</title><link href="/post"/><summary>abc</summary></entry></feed>')[0]
        self.assertEqual(p["link"], "https://example.org/post")
        self.assertEqual(p["body"], "abc")

    def test_links(self):
        rows = w.read_site(self.links,b'<a href="/other">Skip</a><a href="/threads/1">First</a>')
        self.assertEqual(len(rows),1)
        state={}
        w.update(self.links,rows,state)
        w.update(self.links,rows,state)
        self.assertFalse(state["pending"])
        new = w.read_site(self.links,b'<a href="/threads/2">Second</a>')
        w.update(self.links,new+new,state)
        self.assertEqual(len(state["pending"]),1)

    def test_page(self):
        state={}
        for desc in ["缺货","有货","有货","缺货","有货"]:
            rows=w.read_site(self.page,("<div>库存状态<b>"+desc+"</b>商品说明</div>").encode())
            w.update(self.page, rows, state)
        self.assertEqual(len(state["pending"]),2)

    def test_ns(self):
        self.assertTrue(w.match(self.ns,dict(category="trade",title="出一台新商家 VPS",body="")))
        for category in ("trade","daily",""):
            p=dict(category=category,title="求购 VPS",body="美国",author="Alice")
            self.assertTrue(w.match(self.ns,p))
            self.assertFalse(w.match(dict(self.ns,mode="sale"),p))
        s=dict(self.ns,mode="custom",include=["vps","美国"],logic="all",authors=["alice"])
        self.assertTrue(w.match(s,p))
        self.assertFalse(w.match(dict(s,scope="title"),p))
        self.assertFalse(w.match(dict(s,categories=["trade"]),p))
        self.assertFalse(w.match(dict(s,exclude=["求购"]),p))
        self.assertTrue(w.match(dict(s,mode="all",exclude=["求购"]),p))

    def test_all_posts(self):
        s=dict(self.ns)
        s.pop("mode")
        p=dict(id="2",category="daily",title="闲聊",body="内容",date="今天",author="a",link="https://www.nodeseek.com/post-2-1")
        state=dict(seen=["1"],pending=[])
        w.update(s,[p,p],state)
        w.update(s,[p],state)
        self.assertEqual(len(state["pending"]),1)
        self.assertIn("daily",state["pending"][0])
        self.assertNotIn("VPS 出售",state["pending"][0])

    def test_stock_changes(self):
        s = next(x for x in w.sites() if x["type"]=="dmit")
        s=dict(s,mode="all")
        def parse(pid,flag):
            return w.read_site(s, f'<a data-pid="{pid}" data-name="HKG.Pro" data-stock="{flag}" data-price="$10" data-region="hkg"></a>'.encode())[0]
        state={}
        off,on,new=parse(1,0),parse(1,1),parse(2,1)
        w.update(s,[off,new],state)
        self.assertFalse(state["pending"])
        w.update(s,[new],state)
        w.update(s,[on,new],state)
        w.update(s,[on,new],state)
        self.assertEqual(len(state["pending"]),1)
        self.assertIn("https://www.dmit.io/cart.php?a=add&pid=1",state["pending"][0])
        w.update(s,[off],state)
        w.update(s,[on,parse(3,1)],state)
        self.assertEqual(len(state["pending"]),3)
        w.update(dict(s,mode="custom",exclude=["HKG"]),[parse(4,1)],state)
        self.assertEqual(len(state["pending"]),3)
        with self.assertRaises(w.c.Problem):
            w.read_site(s,b"<html>error</html>")
        with self.assertRaises(w.c.Problem):
            w.sites([dict(s,interval=30)])

    def test_chinese_labels(self):
        s=next(i for i in w.sites() if i['type']=='dmit')
        plans=['LAX.AS3.Pro.TINY','LAX.EB.Wee','HKG.AS3.Pro.TINY','TYO.Pro.Shinagawa','LAX.AN5.T1.MINI']
        data=dict(ok=True,count=len(plans),items={str(n):dict(name=name,in_stock=False,
            buy_link=f'https://www.dmit.io/cart.php?a=add&pid={n}',cpu='1核',disk='20G',
            memory='2GB',bandwidth='1000GB @1Gbps',price='$11.90 USD/月',last_checked='12-27 09:56')
            for n,name in enumerate(plans,253)})
        raw=json.dumps(data).encode()
        rows=w.read_site(s,raw)
        self.assertEqual(s['mode'],'all')
        self.assertTrue(all(w.match(s,p) for p in rows))
        self.assertEqual([p['network'] for p in rows],['PRO','EB','PRO','PRO','T1'])
        self.assertIn('中国香港',w.message(s,rows[2]))
        self.assertIn('日本东京',w.message(s,rows[3]))
        state={}
        w.update(s,rows,state)
        for p in rows:
            p['available']=True
        w.update(s,rows,state)
        w.update(s,rows,state)
        self.assertEqual(len(state['pending']),5)
        s=dict(s,mode='custom',allow_re=r'^LAX\.',deny_re=r'\.T1\.')
        self.assertEqual([w.match(s,p) for p in w.read_site(s,raw)],[True,True,False,False,False])
        msg=w.message(s,rows[0])
        for x in ['美国洛杉矶','CN2 GIA','1000GB','1Gbps','12-27 09:56','2GB']:
            self.assertIn(x,msg)
        deny=dict(s,deny_re='tiny')
        self.assertFalse(w.match(deny,w.read_site(deny,raw)[0]))
        with self.assertRaises(w.c.Problem):
            w.sites([dict(s,allow_re='(')])

    def test_special_labels_and_pricing_sync(self):
        p=w.labels.decorate(dict(id='188',title='LAX.EB.Wee',region='SPECIAL',body=''))
        self.assertEqual(p['mapping'],'特价系列 · PID 一致')
        self.assertIn('特价系列',p['tags'])
        html='<div><h3>LAX.AS3.Pro.TINY</h3><a href="/cart.php?a=add&pid=253">Order</a></div><div><h3>LAX.AN5.Pro.ULTRA</h3><a href="/cart.php?a=add&pid=999">Order</a></div>'
        parsed=w.labels.parse_official_pricing(html)
        self.assertEqual(parsed['LAX.AS3.PRO.TINY'],'253')
        self.assertEqual(parsed['LAX.AN5.PRO.ULTRA'],'999')
        diff=w.labels.diff_official(parsed)
        self.assertEqual(diff['added'],{'LAX.AN5.PRO.ULTRA':'999'})
        self.assertEqual(diff['changed'],{})

    def test_url_ok_ssrf_guard(self):
        for bad in [
            'http://127.0.0.1/',
            'http://127.0.0.1:8179/',
            'http://169.254.169.254/latest/meta-data/',
            'http://10.0.0.1/rss.xml',
            'http://192.168.1.1/',
            'http://localhost:8179/',
            'http://service.internal/feed',
            'http://[::1]/',
        ]:
            self.assertFalse(w.url_ok(bad), bad)
        for good in ['https://dmit.news/feed.xml', 'https://example.org/rss.xml']:
            self.assertTrue(w.url_ok(good), good)

    def test_feed_bad_xml_and_encoding_replace(self):
        with self.assertRaises(w.c.Problem):
            w.feed(b'<html>502 Bad Gateway', 'https://example.org/rss.xml')
        rows=w.read_site(self.links, b'<a href="/threads/1">bad\xffbyte</a>')
        self.assertEqual(len(rows), 1)
        self.assertIn('bad', rows[0]['title'])

    def test_classify_cache_avoids_respawn(self):
        w.labels._CLASSIFY_CACHE.clear()
        s=dict(mode='custom', allow_re='LAX', deny_re='')
        rows1=[dict(title='LAX.Pro'), dict(title='HKG.Pro')]
        rows2=[dict(title='LAX.Pro'), dict(title='HKG.Pro')]
        with patch.object(w.labels.subprocess, 'run', wraps=w.labels.subprocess.run) as run:
            w.labels.classify(s, rows1)
            w.labels.classify(s, rows2)
            self.assertEqual(run.call_count, 1)
        self.assertEqual(rows1[0]['filter_reason'], '')
        self.assertEqual(rows2[1]['filter_reason'], '未命中包含正则')

    def test_pending_cap(self):
        state={'seen': ['0'], 'pending': [f'old-{i}' for i in range(w.MAX_PENDING)]}
        rows=[dict(id=str(i), title=f'post-{i}', link=f'https://example.org/{i}', body='VPS', author='a', date='now')
              for i in range(1, 6)]
        w.update(dict(self.feed, mode='all'), rows, state)
        self.assertEqual(len(state['pending']), w.MAX_PENDING)
        self.assertIn('post-5', state['pending'][-1])

    def test_gzip_request_and_bom_limit(self):
        import gzip, io
        class FakeResp(io.BytesIO):
            def __init__(self, payload, enc='gzip'):
                super().__init__(payload)
                self.headers={'Content-Encoding': enc}
            def __enter__(self):
                return self
            def __exit__(self, *args):
                self.close()
        body=b'<rss>ok</rss>'
        with patch.object(w.c.urllib.request, 'urlopen', return_value=FakeResp(gzip.compress(body))) as u:
            self.assertEqual(w.c.request('https://example.org/r'), body)
            self.assertEqual(u.call_args.args[0].get_header('Accept-encoding'), 'gzip')
        bomb=gzip.compress(b'A' * 2097200)
        with patch.object(w.c.urllib.request, 'urlopen', return_value=FakeResp(bomb)):
            with self.assertRaises(w.c.Problem):
                w.c.request('https://example.org/r')

    def test_send_truncates_oversized_message(self):
        with patch.object(w.c, 'tg') as send:
            w.c.send(dict(token='dummy', chat_id=1), '🧭' * 3000)
            sent_text=send.call_args.kwargs['text']
            self.assertLessEqual(len(sent_text.encode('utf-16-le')) // 2, 4096)
            self.assertIn('已截断', sent_text)

    def test_nodeseek_13_boards_and_bot_id_validation(self):
        self.assertEqual(len(w.NODESEEK_BOARDS), 13)
        pairs = [
            ('daily', '日常'), ('tech', '技术'), ('info', '情报'), ('review', '测评'),
            ('trade', '交易'), ('carpool', '拼车'), ('promotion', '推广'), ('life', '生活'),
            ('dev', 'Dev'), ('photo-share', '贴图'), ('expose', '曝光'), ('inside', '内版'),
            ('sandbox', '沙盒'),
        ]
        for slug, zh in pairs:
            self.assertEqual(w.ns_board(zh), slug)
            self.assertEqual(w.ns_board(slug), slug)
            rule = dict(self.ns, mode='custom', categories=[zh])
            post = dict(category=slug, title='test', body='', author='a')
            self.assertTrue(w.match(rule, post))
        self.assertEqual(w.ns_board('photo'), 'photo-share')
        self.assertEqual(w.ns_board('insider'), 'inside')
        self.assertEqual(w.ns_board('交易区'), 'trade')
        self.assertIn('交易 (trade)', w.message(self.ns, dict(id='1', category='trade', title='t', body='', author='a', date='d', link='https://www.nodeseek.com/post-1-1')))
        self.assertEqual(w.sites([dict(self.ns, bot_id='bot_1')])[0]['bot_id'], 'bot_1')
        with self.assertRaises(w.c.Problem):
            w.sites([dict(self.ns, bot_id='bad id!')])

    def test_card_style_inline_buttons_and_stockping_type(self):
        vps_site = w.sites([dict(id='vps', name='V.PS 补货', type='stockping', merchant='vps', mode='all', interval=120)])[0]
        self.assertEqual(vps_site['merchant'], 'vps')
        self.assertIn('merchant=vps', vps_site['url'])
        with self.assertRaises(w.c.Problem):
            w.sites([vps_site, dict(vps_site, id='vps2')])
        p = dict(
            id='250', title='Frankfurt EPYC Flux', merchant_name='V.PS', price='€15.95/月',
            available=True, specs='2C/4G/40G', traffic='500G@1Gbps', region='FRA',
            tags=['V.PS', 'fra-premium'], checked='01-01 11:00:42', date='2027-01-01 11:00',
            mapping='StockPing 实时库存', link='https://vps.hosting/?cmd=cart&action=add&id=323',
        )
        msg = w.message(vps_site, p)
        self.assertIn('VPS主机补货通知', msg)
        self.assertIn('#库存监控 #补货通知', msg)
        self.assertIn('🇩🇪', msg)
        self.assertIn('测试：https://fra-premium.lg.xtom.com/', msg)
        self.assertIn('✅ 直接买：https://vps.hosting/?cmd=cart&action=add&id=323', msg)
        with patch.object(w.c, 'tg') as send:
            w.c.send(dict(token='dummy', chat_id=1), msg)
            kb = send.call_args.kwargs['reply_markup']['inline_keyboard'][0]
            self.assertEqual(kb[0]['url'], p['link'])
            self.assertEqual(kb[1]['url'], 'https://fra-premium.lg.xtom.com/')
        with patch.object(w, 'NOTIFY_STYLE', 'detail'):
            old_msg = w.message(vps_site, p)
            self.assertIn('🧭 探路者', old_msg)

    def test_ppf(self):
        s=next(i for i in w.sites() if i['type']=='ppf')
        self.assertEqual(s['interval'],15)
        x=dict(merchant='ppf',id='ppf:US.LAX02 LIFT S3',name='US.LAX02 LIFT S3',
            line='CN2/CUGVIP/CMIN2',status='sold_out',in_stock=False,
            spec=dict(cpu=1,ram_mb=768,disk_gb=10,disk_type='NVMe',traffic_gb=500,port_mbps=300),
            price=dict(text='$6/月'),last_checked='2026-12-27T02:00:00+00:00')
        y=dict(x,id='ppf:SG.JH01 Core S',name='SG.JH01 Core S',line='OVH',price=dict(amount=48.6,currency='USD',cycle='year',text='$48.60/年'),status='in_stock',in_stock=True)
        def parse(rule,*plans):
            return w.read_site(rule,json.dumps(dict(count=len(plans),products=plans)).encode())
        state={}
        w.update(s,parse(s,x,y),state)
        self.assertEqual(state['pending'],[])
        on=dict(x,status='in_stock',in_stock=True)
        for _ in range(2):
            w.update(s,parse(s,on,y),state)
        self.assertEqual(len(state['pending']),1)
        for v in ['PPF 补货','洛杉矶','联通 CUGVIP','768MB','500GB/月','10:00:00','https://www.ppflight.com/buy?locale=zh_CN#:~:text=LIFT%20S3']:
            self.assertIn(v,state['pending'][0])
        self.assertEqual(parse(s,y)[0]['pid'],90)
        self.assertFalse(parse(s,dict(y,line='BGP'))[0]['link'])
        self.assertFalse(parse(s,dict(x,name='Unknown'))[0]['link'])
        self.assertEqual(parse(s,dict(x,name='US.LAX02 LIFT S3+'))[0]['pid'],74)
        self.assertEqual(parse(s,dict(x,name='US.LAX02 LIFT S3+'))[0]['link'],'https://www.ppflight.com/buy?locale=zh_CN#:~:text=LIFT%20S3%2B')
        with patch.object(w.c,'tg') as send:
            w.c.send(dict(token='dummy',chat_id=1),state['pending'][0])
            e=send.call_args.kwargs['entities'][0]
            content=state['pending'][0].encode('utf-16-le')
            self.assertEqual(content[e['offset']*2:(e['offset']+e['length'])*2].decode('utf-16-le'),x['name'])
            self.assertEqual(e['url'],'https://www.ppflight.com/buy?locale=zh_CN#:~:text=LIFT%20S3')
        rule=dict(s,mode='custom',allow_re='LIFT|Core',deny_re='SG')
        self.assertEqual([w.match(rule,p) for p in parse(rule,x,y)],[True,False])
        self.assertIn('新加坡',w.message(s,parse(s,y)[0]))
        for bad in [[],[on,on],[dict(on,in_stock=False)],[dict(on,merchant='other')]]:
            with self.assertRaises(w.c.Problem):
                parse(s,*bad)
        with self.assertRaises(w.c.Problem):
            w.sites([s,dict(s,id='ppf2')])

    def test_worker(self):
        data = [b'<a href="/threads/1">Old</a>',b'<a href="/threads/2">New</a>']
        with tempfile.TemporaryDirectory() as folder, patch.object(w,"DATA",Path(folder)), patch.object(w.c,"request",side_effect=data), patch.object(w.c,"send",side_effect=[w.c.Problem("429"),None]) as sender, patch.object(w.time,"monotonic",side_effect=lambda: self.clock), patch.object(w.time,"sleep",side_effect=self.tick):
            self.clock=5000
            with self.assertRaises(KeyboardInterrupt):
                w.worker(self.links,{})
            self.assertEqual(sender.call_count,2)
            self.assertEqual(json.loads((Path(folder)/"state-board.json").read_text(encoding="utf8"))["pending"],[])

    def tick(self,seconds):
        self.clock += seconds
        if self.clock>5250:
            raise KeyboardInterrupt

    def test_restock_cooldown_and_quiet_hours(self):
        import datetime as dt
        s = dict(id="dmit", name="DMIT", type="dmit", mode="all", include=[], exclude=[], interval=120)
        off = dict(id="1", title="LAX.Pro", price="$10", available=False, body="", link="https://example.org", date="now", tags=[], mapping="m")
        on = dict(off, available=True)
        state = {}
        with patch.object(w, "RESTOCK_COOLDOWN", 180), patch.object(w.time, "time", return_value=1000.0):
            w.update(s, [off], state)
            w.update(s, [on], state)
            self.assertEqual(len(state["pending"]), 1)
            w.update(s, [off], state)
        # Within cooldown window -> suppressed
        with patch.object(w, "RESTOCK_COOLDOWN", 180), patch.object(w.time, "time", return_value=1050.0):
            w.update(s, [on], state)
            self.assertEqual(len(state["pending"]), 1)
            w.update(s, [off], state)
        # After cooldown expires -> notifies again
        with patch.object(w, "RESTOCK_COOLDOWN", 180), patch.object(w.time, "time", return_value=1200.0):
            w.update(s, [on], state)
            self.assertEqual(len(state["pending"]), 2)

        # Same-day quiet hours
        with patch.object(w, "QUIET_HOURS", "01:00-07:30"):
            self.assertTrue(w.in_quiet_hours(dt.datetime(2027, 1, 1, 1, 0, tzinfo=w.TZ)))
            self.assertTrue(w.in_quiet_hours(dt.datetime(2027, 1, 1, 7, 29, tzinfo=w.TZ)))
            self.assertFalse(w.in_quiet_hours(dt.datetime(2027, 1, 1, 7, 30, tzinfo=w.TZ)))
            self.assertFalse(w.in_quiet_hours(dt.datetime(2027, 1, 1, 12, 0, tzinfo=w.TZ)))
        # Cross-midnight quiet hours
        with patch.object(w, "QUIET_HOURS", "23:00-07:00"):
            self.assertTrue(w.in_quiet_hours(dt.datetime(2027, 1, 1, 23, 15, tzinfo=w.TZ)))
            self.assertTrue(w.in_quiet_hours(dt.datetime(2027, 1, 1, 3, 0, tzinfo=w.TZ)))
            self.assertFalse(w.in_quiet_hours(dt.datetime(2027, 1, 1, 7, 0, tzinfo=w.TZ)))
            self.assertFalse(w.in_quiet_hours(dt.datetime(2027, 1, 1, 22, 59, tzinfo=w.TZ)))
        with patch.object(w, "QUIET_HOURS", ""):
            self.assertFalse(w.in_quiet_hours(dt.datetime(2027, 1, 1, 3, 0, tzinfo=w.TZ)))

    def test_flag_word_boundaries_lg_and_http_button(self):
        # Must NOT false-match short IATA codes inside normal English words
        self.assertEqual(w.flag_for(dict(title="Single Core Long Select Season Plan", body="", region="PLAN")), "🌐")
        self.assertEqual(w.flag_for(dict(title="Paris France KVM", body="", region="")), "🇫🇷")
        self.assertEqual(w.flag_for(dict(title="Osaka Edge KVM", body="", region="OSA")), "🇯🇵")
        self.assertEqual(w.flag_for(dict(title="Frankfurt EPYC", body="", region="FRA")), "🇩🇪")
        vps_site = dict(type="stockping", merchant="vps")
        self.assertEqual(w.lg_for(vps_site, dict(title="Osaka Edge KVM")), "https://osa.lg.xtom.com/")
        self.assertEqual(w.lg_for(vps_site, dict(title="London Mini")), "https://lon.lg.xtom.com/")
        self.assertEqual(w.lg_for(vps_site, dict(title="Single Core Long")), "")
        # core.send must attach Looking Glass button for http:// URLs as well
        msg = (
            "VPS主机补货通知 · V.PS 补货\n"
            "#库存监控 #补货通知 #VPS\n\n"
            "V.PS - 🇩🇪 Frankfurt EPYC Flux\n"
            "€15.95/月\n"
            "2C/4G\n"
            "测试：http://fra-premium.lg.xtom.com/\n\n"
            "✅ 直接买：https://vps.hosting/?cmd=cart&id=323\n\n"
            "2027-01-01 11:00:42 #有货"
        )
        with patch.object(w.c, "tg") as send:
            w.c.send(dict(token="dummy", chat_id=1), msg)
            kb = send.call_args.kwargs["reply_markup"]["inline_keyboard"][0]
            self.assertEqual(kb[0]["url"], "https://vps.hosting/?cmd=cart&id=323")
            self.assertEqual(kb[1]["url"], "http://fra-premium.lg.xtom.com/")

    def test_soldout_notification_and_independent_cooldown(self):
        s = dict(id="dmit", name="DMIT", type="dmit", mode="all", include=[], exclude=[], interval=120)
        off = dict(id="253", title="LAX.AS3.Pro.TINY", price="$11.9/月", available=False, body="",
                   link="https://www.dmit.io/cart.php?a=add&pid=253", date="now", tags=["美国洛杉矶", "Pro 精品线路"], mapping="m")
        on = dict(off, available=True)
        new_off = dict(off, id="999", title="NEW.OOS")
        state = {}
        with patch.object(w, "NOTIFY_SOLDOUT", True), patch.object(w, "RESTOCK_COOLDOWN", 180):
            # Initial baseline: no notifications
            with patch.object(w.time, "time", return_value=1000.0):
                w.update(s, [off], state)
                self.assertEqual(state["pending"], [])
            # Newly added sold-out product must NOT alert as sold out
            with patch.object(w.time, "time", return_value=1010.0):
                w.update(s, [off, new_off], state)
                self.assertEqual(state["pending"], [])
            # Restock triggers alert
            with patch.object(w.time, "time", return_value=1020.0):
                w.update(s, [on, new_off], state)
                self.assertEqual(len(state["pending"]), 1)
                self.assertIn("补货通知", state["pending"][0])
            # Rapid sold-out immediately after restock must NOT be blocked by restock cooldown
            with patch.object(w.time, "time", return_value=1030.0):
                w.update(s, [off, new_off], state)
                self.assertEqual(len(state["pending"]), 2)
                sold_msg = state["pending"][1]
                self.assertIn("VPS主机售罄通知", sold_msg)
                self.assertIn("#售罄通知", sold_msg)
                self.assertIn("❌ 已售罄（查看套餐）", sold_msg)
                self.assertIn("#缺货", sold_msg)
            #core.send generates view + looking glass buttons for sold-out cards
            with patch.object(w.c, "tg") as send:
                w.c.send(dict(token="dummy", chat_id=1), sold_msg)
                kb = send.call_args.kwargs["reply_markup"]["inline_keyboard"][0]
                self.assertTrue(kb[0]["text"].startswith("📦 查看 "))
                self.assertEqual(kb[0]["url"], off["link"])
                self.assertEqual(kb[1]["url"], "https://lg.dmit.sh/")
            # Repeated sold-out within cooldown is suppressed
            with patch.object(w.time, "time", return_value=1040.0):
                w.update(s, [on], state)
                w.update(s, [off], state)
                self.assertEqual(len(state["pending"]), 2)
            # Detail style sold-out message
            with patch.object(w, "NOTIFY_STYLE", "detail"):
                detail_msg = w.message(s, dict(off, event_time="2027-01-02 00:19:05"))
                self.assertIn("售罄提醒", detail_msg)
                self.assertIn("售罄发生于 2027-01-02 00:19:05", detail_msg)


if __name__=="__main__":
    unittest.main()
