"""Real HTTP pairing, cookie and browser-origin boundary tests."""
import hashlib
import http.client
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from desktop_api import Service


class WebTests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory();root=Path(self.temporary.name)
        self.service=Service(root/'state',root/'data',media=Mock(),activity=SimpleNamespace(status=lambda:dict(schema=1,watching={'active':False},recordings=[])),
                             version=lambda:dict(version='fixture',release_sequence=1),firmware=lambda:'a'*64)
        self.service.info=lambda:dict(schema=1,name='Fixture DVR',id='fixture',version='test')
        self.service.web.info=self.service.info
        self.now=1700000000;self.service.web.pairing.clock=lambda:self.now
        self.server=ThreadingHTTPServer(('127.0.0.1',0),self.service.handler())
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.origin='http://127.0.0.1:'+str(self.server.server_port)
        self.cookie='';self.csrf=''
    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join()
        self.service.pool.shutdown(wait=True);self.temporary.cleanup()
    def request(self,path,body=None,browser=False,headers=None,method=None):
        values=dict(headers or {})
        if browser:
            values.setdefault('Origin',self.origin);values.setdefault('X-OpenTiVo-Web','1')
            if self.cookie:values.setdefault('Cookie',self.cookie)
        if body is not None:values['Content-Type']='application/json'
        connection=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=4)
        connection.request(method or ('POST' if body is not None else 'GET'),path,None if body is None else json.dumps(body),values)
        response=connection.getresponse();content=response.read();status=response.status;received=dict(response.getheaders());connection.close()
        return status,received,content
    def login(self):
        status,_,body=self.request('/v1/web-pair/code',{})
        self.assertEqual(status,200);code=json.loads(body)['code'];self.assertEqual(len(code),4)
        status,_,body=self.request('/web/pair/request',{'client_name':'Test phone'},True)
        self.assertEqual(status,200);identity=json.loads(body)['request_id']
        status,headers,body=self.request('/web/pair',dict(request_id=identity,code=code),True)
        self.assertEqual(status,200);self.cookie=headers['Set-Cookie'].split(';',1)[0];self.csrf=json.loads(body)['csrf']
        return headers,body
    def test_portal_is_public_but_inventory_requires_pairing(self):
        status,headers,body=self.request('/')
        self.assertEqual(status,200);self.assertIn(b'OpenTiVo Web',body)
        self.assertIn("frame-ancestors 'none'",headers['Content-Security-Policy'])
        self.assertEqual(self.request('/v1/activity')[0],401)
    def test_only_physical_native_screen_can_issue_or_read_pin(self):
        for path in ('/v1/web-pair/code','/v1/pair/code'):
            self.assertEqual(self.request(path,{},True)[0],403)
            self.assertEqual(self.request(path,browser=True)[0],403)
        self.assertEqual(self.service.web.pairing.code,'')
    def test_rebinding_hosts_foreign_origins_and_cross_site_fetch_are_rejected(self):
        self.assertEqual(self.request('/',headers={'Host':'attacker.invalid:'+str(self.server.server_port)})[0],403)
        self.assertEqual(self.request('/web/pair/request',{},True,{'Origin':'https://attacker.invalid'})[0],403)
        self.assertEqual(self.request('/web/session',browser=True,headers={'Sec-Fetch-Site':'cross-site'})[0],403)
    def test_pairing_returns_private_cookie_without_javascript_bearer(self):
        headers,body=self.login()
        self.assertIn('HttpOnly',headers['Set-Cookie']);self.assertIn('SameSite=Strict',headers['Set-Cookie'])
        self.assertNotIn(b'"token"',body)
        self.assertEqual(self.request('/v1/activity',browser=True)[0],200)
        stored=self.service.web.pairing.path.read_text();self.assertNotIn(self.cookie.split('=',1)[1],stored)
    def test_cookie_actions_require_correct_csrf_and_keep_desktop_pairing(self):
        self.login()
        with patch('tivo_remote.send') as send:
            self.assertEqual(self.request('/v1/remote',{'key':'PAUSE'},True)[0],401)
            send.assert_not_called()
            self.assertEqual(self.request('/v1/remote',{'key':'PAUSE'},True,{'X-OpenTiVo-CSRF':self.csrf})[0],200)
            send.assert_called_once_with(['PAUSE'],port=31340)
        self.assertEqual(len(self.service.pairing.arm()['code']),6)
    def test_paired_images_use_cookie_and_logout_revokes_it(self):
        self.login();self.service.myshows=SimpleNamespace(art=lambda identity:(b'fixture-image','image/png'))
        status,_,body=self.request('/v1/myshows/'+'a'*32+'/art',browser=True)
        self.assertEqual((status,body),(200,b'fixture-image'))
        self.assertEqual(self.request('/web/logout',{},True,{'X-OpenTiVo-CSRF':self.csrf})[0],200)
        self.assertEqual(self.request('/v1/activity',browser=True)[0],401)
    def test_web_session_expiry_does_not_accept_old_cookie(self):
        self.login();self.now+=31*86400
        self.assertFalse(json.loads(self.request('/web/session',browser=True)[2])['paired'])
        self.assertEqual(self.request('/v1/activity',browser=True)[0],401)
    def test_four_digit_code_has_five_attempt_lockout(self):
        self.service.web.pairing.arm();code=self.service.web.pairing.code
        request=self.service.web.pairing.request('Phone','127.0.0.1')
        wrong='0000' if code!='0000' else '0001'
        for _ in range(5):
            with self.assertRaises(PermissionError):self.service.web.pairing.finish(request['request_id'],wrong,'127.0.0.1')
        self.assertEqual(self.service.web.pairing.status()['code'],'')
    def test_static_assets_are_finite_allowlist_and_head_has_no_body(self):
        for path in ('/web/app.js','/web/style.css','/web/icon.svg'):
            status,headers,body=self.request(path,method='HEAD')
            self.assertEqual(status,200);self.assertEqual(body,b'');self.assertGreater(int(headers['Content-Length']),0)
        self.assertNotEqual(self.request('/web/../../etc/passwd')[0],200)


if __name__=='__main__':unittest.main()
