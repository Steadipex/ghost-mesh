import asyncio
import copy
import json
import tempfile
import time
import unittest
from pathlib import Path
from aiohttp import ClientSession
from cryptography.exceptions import InvalidSignature
from ghostmesh.crypto import Identity,validate_card,validate_envelope
from ghostmesh.node import Node,parse_peer
from ghostmesh.store import Store
from examples.relay_demo import wait_for,demo

class CryptoTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.a=Identity.load(Path(self.tmp.name)/'a','Alice'); self.b=Identity.load(Path(self.tmp.name)/'b','Bob'); self.c=Identity.load(Path(self.tmp.name)/'c','Charlie')
        self.env=self.a.seal(self.b.card,{'kind':'text','text':'secret message'})
    def test_roundtrip(self):
        self.assertEqual(self.b.open(self.env)['text'],'secret message'); self.assertNotIn('secret message',json.dumps(self.env))
    def test_wrong_recipient(self):
        with self.assertRaises(ValueError): self.c.open(self.env)
    def test_tampered_ciphertext(self):
        e=copy.deepcopy(self.env); e['ciphertext']=('A' if e['ciphertext'][0]!='A' else 'B')+e['ciphertext'][1:]
        with self.assertRaises(InvalidSignature): validate_envelope(e)
    def test_tampered_header(self):
        e=copy.deepcopy(self.env); e['header']['recipient']=self.c.id
        with self.assertRaises(InvalidSignature): validate_envelope(e)
    def test_tampered_card(self):
        c=copy.deepcopy(self.a.card); c['name']='Impostor'
        with self.assertRaises(InvalidSignature): validate_card(c)
    def test_expiry(self):
        with self.assertRaises(ValueError): validate_envelope(self.env,now=self.env['header']['expires'])
    def test_identity_persists(self):
        self.assertEqual(Identity.load(Path(self.tmp.name)/'a','New name').card,self.a.card)
    def test_invalid_payload(self):
        with self.assertRaises(ValueError): self.a.seal(self.b.card,{'kind':'text','text':' '})
    def test_store_dedup_and_persistence(self):
        path=Path(self.tmp.name)/'store.sqlite3'; s=Store(path)
        try:
            self.assertTrue(s.put(self.env)); self.assertFalse(s.put(self.env)); self.assertEqual(len(s.ids()),1)
        finally:s.close()
        s=Store(path)
        try:self.assertEqual(s.fetch(s.ids()),[self.env])
        finally:s.close()
    def test_peer_validation(self):
        self.assertEqual(parse_peer('127.0.0.1:45871'),('127.0.0.1',45871))
        for p in ['https://example.com','127.0.0.1:0','224.0.0.1:5000','localhost:8080']:
            with self.assertRaises(ValueError):parse_peer(p)

class MeshTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.nodes=[]
    async def asyncTearDown(self):
        for n in reversed(self.nodes):await n.close()
        self.tmp.cleanup()
    async def make(self,name,ui=None):
        n=Node(Path(self.tmp.name)/name,name,host='127.0.0.1',port=0,ui_port=ui,discover=False,interval=.1)
        await n.start();self.nodes.append(n);return n
    async def test_multi_hop_and_offline_recovery(self):await demo()
    async def test_direct_delivery_dedup_receipts(self):
        a=await self.make('A'); b=await self.make('B'); a.add_peer(f'127.0.0.1:{b.port}')
        await wait_for(lambda:a.store.card(b.identity.id) is not None)
        mid=a.send(b.identity.id,'one message')
        await wait_for(lambda:a.store.history()[0]['status']=='delivered')
        env=a.store.fetch([mid])[0];b.ingest(env);b.ingest(env)
        self.assertEqual(len(b.store.history()),1); self.assertEqual(len(b.store.ids()),2)
        self.assertEqual(b.store.history()[0]['text'],'one message')
    async def test_forged_receipt_wrong_sender(self):
        a=await self.make('A'); b=await self.make('B'); c=await self.make('C');a.store.add_card(b.identity.card)
        mid=a.send(b.identity.id,'one message')
        a.ingest(c.identity.seal(a.identity.card,{'kind':'receipt','ref':mid}))
        self.assertEqual(a.store.history()[0]['status'],'queued')
    async def test_ui_security_and_send(self):
        a=await self.make('A',0);b=await self.make('B');a.store.add_card(b.identity.card)
        base=f'http://127.0.0.1:{a.ui_port}'
        async with ClientSession() as s:
            async with s.get(base+'/') as r:self.assertEqual(r.status,200);self.assertIn('GhostMesh',await r.text())
            async with s.get(base+'/app.js') as r:self.assertEqual(r.status,200)
            async with s.get(base+'/style.css') as r:self.assertEqual(r.status,200)
            async with s.get(base+'/api/state',headers={'Host':'evil.example'}) as r:self.assertEqual(r.status,403)
            body={'recipient':b.identity.id,'text':'from UI'}
            async with s.post(base+'/api/send',json=body) as r:self.assertEqual(r.status,403)
            async with s.get(base+'/api/session') as r:token=(await r.json())['token']
            async with s.post(base+'/api/send',json=body,headers={'X-GhostMesh-Token':token}) as r:self.assertEqual(r.status,201)
            async with s.get(base+'/api/state') as r:self.assertEqual((await r.json())['messages'][0]['text'],'from UI')
            async with s.get(f'http://127.0.0.1:{a.port}/api/state') as r:self.assertEqual(r.status,404)
    async def test_invalid_remote_envelope(self):
        a=await self.make('A')
        async with ClientSession() as s:
            async with s.post(f'http://127.0.0.1:{a.port}/mesh/exchange',json={'v':1,'envelopes':[{'fake':True}]}) as r:self.assertEqual(r.status,200)
        self.assertEqual(a.stats['rejected'],1);self.assertEqual(a.store.ids(),[])
    async def test_recovery_of_unprocessed_local_envelope(self):
        a=await self.make('A');b=await self.make('B')
        env=a.identity.seal(b.identity.card,{'kind':'text','text':'recover me'})
        b.store.put(env);b.recover();self.assertEqual(b.store.history()[0]['text'],'recover me')
        self.assertEqual(len(b.store.ids()),2);b.recover();self.assertEqual(len(b.store.ids()),2)

if __name__=='__main__': unittest.main()
