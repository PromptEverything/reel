"""Five-minute device sign-in. The displayed code and TV-only polling secret are separate."""
import collections
import hashlib
import ipaddress
import secrets
import socket
import struct
import threading
import time
import zlib

from qrcodegen import QrCode


def qr_png(url):
    matrix=QrCode.encode_text(url,QrCode.Ecc.MEDIUM)
    size=matrix.get_size()
    scale=6
    width=(size+8)*scale
    pixels=bytearray()
    for y in range(-4,size+4):
        line=b'\x00'+b''.join((b'\x00' if matrix.get_module(x,y) else b'\xff')*scale for x in range(-4,size+4))
        pixels.extend(line*scale)
    def chunk(name,data):
        return struct.pack('>I',len(data))+name+data+struct.pack('>I',zlib.crc32(name+data))
    return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',width,width,8,0,0,0,0))+chunk(b'IDAT',zlib.compress(pixels))+chunk(b'IEND',b'')


def phone_origin(handler):
    # Use the actual receiving interface. A local companion supplies its own receiving interface.
    address=handler.connection.getsockname()[0]
    # A server listening only on loopback must never advertise a LAN interface.
    local_only=ipaddress.ip_address(handler.server.server_address[0]).is_loopback
    if not local_only and ipaddress.ip_address(handler.client_address[0]).is_loopback:
        proposed=handler.headers.get('X-Reel-Display-Interface','')
        try:
            if ipaddress.ip_address(proposed).is_private and not ipaddress.ip_address(proposed).is_loopback:address=proposed
        except ValueError:pass
    if not local_only and ipaddress.ip_address(address).is_loopback:
        for info in socket.getaddrinfo(socket.gethostname(),None,socket.AF_INET):
            candidate=ipaddress.ip_address(info[4][0])
            if candidate.is_private and not candidate.is_loopback:
                address=str(candidate);break
    from ssl import SSLSocket
    scheme='https' if isinstance(handler.connection,SSLSocket) else 'http'
    return f"{scheme}://{('['+address+']') if ':' in address else address}:{handler.server.server_port}"


class ScreenPairing:
    def __init__(self,app,error):
        self.app,self.error=app,error
        self.pending={}
        self.lock=threading.RLock()
        self.rates=collections.OrderedDict()

    def prune(self):
        now=time.monotonic()
        self.pending={k:v for k,v in self.pending.items() if v['expires']>now}

    def rate(self,key,limit):
        now=time.monotonic()
        recent=[t for t in self.rates.get(key,[]) if t>now-60]
        if len(recent)>=limit:raise self.error(429,'Please wait before trying another code.')
        self.rates[key]=recent+[now];self.rates.move_to_end(key)
        while len(self.rates)>1024:self.rates.popitem(last=False)

    def begin(self,address,origin,device):
        with self.lock:
            self.prune();self.rate(('start',address),12)
            if len(self.pending)>=128:raise self.error(429,'Try again in a few minutes.')
            code=secrets.token_hex(4).upper()
            while code in self.pending:code=secrets.token_hex(4).upper()
            secret=secrets.token_urlsafe(32)
            self.pending[code]=dict(expires=time.monotonic()+300,proof=hashlib.sha256(secret.encode()).digest(),
                                    device=device if device in ('Roku','LG TV','Google TV','TV') else 'TV',origin=origin)
            return dict(code=code,secret=secret,image='/api/pair/image/'+code+'.png',expiresIn=300)

    def image(self,code):
        with self.lock:
            self.prune()
            row=self.pending.get(code)
            if not row:raise self.error(404,'QR code expired.')
            if 'png' not in row:row['png']=qr_png(row['origin']+'/#pair='+code)
            return row['png']

    def review(self,user,code):
        with self.lock:
            self.prune();self.rate(('review',user['user_id']),30)
            row=self.pending.get(code)
            if not row or 'account' in row:raise self.error(404,'No waiting TV has that code.')
            return {'device':row['device'],'code':code,'accounts':self.app.rows('SELECT id,name FROM users WHERE id=? OR (? AND admin=0) ORDER BY name',(user['user_id'],bool(user['admin'])))}

    def approve(self,user,code,account):
        with self.lock:
            detail=self.review(user,code)
            if account not in {r['id'] for r in detail['accounts']}:raise self.error(403,'Choose an available account.')
            self.pending[code].update(account=account,approver=user['token'])
            return {'ok':True}

    def poll(self,code,secret):
        if not isinstance(secret,str) or len(secret)>100:raise self.error(400,'Invalid sign-in request.')
        with self.lock,self.app.auth_lock:
            self.prune()
            row=self.pending.get(code)
            if not row or not secrets.compare_digest(row['proof'],hashlib.sha256(secret.encode()).digest()):
                raise self.error(404,'TV sign-in expired.')
            if 'account' not in row:return None
            del self.pending[code]
            approver=self.app.one('SELECT u.id,u.admin FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=? AND s.expires>?',(row['approver'],time.time()))
            target=self.app.one('SELECT id,name,admin FROM users WHERE id=?',(row['account'],))
            if not approver or not target or (target['id']!=approver['id'] and (not approver['admin'] or target['admin'])):
                raise self.error(403,'Please start TV sign-in again.')
            return self.app.new_session(target)
