"""LAN browser portal: physical four-digit pairing, private cookies and CSRF.

No client secret is put in JavaScript storage, URLs, HTML or discovery replies.
The six-digit Desktop pairing contract remains independent.
"""
import hashlib
import hmac
from http.cookies import SimpleCookie, CookieError
import ipaddress
import json
from pathlib import Path
import secrets
import socket
import subprocess
import time
from urllib.parse import urlsplit

COOKIE='opentivo_web'
LIFETIME=30*86400
ASSETS=Path(__file__).with_name('web')
FILES={'/':('index.html','text/html; charset=utf-8'),
       '/web/':('index.html','text/html; charset=utf-8'),
       '/web/app.js':('app.js','text/javascript; charset=utf-8'),
       '/web/style.css':('style.css','text/css; charset=utf-8'),
       '/web/icon.svg':('icon.svg','image/svg+xml')}


def security_headers(handler):
    handler.send_header('X-Content-Type-Options','nosniff')
    handler.send_header('Referrer-Policy','no-referrer')
    handler.send_header('X-Frame-Options','DENY')
    handler.send_header('Cross-Origin-Resource-Policy','same-origin')
    handler.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")


class Portal:
    def __init__(self,pairing,info,assets=ASSETS):
        self.pairing=pairing;self.info=info;self.assets=Path(assets)

    @staticmethod
    def host_allowed(handler):
        try:
            parsed=urlsplit('http://'+handler.headers.get('Host',''))
            if parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment or (parsed.port or 80)!=handler.server.server_port:return False
            host=parsed.hostname
            if not host:return False
            host=host.lower().rstrip('.')
            if host in ('localhost',socket.gethostname().lower(),socket.gethostname().lower()+'.local'):return True
            address=ipaddress.ip_address(host)
            actual=ipaddress.ip_address(handler.connection.getsockname()[0])
            return address==actual
        except (ValueError,OSError,AttributeError):return False

    @classmethod
    def same_origin(cls,handler):
        if not cls.host_allowed(handler):return False
        origin=handler.headers.get('Origin')
        if origin and origin!='http://'+handler.headers.get('Host',''):return False
        return handler.headers.get('Sec-Fetch-Site','same-origin') in ('same-origin','none')

    @staticmethod
    def csrf(token):return hmac.new(token.encode(),b'opentivo-web-csrf',hashlib.sha256).hexdigest()

    def token(self,handler):
        try:
            raw=handler.headers.get('Cookie','')
            if len(raw)>4096:return ''
            cookies=SimpleCookie();cookies.load(raw)
            return cookies[COOKIE].value if COOKIE in cookies else ''
        except CookieError:return ''

    def valid(self,token):
        if not token or len(token)>128:return False
        digest=hashlib.sha256(token.encode()).hexdigest()
        with self.pairing.lock:
            row=self.pairing.clients.get(digest) or {};created=row.get('created')
            return type(created) in (int,float) and 0<=self.pairing.clock()-created<LIFETIME

    def authorization(self,handler):
        # Recording artwork may make an internal loopback request. That path
        # can forward this cookie token as a bearer; a browser cannot obtain it.
        header=handler.headers.get('Authorization','')
        if handler.local() and header.startswith('Bearer ') and self.valid(header[7:]):return header[7:]
        token=self.token(handler)
        if not self.same_origin(handler) or not self.valid(token):return ''
        if handler.command=='POST' and not secrets.compare_digest(handler.headers.get('X-OpenTiVo-CSRF',''),self.csrf(token)):return ''
        return token

    def get(self,handler,path,head=False):
        if path not in FILES and path!='/web/session':return False
        if not self.same_origin(handler):handler.reply(403,{'error':'Open the DVR’s local network address'},head);return True
        if path=='/web/session':
            token=self.token(handler);paired=self.valid(token)
            handler.reply(200,dict(paired=paired,csrf=self.csrf(token) if paired else '',device=self.info()),head)
            return True
        name,kind=FILES[path]
        body=(self.assets/name).read_bytes()
        handler.send_response(200);handler.send_header('Content-Type',kind)
        handler.send_header('Cache-Control','no-store');handler.send_header('Content-Length',str(len(body)));handler.end_headers()
        if not head:handler.wfile.write(body)
        return True

    def post(self,handler,path):
        if path not in ('/web/pair/request','/web/pair','/web/logout'):return False
        if not self.same_origin(handler) or handler.headers.get('X-OpenTiVo-Web')!='1':
            handler.reply(403,{'error':'Use OpenTiVo Web on this DVR'});return True
        row=handler.body();peer=handler.client_address[0]
        if path=='/web/pair/request':
            handler.reply(200,self.pairing.request(row.get('client_name') or 'Web browser',peer));return True
        if path=='/web/logout':
            token=self.authorization(handler)
            if not token:handler.reply(401,{'error':'Pair this browser first'});return True
            from desktop_updates import atomic
            with self.pairing.lock:
                self.pairing.clients.pop(hashlib.sha256(token.encode()).hexdigest(),None)
                atomic(self.pairing.path,self.pairing.clients)
            self.cookie_reply(handler,dict(ok=True),'',0);return True
        token=self.pairing.finish(row.get('request_id'),row.get('code'),peer)
        from desktop_updates import atomic
        with self.pairing.lock:
            now=self.pairing.clock()
            clients={k:v for k,v in self.pairing.clients.items() if 0<=now-v.get('created',0)<LIFETIME}
            self.pairing.clients=dict(sorted(clients.items(),key=lambda item:item[1]['created'])[-64:])
            atomic(self.pairing.path,self.pairing.clients)
        self.cookie_reply(handler,dict(paired=True,csrf=self.csrf(token),device=self.info()),token,LIFETIME)
        return True

    @staticmethod
    def cookie_reply(handler,value,token,age):
        body=json.dumps(value).encode()
        handler.send_response(200)
        handler.send_header('Set-Cookie',f'{COOKIE}={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={age}')
        handler.send_header('Content-Type','application/json; charset=utf-8');handler.send_header('Cache-Control','no-store')
        handler.send_header('Content-Length',str(len(body)));handler.end_headers();handler.wfile.write(body)

    def status(self):
        value=self.pairing.status();urls=[]
        try:
            result=subprocess.run(['ip','-j','route','get','1.1.1.1'],capture_output=True,text=True,timeout=1,check=True)
            address=json.loads(result.stdout)[0].get('prefsrc')
            if address and ipaddress.ip_address(address).is_private:urls.append('http://'+address+':11440/')
        except (OSError,ValueError,IndexError,subprocess.SubprocessError):pass
        return dict(value,urls=urls)
