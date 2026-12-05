"""Real public web icons feed native partner branding without UI network waits."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import io
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.request import urlopen

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from PIL import Image
import jellyfin_artwork as art
from jellyfin_ondemand import OnDemand


def picture():
    image=Image.new('RGB',(80,40),'red')
    image.paste(Image.new('RGB',(40,40),'blue'),(40,0))
    result=io.BytesIO();image.save(result,format='PNG');return result.getvalue()


class Web:
    def __init__(self,routes):
        self.routes=routes;self.requests=[];owner=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_GET(self):
                owner.requests.append((self.path,dict(self.headers)))
                value=owner.routes.get(self.path)
                if value is None:self.send_error(404);return
                status,body,headers=value
                self.send_response(status)
                for name,data in headers.items():self.send_header(name,data)
                self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.server.daemon_threads=True
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.url='http://127.0.0.1:'+str(self.server.server_address[1])
    def close(self):self.server.shutdown();self.server.server_close();self.thread.join()


class PublicProviderImages(unittest.TestCase):
    def web(self,routes):
        server=Web(routes);self.addCleanup(server.close);return server
    def owner(self,root):
        owner=art.Artwork(SimpleNamespace(),port=0,local_logo_root=Path(root)/'logos')
        self.addCleanup(owner.server.server_close);self.addCleanup(owner.server.shutdown)
        self.addCleanup(owner.fetchers.shutdown,wait=True,cancel_futures=True)
        return owner
    def wait_idle(self,owner):
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            with owner.lock:
                if not any(state['loading'] for state in owner.provider_logos.values()):return
            time.sleep(.01)
        self.fail('Bounded fixture background work did not finish')

    def test_actual_web_icon_is_contained_without_content_crop_or_auth_headers(self):
        server=self.web({'/base/web/index.html':(200,b'<link rel="shortcut icon" href="icon.hash.png">',{}),
                         '/base/web/icon.hash.png':(200,picture(),{'Content-Type':'image/png'})})
        result=art._fetch_provider_logo(server.url+'/base')
        with Image.open(io.BytesIO(result)) as icon:
            self.assertEqual((icon.format,icon.size),('PNG',(32,32)))
            self.assertEqual(icon.getpixel((0,0))[3],0)
            self.assertEqual(icon.getpixel((1,16)),(255,0,0,255))
            self.assertEqual(icon.getpixel((30,16)),(0,0,255,255))
        self.assertEqual([path for path,_ in server.requests],['/base/web/index.html','/base/web/icon.hash.png'])
        for _,headers in server.requests:
            self.assertNotIn('Authorization',headers);self.assertNotIn('Cookie',headers)

    def test_original_manifest_icon_is_used_when_page_has_no_icon(self):
        server=self.web({'/web/index.html':(200,b'<link rel="manifest" href="manifest.json">',{}),
                         '/web/manifest.json':(200,b'{"icons":[{"src":"icons/real.png","sizes":"72x72"}]}',{}),
                         '/web/icons/real.png':(200,picture(),{})})
        self.assertTrue(art._fetch_provider_logo(server.url).startswith(b'\x89PNG'))
        self.assertEqual(len(server.requests),3)

    def test_cross_origin_links_and_redirects_never_receive_requests(self):
        external=self.web({'/external.png':(200,picture(),{})})
        server=self.web({'/web/index.html':(200,('<link rel="icon" href="'+external.url+'/external.png"><link rel="icon" href="redirect">').encode(),{}),
                         '/web/redirect':(302,b'',{'Location':external.url+'/external.png'})})
        with self.assertRaises(ValueError):art._fetch_provider_logo(server.url)
        self.assertEqual(external.requests,[])
        self.assertEqual(len(server.requests),2)

    def test_signed_or_credentialled_branding_urls_are_rejected(self):
        for value in ('https://u:p@example.test/icon.png','https://example.test/icon.png?token=secret',
                      'https://other.test/icon.png','file:///etc/private','https://example.test/icon.png#secret'):
            with self.subTest(value=value),self.assertRaises(ValueError):
                art._public_logo_url('https://example.test/base/',value)

    def test_trickling_response_cannot_extend_the_overall_background_deadline(self):
        now=[0];reads=[]
        class Response:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def geturl(self):return 'https://fixture.invalid/web/index.html'
            def read(self,*args):raise AssertionError('Unbounded fill read was used')
            def read1(self,limit):
                now[0]+=1;reads.append(limit);return b'x'
        opener=SimpleNamespace(open=lambda *args,**kwargs:Response())
        with patch.object(art,'build_opener',return_value=opener),patch.object(art,'time',SimpleNamespace(monotonic=lambda:now[0])):
            with self.assertRaises(TimeoutError):art._fetch_provider_logo('https://fixture.invalid')
        self.assertEqual(now[0],8);self.assertEqual(len(reads),8)

    def test_network_is_single_background_fetch_and_local_route_serves_actual_png(self):
        with tempfile.TemporaryDirectory() as root:
            owner=self.owner(root);started=threading.Event();release=threading.Event();calls=[]
            client=SimpleNamespace(url='https://fixture.invalid/base',user_id='account-a',authorization='NEVER FORWARD')
            payload=picture()
            # The real fetcher normally returns a validated 32px PNG.
            with Image.open(io.BytesIO(payload)) as image:
                stream=io.BytesIO();image.resize((32,32)).save(stream,format='PNG');payload=stream.getvalue()
            def slow(server):
                calls.append(server);started.set();release.wait(2);return payload
            with patch.object(art,'_fetch_provider_logo',side_effect=slow):
                before=time.monotonic()
                self.assertIsNone(owner.provider_logo(client,'jellyfin'))
                self.assertLess(time.monotonic()-before,.2)
                self.assertTrue(started.wait(1))
                self.assertIsNone(owner.provider_logo(client,'jellyfin'));self.assertEqual(len(calls),1)
                release.set();self.wait_idle(owner)
                metadata=owner.provider_logo(client,'jellyfin')
            self.assertEqual({k:v for k,v in metadata.items() if k!='imageUrl'},
                             dict(type='image',imageType='partnerSourceLogo',width=32,height=32))
            local=metadata['imageUrl'].replace('10.0.2.2','127.0.0.1')
            with urlopen(local,timeout=2) as response:
                self.assertEqual(response.headers.get_content_type(),'image/png')
                self.assertEqual(response.read(),payload)
            with patch.object(owner,'image',return_value=b'fixture-jpeg'):
                owner.allowed.add('a'*32)
                with urlopen('http://127.0.0.1:'+str(owner.port)+'/art/'+'a'*32+'.jpg',timeout=2) as response:
                    self.assertEqual(response.headers.get_content_type(),'image/jpeg')
                    self.assertEqual(response.read(),b'fixture-jpeg')

    def test_positive_disk_cache_survives_background_failure_and_account_change(self):
        with tempfile.TemporaryDirectory() as root:
            owner=self.owner(root);client=SimpleNamespace(url='https://fixture.invalid',user_id='one')
            image=Image.new('RGBA',(32,32),'red');output=io.BytesIO();image.save(output,format='PNG');payload=output.getvalue()
            with patch.object(art,'_fetch_provider_logo',return_value=payload):
                owner.provider_logo(client,'jellyfin');self.wait_idle(owner)
            old=owner.provider_logo(client,'jellyfin')
            with owner.lock:owner.provider_logos.clear()
            with patch.object(art,'_fetch_provider_logo',side_effect=TimeoutError):
                self.assertEqual(owner.provider_logo(client,'jellyfin'),old)
                self.wait_idle(owner)
                self.assertEqual(owner.provider_logo(client,'jellyfin'),old)
                other=SimpleNamespace(url=client.url,user_id='two')
                self.assertIsNone(owner.provider_logo(other,'jellyfin'))
                self.wait_idle(owner)
            self.assertEqual(len(list((Path(root)/'provider-logos').glob('*.png'))),1)

    def test_invalid_web_icon_is_not_published_as_available_branding(self):
        server=self.web({'/web/index.html':(200,b'<link rel="icon" href="bad.png">',{}),
                         '/web/bad.png':(200,b'not-an-image',{})})
        with tempfile.TemporaryDirectory() as root:
            owner=self.owner(root);client=SimpleNamespace(url=server.url,user_id='one')
            self.assertIsNone(owner.provider_logo(client,'jellyfin'));self.wait_idle(owner)
            self.assertIsNone(owner.provider_logo(client,'jellyfin'))
            self.assertFalse((Path(root)/'provider-logos').exists())

    def test_native_metadata_uses_the_actual_vod_owner_despite_live_source_choice(self):
        primary=SimpleNamespace(client=object(),provider_name='Fixture primary')
        other=SimpleNamespace(client=object(),provider_name='Fixture other')
        demand=OnDemand.__new__(OnDemand)
        demand.source=SimpleNamespace(sources=[('jellyfin',primary),('jellyfin.local',other)],preferred_section='jellyfin.local')
        calls=[]
        def logo(client,section):
            calls.append((client,section))
            return dict(type='image',imageType='partnerSourceLogo',imageUrl='http://10.0.2.2:11405/provider-logo/'+'a'*32+'.png',width=32,height=32)
        demand.artwork=SimpleNamespace(provider_logo=logo)
        result=demand.partner('jellyfin')
        self.assertEqual(calls,[(primary.client,'jellyfin')])
        self.assertEqual(result['image'][0]['imageType'],'partnerSourceLogo')
        self.assertEqual(result['displayName'],'Fixture primary')


if __name__=='__main__':unittest.main(verbosity=2)
