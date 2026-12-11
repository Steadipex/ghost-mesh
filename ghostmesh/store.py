"""Bounded persistent store-and-forward queue and local conversation history."""
import json
import sqlite3
import time
from pathlib import Path
from .crypto import validate_card, validate_envelope

MAX_ENVELOPES = 1000
MAX_CONTACTS = 256
BATCH = 24

class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(Path(path))
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS manual_peers(address TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS contacts(id TEXT PRIMARY KEY, card TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS envelopes(id TEXT PRIMARY KEY, expires INTEGER NOT NULL, body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS acknowledgements(id TEXT PRIMARY KEY, expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS messages(id TEXT PRIMARY KEY, peer TEXT NOT NULL, direction TEXT NOT NULL, text TEXT NOT NULL, created INTEGER NOT NULL, status TEXT NOT NULL, expires INTEGER NOT NULL);
        ''')
        self.db.commit()

    def close(self): self.db.close()
    def add_card(self, card):
        validate_card(card)
        old = self.card(card['id'])
        if old:
            # Pin first valid key and name; don't permit ambiguous identity changes.
            if old != card: raise ValueError('identity card conflicts with pinned identity')
            return False
        if self.db.execute('SELECT COUNT(*) FROM contacts').fetchone()[0] >= MAX_CONTACTS:
            raise ValueError('contact capacity reached')
        self.db.execute('INSERT INTO contacts VALUES (?,?)',(card['id'],json.dumps(card)))
        self.db.commit(); return True
    def card(self, id):
        row = self.db.execute('SELECT card FROM contacts WHERE id=?',(id,)).fetchone()
        return json.loads(row[0]) if row else None
    def cards(self):
        return [json.loads(r[0]) for r in self.db.execute('SELECT card FROM contacts ORDER BY id')]
    def prune(self):
        now = int(time.time())
        self.db.execute('DELETE FROM envelopes WHERE expires <= ?',(now,))
        self.db.execute('DELETE FROM acknowledgements WHERE expires <= ?',(now,))
        self.db.execute("UPDATE messages SET status='expired' WHERE direction='out' AND status='queued' AND expires <= ?",(now,))
        self.db.commit()
    def has(self,id): return self.db.execute('SELECT 1 FROM envelopes WHERE id=?',(id,)).fetchone() is not None
    def put(self, env):
        h = validate_envelope(env)
        if self.has(h['id']): return False
        self.prune()
        if self.db.execute('SELECT COUNT(*) FROM envelopes').fetchone()[0] >= MAX_ENVELOPES:
            raise ValueError('relay queue full; retry after expiry')
        self.add_card(env['card'])
        self.db.execute('INSERT INTO envelopes VALUES (?,?,?)',(h['id'],h['expires'],json.dumps(env)))
        self.db.commit(); return True
    def ids(self):
        self.prune(); return [r[0] for r in self.db.execute('SELECT id FROM envelopes ORDER BY expires,id')]
    def fetch(self, ids):
        result=[]
        now=int(time.time())
        for id in ids[:BATCH]:
            row=self.db.execute('SELECT body FROM envelopes WHERE id=? AND expires>?',(id,now)).fetchone()
            if row: result.append(json.loads(row[0]))
        return result
    def local_message(self, h, text, direction):
        peer=h['recipient'] if direction=='out' else h['sender']
        self.db.execute('INSERT OR IGNORE INTO messages VALUES (?,?,?,?,?,?,?)',(h['id'],peer,direction,text,h['created'],'queued' if direction=='out' else 'received',h['expires']))
        self.db.commit()
    def receipt(self, ref, sender):
        self.db.execute("UPDATE messages SET status='delivered' WHERE id=? AND peer=? AND direction='out'",(ref,sender)); self.db.commit()
    def history(self, peer=None):
        self.prune()
        sql='SELECT * FROM messages'; args=()
        if peer: sql+=' WHERE peer=?'; args=(peer,)
        sql+=' ORDER BY created DESC, rowid DESC LIMIT 500'
        return [dict(r) for r in reversed(list(self.db.execute(sql,args)))]

    def acknowledged(self,id):
        return self.db.execute('SELECT 1 FROM acknowledgements WHERE id=?',(id,)).fetchone() is not None
    def mark_ack(self,id,expires):
        self.db.execute('INSERT OR IGNORE INTO acknowledgements VALUES (?,?)',(id,expires)); self.db.commit()
    def local_envelopes(self,id):
        now=int(time.time())
        return [e for row in self.db.execute('SELECT body FROM envelopes WHERE expires>?',(now,)) if (e:=json.loads(row[0]))['header']['recipient']==id]
    def pending_local(self,id):
        return [e for e in self.local_envelopes(id) if not self.acknowledged(e['header']['id'])]

    def put_outgoing(self,env,text):
        h=validate_envelope(env)
        self.prune()
        if self.db.execute('SELECT COUNT(*) FROM envelopes').fetchone()[0]>=MAX_ENVELOPES:
            raise ValueError('relay queue full; retry after expiry')
        with self.db:
            self.db.execute('INSERT INTO envelopes VALUES (?,?,?)',(h['id'],h['expires'],json.dumps(env)))
            self.db.execute('INSERT INTO messages VALUES (?,?,?,?,?,?,?)',(h['id'],h['recipient'],'out',text,h['created'],'queued',h['expires']))

    def manual_peers(self):
        return [r[0] for r in self.db.execute('SELECT address FROM manual_peers ORDER BY address')]
    def save_peer(self,address):
        with self.db: self.db.execute('INSERT OR IGNORE INTO manual_peers VALUES (?)',(address,))
    def forget_peer(self,address):
        with self.db: self.db.execute('DELETE FROM manual_peers WHERE address=?',(address,))
