"""Real HTTP exchange, three independent identities and databases; no cloud."""
import asyncio
import json
import tempfile
import time
from pathlib import Path
from ghostmesh.node import Node

async def wait_for(predicate, timeout=12):
    end=time.monotonic()+timeout
    while not predicate():
        if time.monotonic()>end: raise TimeoutError('condition not met')
        await asyncio.sleep(.05)

async def demo():
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp); nodes=[]
        async def make(name,port=0):
            node=Node(root/name,name,host='127.0.0.1',port=port,ui_port=None,discover=False,interval=.12)
            await node.start(); nodes.append(node); return node
        try:
            alice=await make('Alice'); relay=await make('Relay'); bob=await make('Bob')
            alice.add_peer(f'127.0.0.1:{relay.port}'); bob.add_peer(f'127.0.0.1:{relay.port}')
            await wait_for(lambda:alice.store.card(bob.identity.id) is not None)
            bob_id,bob_port=bob.identity.id,bob.port
            await bob.close(); nodes.remove(bob)
            message='Emergency rendezvous: north gate.'
            start=time.monotonic(); mid=alice.send(bob_id,message)
            await wait_for(lambda:relay.store.has(mid))
            assert alice.store.history()[0]['status']=='queued'
            assert relay.store.history()==[]
            assert message not in json.dumps(relay.store.fetch([mid]))
            offline_ms=round((time.monotonic()-start)*1000,2)
            print(f'PASS: encrypted envelope reached relay while Bob was offline ({offline_ms} ms)')
            # Restart relay as well; data remains on disk. Alice never knows Bob's address.
            relay_port=relay.port; await relay.close(); nodes.remove(relay)
            relay=await make('Relay',relay_port); assert relay.store.has(mid)
            print('PASS: relay retained the envelope after restart')
            start=time.monotonic(); bob=await make('Bob',bob_port); bob.add_peer(f'127.0.0.1:{relay.port}')
            await wait_for(lambda:alice.store.history()[0]['status']=='delivered')
            assert [m['text'] for m in bob.store.history()]==[message]
            assert len(alice.peers)==1 and len(bob.peers)==1 and len(relay.store.history())==0
            elapsed=round((time.monotonic()-start)*1000,2)
            print(f'PASS: Bob received message and Alice received authenticated receipt ({elapsed} ms after reconnect)')
            print(json.dumps({'topology':'Alice <-> Relay <-> Bob','offline_to_relay_ms':offline_ms,'reconnect_to_receipt_ms':elapsed,'relay_plaintext_messages':len(relay.store.history()),'sender_status':alice.store.history()[0]['status']},indent=2))
        finally:
            for node in reversed(nodes): await node.close()

if __name__=='__main__': asyncio.run(demo())
