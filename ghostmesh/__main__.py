import argparse
import asyncio
import logging
from .node import Node

async def run(args):
    node=Node(args.data,args.name,args.host,args.port,args.ui_port,not args.no_discovery,args.interval,args.peer)
    await node.start()
    print(f'GhostMesh | {node.identity.card["name"]}\nFingerprint: {node.identity.id}\nMesh listener: {node.host}:{node.port}\nLocal dashboard: http://127.0.0.1:{node.ui_port}\nPress Ctrl+C to stop.',flush=True)
    try: await asyncio.Event().wait()
    finally: await node.close()

def main():
    p=argparse.ArgumentParser(description='Offline peer-to-peer messenger')
    p.add_argument('--data',default='ghostmesh-data',help='unique local data directory')
    p.add_argument('--name',default='Ghost',help='device name on first start')
    p.add_argument('--host',default='0.0.0.0',help='IPv4 mesh listener address')
    p.add_argument('--port',type=int,default=45871,help='mesh TCP port')
    p.add_argument('--ui-port',type=int,default=8080,help='local browser UI port')
    p.add_argument('--peer',action='append',default=[],help='direct peer IPv4:port (repeatable)')
    p.add_argument('--no-discovery',action='store_true',help='disable UDP broadcast discovery')
    p.add_argument('--interval',type=float,default=2,help='sync interval in seconds')
    p.add_argument('--verbose',action='store_true')
    args=p.parse_args()
    if args.interval<0.1 or not 0<=args.port<=65535 or not 0<=args.ui_port<=65535: p.error('invalid interval or port')
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,format='%(levelname)s %(message)s')
    try: asyncio.run(run(args))
    except KeyboardInterrupt: pass
    except (OSError,ValueError) as e: p.exit(1,f'GhostMesh: {e}\n')

if __name__=='__main__': main()
