"""Signed identities and end-to-end encrypted envelopes."""
import base64
import hashlib
import json
import os
import re
import time
import uuid
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric import ed25519, x25519
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives import hashes, serialization

MAX_TTL = 7 * 86400
MAX_TEXT = 4000
ID_RE = re.compile(r'^[0-9a-f]{64}$')
MSG_RE = re.compile(r'^[0-9a-f]{32}$')

def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode()

def b64(data):
    return base64.b64encode(data).decode('ascii')

def unb64(s, length=None):
    if not isinstance(s, str):
        raise ValueError('invalid base64')
    data = base64.b64decode(s, validate=True)
    if length is not None and len(data) != length:
        raise ValueError('invalid key or signature length')
    return data

def raw(key):
    return key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)

def private_raw(key):
    return key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())

def node_id(signing_key):
    return hashlib.sha256(signing_key).hexdigest()

def validate_card(card):
    if not isinstance(card, dict) or set(card) != {'id', 'name', 'sign', 'dh', 'sig'}:
        raise ValueError('invalid identity card')
    sign = unb64(card['sign'], 32)
    unb64(card['dh'], 32)
    if card['id'] != node_id(sign) or not isinstance(card['name'], str) or not 1 <= len(card['name']) <= 40:
        raise ValueError('invalid identity')
    ed25519.Ed25519PublicKey.from_public_bytes(sign).verify(unb64(card['sig'], 64), canonical({k:v for k,v in card.items() if k != 'sig'}))
    return card

class Identity:
    def __init__(self, signing, dh, name):
        self.signing, self.dh = signing, dh
        if not isinstance(name, str) or not 1 <= len(name) <= 40:
            raise ValueError('name must contain 1–40 characters')
        self.card = {'id': node_id(raw(signing.public_key())), 'name': name, 'sign': b64(raw(signing.public_key())), 'dh': b64(raw(dh.public_key()))}
        self.card['sig'] = b64(signing.sign(canonical(self.card)))
        self.id = self.card['id']

    @classmethod
    def load(cls, directory, name=None):
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / 'identity.json'
        if path.exists():
            data = json.loads(path.read_text())
            return cls(ed25519.Ed25519PrivateKey.from_private_bytes(unb64(data['sign'],32)), x25519.X25519PrivateKey.from_private_bytes(unb64(data['dh'],32)), data['name'])
        obj = cls(ed25519.Ed25519PrivateKey.generate(), x25519.X25519PrivateKey.generate(), name or 'Ghost')
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as f:
            json.dump({'name':obj.card['name'], 'sign':b64(private_raw(obj.signing)), 'dh':b64(private_raw(obj.dh))}, f)
        return obj

    @staticmethod
    def _key(shared, header):
        return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b'GhostMesh-v1:'+canonical(header)).derive(shared)

    def seal(self, recipient, payload, ttl=86400):
        validate_card(recipient)
        if type(ttl) is not int or not 1 <= ttl <= MAX_TTL:
            raise ValueError('invalid TTL')
        validate_payload(payload)
        ephemeral = x25519.X25519PrivateKey.generate()
        now = int(time.time())
        header = {'v':1,'id':uuid.uuid4().hex,'sender':self.id,'recipient':recipient['id'],'created':now,'expires':now+ttl,'ephemeral':b64(raw(ephemeral.public_key()))}
        shared = ephemeral.exchange(x25519.X25519PublicKey.from_public_bytes(unb64(recipient['dh'],32)))
        nonce = os.urandom(12)
        env = {'header':header, 'card':self.card, 'nonce':b64(nonce), 'ciphertext':b64(AESGCM(self._key(shared, header)).encrypt(nonce, canonical(payload), canonical(header)))}
        env['sig'] = b64(self.signing.sign(canonical(env)))
        return env

    def open(self, env):
        validate_envelope(env)
        h = env['header']
        if h['recipient'] != self.id:
            raise ValueError('not addressed to this node')
        shared = self.dh.exchange(x25519.X25519PublicKey.from_public_bytes(unb64(h['ephemeral'],32)))
        plain = AESGCM(self._key(shared,h)).decrypt(unb64(env['nonce'],12),unb64(env['ciphertext']),canonical(h))
        payload = json.loads(plain)
        validate_payload(payload)
        return payload

def validate_payload(payload):
    if not isinstance(payload, dict):
        raise ValueError('invalid payload')
    if set(payload) == {'kind','text'} and payload['kind'] == 'text' and isinstance(payload['text'],str) and 1 <= len(payload['text']) <= MAX_TEXT and payload['text'].strip():
        return
    if set(payload) == {'kind','ref'} and payload['kind'] == 'receipt' and isinstance(payload['ref'],str) and MSG_RE.fullmatch(payload['ref']):
        return
    raise ValueError('invalid message payload')

def validate_envelope(env, now=None):
    now = int(time.time()) if now is None else now
    if not isinstance(env, dict) or set(env) != {'header','card','nonce','ciphertext','sig'}:
        raise ValueError('invalid envelope')
    h = env['header']
    if not isinstance(h,dict) or set(h) != {'v','id','sender','recipient','created','expires','ephemeral'} or type(h['v']) is not int or h['v'] != 1:
        raise ValueError('invalid header')
    if not all(isinstance(h[k],str) and ID_RE.fullmatch(h[k]) for k in ('sender','recipient')) or not isinstance(h['id'],str) or not MSG_RE.fullmatch(h['id']):
        raise ValueError('invalid IDs')
    if type(h['created']) is not int or type(h['expires']) is not int or not 0 < h['expires']-h['created'] <= MAX_TTL or h['created'] > now+300 or h['expires'] <= now:
        raise ValueError('expired or invalid timestamp')
    card = validate_card(env['card'])
    if card['id'] != h['sender']:
        raise ValueError('sender mismatch')
    unb64(h['ephemeral'],32); unb64(env['nonce'],12)
    if not isinstance(env['ciphertext'],str) or len(env['ciphertext']) > 100000 or not 16 <= len(unb64(env['ciphertext'])) <= 74000:
        raise ValueError('invalid ciphertext')
    ed25519.Ed25519PublicKey.from_public_bytes(unb64(card['sign'],32)).verify(unb64(env['sig'],64),canonical({k:v for k,v in env.items() if k!='sig'}))
    return h
