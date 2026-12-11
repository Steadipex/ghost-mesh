"""LAN discovery, anti-entropy synchronization and offline relay."""
import asyncio
import contextlib
import ipaddress
import json
import logging
import secrets
import socket
import time
from pathlib import Path
from aiohttp import web, ClientSession, ClientTimeout
from cryptography.exceptions import InvalidSignature, InvalidTag
from .crypto import Identity, MSG_RE, ID_RE, validate_envelope
from .store import Store, BATCH, MAX_CONTACTS, MAX_ENVELOPES

LOG = logging.getLogger('ghostmesh')
BAD = (ValueError, TypeError, KeyError, OverflowError, InvalidSignature, InvalidTag)
DISCOVERY_PORT = 45870
MAX_PEERS = 64
MAX_HTTP = 4 * 1024 * 1024

def parse_peer(value):
    if not isinstance(value,str): raise ValueError('peer must be IPv4:port')
    host, sep, port = value.rpartition(':')
    if not sep: raise ValueError('peer must be IPv4:port')
    ip = ipaddress.IPv4Address(host)
    p = int(port)
    if ip.is_multicast or ip.is_unspecified or ip.is_reserved or not 1 <= p <= 65535:
        raise ValueError('invalid peer address')
    return str(ip), p

def valid_ids(values, max_size):
    if not isinstance(values,list) or len(values)>max_size or any(not isinstance(x,str) or not MSG_RE.fullmatch(x) for x in values):
        raise ValueError('invalid message inventory')
    return list(dict.fromkeys(values))

class Discovery(asyncio.DatagramProtocol):
    def __init__(self,node): self.node=node
    def connection_made(self,transport): self.transport=transport
    def datagram_received(self,data,addr):
        if len(data)>512: return
        try:
            obj=json.loads(data)
            if obj.get('protocol')!='ghostmesh-v1' or obj.get('id')==self.node.identity.id: return
            if not isinstance(obj.get('id'),str) or not ID_RE.fullmatch(obj['id']): return
            if type(obj.get('port')) is not int: return
            self.node.add_peer(f'{addr[0]}:{obj["port"]}',manual=False)
        except (ValueError,TypeError,AttributeError): pass
    def error_received(self,exc): LOG.debug('Discovery: %s',exc)

