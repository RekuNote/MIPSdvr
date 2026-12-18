"""A slow or failing server must not cost the viewer a film."""
import threading,time,types,unittest,json
from http.client import IncompleteRead
from unittest.mock import patch
from jellyfin_catalog import Jellyfin
from jellyfin_media import MediaGateway
from jellyfin_source import MultiSource

KEY='c'*32

def server(reply):
    def get(path,**_):
        result=reply(path)
        if isinstance(result,Exception):raise result
        return result
    return types.SimpleNamespace(client=types.SimpleNamespace(user_id='u',url='x',get=get))

class Owner(unittest.TestCase):
    def test_stalled_server_does_not_delay_the_right_one(self):
        gate=threading.Event();self.addCleanup(gate.set)
        stalled=server(lambda p:gate.wait(10) and ValueError('HTTP 404'));right=server(lambda p:{'Id':KEY});missing=server(lambda p:ValueError('HTTP 404'))
        source=MultiSource([('a',stalled),('b',missing),('c',right)]);started=time.monotonic()
        self.assertIs(source.source_for(KEY),right);self.assertLess(time.monotonic()-started,1);self.assertIs(source.owner[KEY],right)
    def test_unknown_item_is_not_remembered(self):
        source=MultiSource([('a',server(lambda p:ValueError('HTTP 404'))),('b',server(lambda p:ValueError('HTTP 404')))])
        self.assertIs(source.source_for(KEY),source.sources[0][1]);self.assertNotIn(KEY,source.owner)

class Steady(unittest.TestCase):
    def client(self,*replies):
        client=object.__new__(Jellyfin);self.calls=[];replies=list(replies)
        def get(path,_timeout=None,**_):
            self.calls.append(_timeout);value=replies.pop(0)
            if isinstance(value,Exception):raise value
            return value
        client.get=get;return client
    def test_slow_reply_is_asked_again(self):
        self.assertEqual(self.client(ValueError('timed out'),{'ok':1}).steady_get('x'),{'ok':1});self.assertEqual(self.calls,[6,None])
    def test_refusal_is_final(self):
        with self.assertRaises(ValueError):self.client(ValueError('Jellyfin returned HTTP 403 for x')).steady_get('x')
        self.assertEqual(len(self.calls),1)

    def test_catalog_retries_an_incomplete_idempotent_read(self):
        client=object.__new__(Jellyfin);client.url='https://jellyfin.test';client.authorization='MediaBrowser Token="test"';client.connection_stats_key=None
        client.channel_aliases=lambda:types.SimpleNamespace(request=lambda value:value,
            url=lambda url,path,params:url+'/'+path,response=lambda value:value)
        class Response:
            def __enter__(self):return self
            def __exit__(self,*args):return False
            def read(self):return json.dumps({'Id':'ok'}).encode()
        with patch('jellyfin_catalog.urlopen',side_effect=[IncompleteRead(b'partial',10),Response()]):
            self.assertEqual(client.get('Users/u/Items/x'),{'Id':'ok'})

class Permission(unittest.TestCase):
    def allowed(self,policy,item):
        client=server(lambda p:item if '/Items/' in p else {'Policy':policy}).client
        gateway=MediaGateway.__new__(MediaGateway);gateway.library_client=lambda identity:client;return gateway.permitted_library(KEY)
    def test_account_rules_still_apply(self):
        film={'Type':'Movie','Id':KEY};self.assertTrue(self.allowed({},film))
        self.assertFalse(self.allowed({'IsDisabled':True},film));self.assertFalse(self.allowed({'EnableMediaPlayback':False},film))
        self.assertFalse(self.allowed({},{'Type':'Movie','Id':'d'*32}));self.assertFalse(self.allowed({},{'Type':'Series','Id':KEY}))
        with self.assertRaises(ValueError):self.allowed({},ValueError('HTTP 404'))

class SecondOpening(unittest.TestCase):
    def test_only_an_immediate_repeat_is_declined(self):
        gateway=MediaGateway.__new__(MediaGateway);gateway.lock=threading.Lock();request=object();ask=gateway.already_opening
        self.assertFalse(ask(KEY,None));gateway.opened(KEY,0,request)
        self.assertTrue(ask(KEY,'bytes=0-'));self.assertTrue(ask(KEY,None));self.assertFalse(ask('d'*32,'bytes=0-'))
        self.assertFalse(ask(KEY,'bytes=40000000-'));self.assertFalse(ask(KEY,'nonsense'))
        gateway.forget_opening(object());self.assertTrue(ask(KEY,None));gateway.OPENING_SECONDS=0;self.assertFalse(ask(KEY,None))
        del gateway.OPENING_SECONDS;gateway.forget_opening(request);self.assertFalse(ask(KEY,None))

if __name__=='__main__':unittest.main()
