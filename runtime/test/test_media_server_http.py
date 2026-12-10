import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qs,urlsplit
from media_server_http import request_url,credential_identity
from jellyfin_library_cache import account_key


class MediaRouteTests(unittest.TestCase):
    def test_jellyfin_retains_routes_query_and_token_cache_identity(self):
        client=SimpleNamespace(url='http://localhost/base/',authorization='MediaBrowser Client="DVR", Token="fixture"',user_id='owner')
        url=request_url(client,'/Videos/abc/stream?static=true',mediaSourceId='source')
        self.assertEqual(urlsplit(url).path,'/base/Videos/abc/stream')
        self.assertEqual(parse_qs(urlsplit(url).query),{'static':['true'],'mediaSourceId':['source']})
        self.assertEqual(credential_identity(client),'fixture')
        before=account_key(client);client.authorization='MediaBrowser Client="New name", Token="fixture"'
        self.assertEqual(account_key(client),before)

    def test_declared_provider_hook_owns_paths(self):
        class Client:
            def request_url(self,path,**params):return 'http://fixture/part?'+path+':'+params['static']
        self.assertEqual(request_url(Client(),'Videos/abc/stream?static=true'),'http://fixture/part?Videos/abc/stream:true')

    def test_mock_unknown_attributes_cannot_become_fake_provider_hooks(self):
        client=Mock(url='http://fixture',authorization='auth')
        self.assertEqual(request_url(client,'Items/a/Download'),'http://fixture/Items/a/Download')

    def test_plex_tokens_separate_cache_owners_even_with_same_user_and_no_authorization(self):
        class Client:
            url='http://fixture';user_id='same-owner';authorization=''
            def __init__(self,token):self.token=token
            def request_headers(self):return {'X-Plex-Token':self.token}
        self.assertNotEqual(account_key(Client('first')),account_key(Client('second')))

    def test_arbitrary_origins_and_fragments_are_rejected_before_hook(self):
        client=SimpleNamespace(url='http://fixture',authorization='')
        for path in ('https://other/secret','//other/file','Items/a#secret'):
            with self.assertRaises(ValueError):request_url(client,path)


if __name__=='__main__':unittest.main()
