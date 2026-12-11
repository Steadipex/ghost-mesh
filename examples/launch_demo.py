"""Start three independent local nodes and open their dashboards. Ctrl+C stops all."""
import asyncio
import webbrowser
from pathlib import Path
from ghostmesh.node import Node

async def main():
    root=Path('demo-data'); nodes=[]
    try:
        # Fixed ports make saved manual peers reusable. Use a separate directory for each node.
        for name,port,ui,peers in [
            ('Alice',45901,8091,['127.0.0.1:45902']),
            ('Relay',45902,8092,['127.0.0.1:45901','127.0.0.1:45903']),
            ('Bob',45903,8093,['127.0.0.1:45902']),
        ]:
            n=Node(root/name,name,host='127.0.0.1',port=port,ui_port=ui,discover=False,interval=.8,peers=peers)
            await n.start(); nodes.append(n)
            print(f'{name:5} http://127.0.0.1:{ui}',flush=True)
        print('Select Bob in Alice\'s dashboard and send a message. Alice and Bob have no direct link. Ctrl+C stops all nodes.',flush=True)
        for n in nodes: webbrowser.open(f'http://127.0.0.1:{n.ui_port}')
        await asyncio.Event().wait()
    finally:
        for n in reversed(nodes): await n.close()

if __name__=='__main__':
    try: asyncio.run(main())
    except KeyboardInterrupt: pass
