"""Native root folders use exact collection/account art without fabricated IDs."""
from concurrent.futures import Future
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
from native_folder_art import publish, scope, identity, TTL
from jellyfin_library_cache import account_key
from jellyfin_artwork import profile_version


class NativeFolderArt(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(); self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.owner = SimpleNamespace(client=SimpleNamespace(url='https://provider.invalid', user_id='user', authorization='token-private-A'))
        self.item = dict(type='myShowsItem', myShowsItemId='tivo:cl.7279160', collectionId='tivo:cl.7279160',
                         collectionType='series', isFolder=True, count=4, title='Any native series')
        self.key = hashlib.sha256(json.dumps((account_key(self.owner.client), 'Series', 'any native series', None)).encode()).hexdigest()
        self.proxy = hashlib.md5((profile_version(self.item['title'])+':native-provider:'+self.key).encode()).hexdigest()
        self.picture = dict(type='image', imageType='showcaseBanner', imageUrl=f'http://10.0.2.2:11405/art/{self.proxy}.jpg', width=480, height=360)
        self.collection = dict(type='collection', collectionId=self.item['collectionId'], collectionType='series',
                               title=self.item['title'], image=[self.picture], secret='MUST-NOT-PERSIST')
        self.artwork = SimpleNamespace(allowed={self.proxy})

    def publish(self, **kwargs):
        return publish(self.item, self.collection, kwargs.pop('owner', self.owner), self.artwork, self.root,
                       metadata_key=kwargs.pop('metadata_key', self.key), lookup_title=self.item['title'], now=1000, **kwargs)

    def test_receipt_exact_identity_registered_account_proxy_and_no_rfi(self):
        self.assertTrue(self.publish())
        header, raw = (self.root/'7279160.native-art').read_text().split('\n', 1)
        self.assertEqual(header.split(), ['1', '7279160', '7279160', str(1000+TTL), account_key(self.owner.client)])
        saved = json.loads(raw)
        self.assertEqual(saved, {key: self.collection[key] for key in ('type', 'collectionId', 'collectionType', 'title', 'image')})
        for forbidden in ('recordingId', 'recordingFolderItem', 'MUST-NOT-PERSIST', 'token-private'):
            self.assertNotIn(forbidden, (self.root/'7279160.native-art').read_text())
        self.assertEqual(self.item['myShowsItemId'], self.item['collectionId'])

    def test_new_account_revokes_previous_receipt_before_pending_metadata(self):
        self.assertTrue(self.publish())
        other = SimpleNamespace(client=SimpleNamespace(url=self.owner.client.url, user_id='other', authorization='token-private-B'))
        self.assertEqual(scope(self.item, other, self.root), account_key(other.client))
        self.assertFalse((self.root/'7279160.native-art').exists())
        self.assertFalse(self.publish(owner=other))
        self.assertNotIn('token-private', (self.root/'7279160.native-account').read_text())

    def test_mismatched_collection_account_unregistered_and_external_images_rejected(self):
        self.collection['collectionId'] = 'tivo:cl.7339409'; self.assertFalse(self.publish())
        self.collection['collectionId'] = self.item['collectionId']
        self.assertFalse(self.publish(metadata_key='f'*64))
        self.artwork.allowed = set(); self.assertFalse(self.publish()); self.artwork.allowed.add(self.proxy)
        for value in ('https://external.invalid/image?token=SECRET', f'http://10.0.2.2:11405/art/{self.proxy}.jpg?token=SECRET',
                      'http://10.0.2.2:11405/art/'+'b'*32+'.jpg'):
            self.collection['image'] = [dict(self.picture, imageUrl=value)]
            self.assertFalse(self.publish())
        self.assertFalse((self.root/'7279160.native-art').exists())

    def test_only_native_series_folders_with_same_original_ids(self):
        for changes in ({'isFolder': False}, {'collectionType': 'movie'}, {'collectionId': 'tivo:cl.7339409'},
                        {'myShowsItemId': 'tivo:cl.536870913', 'collectionId': 'tivo:cl.536870913'},
                        {'myShowsItemId': 'tivo:rc.7279160'}):
            self.assertIsNone(identity(dict(self.item, **changes)))

    def test_actual_metadata_adapter_publishes_without_changing_original_folder_identity(self):
        from native_recording_metadata import NativeRecordingMetadata
        future = Future(); future.set_result({'Name': self.item['title'], 'ProviderIds': {'tvdb': '123'}, 'ImageUrl': 'https://art.invalid/cover.jpg'})
        artwork = SimpleNamespace(allowed=set())
        def register(key, current, title=None):
            self.assertIs(current, future); self.assertEqual(key, self.key)
            artwork.allowed.add(self.proxy)
            return self.picture['imageUrl']
        artwork.register_future = register
        helper = NativeRecordingMetadata(SimpleNamespace(), artwork, root=self.root)
        self.addCleanup(helper.pool.shutdown)
        with patch.object(helper, 'owner', return_value=self.owner), patch.object(helper, 'refresh_recordings'), patch.object(helper, 'guide_series_title', return_value=self.item['title']), patch.object(helper, 'lookup', return_value=(self.key, future)):
            result = helper.adapt_item(self.item)
        receipt = self.root/'jellyfin/native-myshows-previews/7279160.native-art'
        self.assertTrue(receipt.is_file())
        for key in ('myShowsItemId', 'collectionId', 'isFolder', 'count', 'title'):
            self.assertEqual(result[key], self.item[key])
        self.assertNotIn('recordingFolderItem', receipt.read_text())


if __name__ == '__main__':unittest.main()