class Node:
    def __init__(self,directory,name=None,host='0.0.0.0',port=45871,ui_port=8080,discover=True,interval=2.0,peers=()):
        self.directory=Path(directory); self.identity=Identity.load(self.directory,name)
        self.store=Store(self.directory/'mesh.sqlite3'); self.store.add_card(self.identity.card)
        self.host,self.port,self.ui_port,self.discover,self.interval=host,port,ui_port,discover,interval
        self.peers={}; self.runners=[]; self.tasks=[]; self.transport=None; self.session=None
        self.token=secrets.token_urlsafe(32)
        self.stats={'forwarded':0,'received':0,'rejected':0,'syncs':0}
        for p in self.store.manual_peers(): self.add_peer(p)
        for p in peers: self.add_peer(p)

    def add_peer(self,value,manual=True):
        host,port=parse_peer(value); key=f'{host}:{port}'
        if key in self.peers:
            if manual:
                self.peers[key]['manual']=True; self.store.save_peer(key)
            return key
        if len(self.peers)>=MAX_PEERS: raise ValueError('peer capacity reached')
        self.peers[key]={'address':key,'manual':manual,'online':False,'last_sync':None,'id':None,'error':None}
        if manual: self.store.save_peer(key)
        return key

    def send(self,recipient,text,ttl=86400):
        if recipient==self.identity.id: raise ValueError('choose another device')
        card=self.store.card(recipient)
        if card is None: raise ValueError('recipient identity is not known yet')
        env=self.identity.seal(card,{'kind':'text','text':text},ttl)
        self.store.put_outgoing(env,text)
        return env['header']['id']

    def _process_local(self,env):
        h=env['header']; payload=self.identity.open(env)
        if payload['kind']=='receipt':
            self.store.receipt(payload['ref'],h['sender']); self.store.mark_ack(h['id'],h['expires']); return
        self.store.local_message(h,payload['text'],'in')
        # Persist an acknowledgement marker with the outgoing receipt. On restart,
        # incomplete local processing is retried; duplicate receipts are harmless.
        if not self.store.acknowledged(h['id']):
            ack=self.identity.seal(env['card'],{'kind':'receipt','ref':h['id']},ttl=min(7*86400,max(60,h['expires']-int(time.time()))))
            self.store.put(ack); self.store.mark_ack(h['id'],ack['header']['expires'])

    def ingest(self,env):
        try:
            h=validate_envelope(env)
            fresh=self.store.put(env)
            if h['recipient']==self.identity.id:
                if not self.store.acknowledged(h['id']): self._process_local(env)
                if fresh: self.stats['received']+=1
            elif fresh: self.stats['forwarded']+=1
            return fresh
        except BAD:
            self.stats['rejected']+=1
            return False

    def recover(self):
        for env in self.store.pending_local(self.identity.id):
            try: self._process_local(env)
            except BAD: self.stats['rejected']+=1

    def import_cards(self,cards):
        if not isinstance(cards,list) or len(cards)>MAX_CONTACTS: raise ValueError('invalid identity inventory')
        for card in cards:
            try: self.store.add_card(card)
            except BAD: self.stats['rejected']+=1

    async def mesh_state(self,request):
        return web.json_response({'v':1,'identity':self.identity.card,'cards':self.store.cards(),'ids':self.store.ids()})

    async def mesh_exchange(self,request):
        try:
            obj=await request.json()
            if not isinstance(obj,dict) or obj.get('v')!=1: raise ValueError('invalid protocol version')
            want=valid_ids(obj.get('want',[]),BATCH)
            envelopes=obj.get('envelopes',[])
            if not isinstance(envelopes,list) or len(envelopes)>BATCH: raise ValueError('invalid batch')
            self.import_cards(obj.get('cards',[]))
            for env in envelopes: self.ingest(env)
            return web.json_response({'v':1,'envelopes':self.store.fetch(want)})
        except BAD as e: return web.json_response({'error':str(e)},status=400)

    async def _read_json(self,response):
        response.raise_for_status()
        chunks=[]; size=0
        async for chunk in response.content.iter_chunked(65536):
            size+=len(chunk)
            if size>MAX_HTTP: raise ValueError('peer response too large')
            chunks.append(chunk)
        return json.loads(b''.join(chunks))

    async def sync_peer(self,address):
        peer=self.peers.get(address)
        if peer is None: return
        base=f'http://{address}'
        try:
            async with self.session.get(base+'/mesh/state',allow_redirects=False) as response:
                state=await self._read_json(response)
            if not isinstance(state,dict) or state.get('v')!=1: raise ValueError('invalid peer protocol')
            card=state['identity']; self.store.add_card(card)
            if card['id']==self.identity.id:
                self.peers.pop(address,None); self.store.forget_peer(address); return
            if peer['id'] and peer['id']!=card['id']: raise ValueError('peer identity changed; remove and re-add address')
            peer['id']=card['id']; self.import_cards(state['cards'])
            theirs=valid_ids(state['ids'],MAX_ENVELOPES); ours=self.store.ids(); ownset=set(ours); theirset=set(theirs)
            want=[id for id in theirs if id not in ownset][:BATCH]
            give=[id for id in ours if id not in theirset][:BATCH]
            # Always exchange identity inventory, even when queues are empty.
            body={'v':1,'want':want,'envelopes':self.store.fetch(give),'cards':self.store.cards()}
            async with self.session.post(base+'/mesh/exchange',json=body,allow_redirects=False) as response:
                result=await self._read_json(response)
            if not isinstance(result,dict) or result.get('v')!=1 or not isinstance(result.get('envelopes'),list) or len(result['envelopes'])>BATCH: raise ValueError('invalid exchange')
            for env in result['envelopes']: self.ingest(env)
            peer.update(online=True,last_sync=int(time.time()),error=None); self.stats['syncs']+=1
        except asyncio.CancelledError: raise
        except Exception as e:
            peer.update(online=False,error=str(e)[:160]); LOG.debug('Sync %s: %s',address,e)

    async def sync_loop(self):
        while True:
            # Retry local deliveries/receipts after transient queue pressure or restart.
            self.store.prune()
            for env in self.store.pending_local(self.identity.id):
                try: self._process_local(env)
                except BAD: pass
            sem=asyncio.Semaphore(8)
            async def run(addr):
                async with sem: await self.sync_peer(addr)
            await asyncio.gather(*(run(addr) for addr in list(self.peers)))
            await asyncio.sleep(self.interval)

    async def discover_loop(self):
        data=json.dumps({'protocol':'ghostmesh-v1','id':self.identity.id,'port':self.port}).encode()
        while True:
            try: self.transport.sendto(data,('255.255.255.255',DISCOVERY_PORT))
            except OSError as e: LOG.debug('Broadcast failed: %s',e)
            await asyncio.sleep(3)

    @web.middleware
    async def local_guard(self,request,handler):
        # Prevent remote UI access, cross-origin mutations and DNS rebinding.
        if request.host not in {f'127.0.0.1:{self.ui_port}',f'localhost:{self.ui_port}'}:
            raise web.HTTPForbidden(text='local UI only')
        if request.method not in ('GET','HEAD') and request.headers.get('X-GhostMesh-Token')!=self.token:
            raise web.HTTPForbidden(text='invalid local session token')
        response=await handler(request)
        response.headers['Cache-Control']='no-store'
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['X-Frame-Options']='DENY'
        response.headers['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
        return response

    async def ui_state(self,request):
        self.store.prune()
        return web.json_response({'identity':self.identity.card,'contacts':[c for c in self.store.cards() if c['id']!=self.identity.id],'peers':list(self.peers.values()),'messages':self.store.history(),'queue':len(self.store.ids()),'stats':self.stats,'port':self.port,'discovery':self.discover})

    async def ui_send(self,request):
        try:
            obj=await request.json(); id=self.send(obj['recipient'],obj['text'],obj.get('ttl',86400))
            return web.json_response({'id':id},status=201)
        except BAD as e: return web.json_response({'error':str(e)},status=400)

    async def ui_peer(self,request):
        try:
            obj=await request.json(); addr=self.add_peer(obj['address']); return web.json_response({'address':addr})
        except BAD as e: return web.json_response({'error':str(e)},status=400)

    async def ui_remove(self,request):
        try:
            obj=await request.json(); host,port=parse_peer(obj['address']); addr=f'{host}:{port}'; self.peers.pop(addr,None); self.store.forget_peer(addr); return web.json_response({'ok':True})
        except BAD as e: return web.json_response({'error':str(e)},status=400)

    async def start(self):
        try:
            mesh=web.Application(client_max_size=MAX_HTTP)
            mesh.add_routes([web.get('/mesh/state',self.mesh_state),web.post('/mesh/exchange',self.mesh_exchange)])
            runner=web.AppRunner(mesh,access_log=None); await runner.setup(); self.runners.append(runner)
            site=web.TCPSite(runner,self.host,self.port); await site.start(); self.port=site._server.sockets[0].getsockname()[1]
            if self.ui_port is not None:
                ui=web.Application(middlewares=[self.local_guard],client_max_size=65536)
                assets=Path(__file__).parent/'static'
                async def index(request): return web.FileResponse(assets/'index.html')
                async def script(request): return web.FileResponse(assets/'app.js')
                async def style(request): return web.FileResponse(assets/'style.css')
                async def session(request): return web.json_response({'token':self.token})
                ui.add_routes([web.get('/',index),web.get('/app.js',script),web.get('/style.css',style),web.get('/api/session',session),web.get('/api/state',self.ui_state),web.post('/api/send',self.ui_send),web.post('/api/peer',self.ui_peer),web.post('/api/remove',self.ui_remove)])
                r=web.AppRunner(ui,access_log=None); await r.setup(); self.runners.append(r)
                site=web.TCPSite(r,'127.0.0.1',self.ui_port); await site.start(); self.ui_port=site._server.sockets[0].getsockname()[1]
            self.session=ClientSession(timeout=ClientTimeout(total=4),trust_env=False)
            self.recover()
            if self.discover:
                sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
                try:
                    sock.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
                    sock.setsockopt(socket.SOL_SOCKET,socket.SO_BROADCAST,1)
                    sock.bind(('',DISCOVERY_PORT)); sock.setblocking(False)
                    self.transport,_=await asyncio.get_running_loop().create_datagram_endpoint(lambda:Discovery(self),sock=sock)
                    self.tasks.append(asyncio.create_task(self.discover_loop()))
                except OSError as e:
                    sock.close(); self.discover=False; LOG.warning('Discovery unavailable: %s. Add peers manually.',e)
            self.tasks.append(asyncio.create_task(self.sync_loop()))
            return self
        except BaseException:
            await self.close(); raise

    async def close(self):
        for task in self.tasks: task.cancel()
        if self.tasks: await asyncio.gather(*self.tasks,return_exceptions=True)
        self.tasks.clear()
        if self.transport: self.transport.close(); self.transport=None
        if self.session: await self.session.close(); self.session=None
        for runner in reversed(self.runners): await runner.cleanup()
        self.runners.clear()
        if self.store: self.store.close(); self.store=None
