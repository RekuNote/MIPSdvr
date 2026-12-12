"""Managed completions enter native My Shows without adopting the VOD library."""
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import patch
import uuid
import json

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_native_download_inventory import Provider,native
from test_saved_vod_metadata import methods,TOOLS,SavedVodMetadata
from native_download_inventory import NativeDownloads
from torrent_media import owned


def torrent(n,kind='Movie',**fields):
    root='shows' if kind=='Episode' else 'movies'
    return dict(Id=uuid.UUID(int=n).hex,Name='Managed '+str(n),Type=kind,
        Path=f'/var/lib/opentivo-torrents/media/{root}/Title/{n}.mkv',
        _server='jellyfin.local',_torrent_download=True,RunTimeTicks=6000000000,
        DateCreated='2026-12-10T12:00:00Z',Overview='Original synopsis',**fields)


class NativeTorrentInventory(unittest.TestCase):
    def setUp(self):
        self.p=Provider([native(1,'Native recording')])
        self.rows=[];self.calls=[]
        def finished():
            self.calls.append(True);return deepcopy(self.rows)
        self.p.torrents=lambda:SimpleNamespace(finished_items=finished)
        self.p.helper=self.p._native_download_inventory=NativeDownloads(self.p)
        stub=patch('jellyfin_downloads.Downloads',return_value=SimpleNamespace(items=lambda:[]))
        stub.start();self.addCleanup(stub.stop)

    def query(self,**kw):
        return self.p.reply(dict(type='myShowsItemSearch',orderBy=['title'],count=50,**kw))

    def test_new_completion_appears_with_same_runtime_and_existing_native_ids(self):
        before=self.query()['myShowsItem']
        self.rows=[torrent(2)]
        after=self.query()['myShowsItem']
        self.assertEqual([r for r in after if r['title']=='Native recording'],before)
        added=next(r for r in after if r['title']=='Managed 2')
        self.assertEqual(added['myShowsItemId'],'tivo:rc.1073741826')
        self.assertEqual(self.p.records[0x40000002]['Id'],self.rows[0]['Id'])
        self.assertEqual(len(self.calls),2)
        self.rows=[]
        self.assertEqual(self.query()['myShowsItem'],before)

    def test_only_verified_managed_playable_local_media_is_admitted(self):
        cases=[dict(_server='jellyfin.2'),dict(_torrent_download=False),dict(CanPlay=False),
            dict(PlayAccess='Denied'),dict(IsMissing=True),dict(Type='Series'),
            dict(Path='/srv/ordinary/file.mkv'),
            dict(Path='/var/lib/opentivo-torrents/media/movies-other/file.mkv'),
            dict(Path='/var/lib/opentivo-torrents/media/movies/../../ordinary/file.mkv'),
            dict(MediaSources=[dict(Path='/srv/ordinary/alternate.mkv')])]
        for fields in cases:
            self.rows=[{**torrent(2),**fields}]
            with self.subTest(fields=fields):
                self.assertFalse(owned(self.rows[0]))
                self.assertEqual(len(self.query()['myShowsItem']),1)

    def test_duplicate_finished_rows_and_existing_copy_appear_once(self):
        row=torrent(2);self.rows=[row,deepcopy(row)]
        self.assertEqual(len(self.query()['myShowsItem']),2)
        copy={**row,'Id':uuid.UUID(int=20).hex,'_local_download':True,'_downloaded_from':row['Id']}
        self.p.helper.items=lambda:[copy,row,row]
        rows=self.query()['myShowsItem']
        self.assertEqual(len(rows),2)
        self.assertIn('tivo:rc.1073741844',[r['myShowsItemId'] for r in rows])

    def test_episode_folder_contains_only_completed_local_children(self):
        series=uuid.UUID(int=100).hex
        self.rows=[torrent(n,'Episode',SeriesId=series,SeriesName='A series',
                           IndexNumber=n,ParentIndexNumber=1) for n in (2,3)]
        rows=self.query()['myShowsItem'];folder=next(r for r in rows if r.get('isFolder'))
        self.assertEqual(folder['title'],'A series');self.assertEqual(folder['count'],2)
        children=self.query(parentMyShowsItemId=folder['myShowsItemId'])['myShowsItem']
        self.assertEqual({r['myShowsItemId'] for r in children},{'tivo:rc.1073741826','tivo:rc.1073741827'})

    def test_saved_movie_locator_is_retained_without_duplicate_visible_row(self):
        row=torrent(2);self.rows=[row];n=0x20000002
        bookmarks={str(n):dict(collectionId=f'tivo:cl.{n}',createDate='2026-12-09 00:00:00')}
        self.p.on_demand=SimpleNamespace(bookmarks=bookmarks,items={n:row},ensure_item=lambda n:None)
        visible=self.query()['myShowsItem']
        self.assertEqual(len(visible),2);self.assertNotIn(f'tivo:ctl.{n}',[r['myShowsItemId'] for r in visible])
        saved=self.query(myShowsItemId=f'tivo:ctl.{n}')['myShowsItem']
        self.assertEqual(saved[0]['myShowsItemId'],f'tivo:ctl.{n}')
        self.assertIn(str(n),bookmarks)


class TorrentMetadata(SavedVodMetadata):
    def setUp(self):
        super().setUp()
        self.item.pop('_local_download')
        self.item.update(_torrent_download=True,_server='jellyfin.local',
            Path='/var/lib/opentivo-torrents/media/movies/Saved film/movie.mkv')

    # The inherited third test removes the source's ownership marker.
    def test_other_native_recording_sources_do_not_gain_an_unrequested_ip_metadata_file(self):
        self.item.pop('_torrent_download');self.publish()
        self.assertFalse((self.etc/'opente3-jellyfin-vod').exists())


class TorrentUpdates(unittest.TestCase):
    def setUp(self):
        env={'uuid':uuid,'datetime':datetime,'recording_item':lambda item,source:item,
             'title_year':lambda item,series_title=False:(item['Name'],None),
             'preview_metadata':lambda *args:{}}
        cls=methods(TOOLS/'jellyfin_mind.py','JellyfinMind',
            ('_numbers','recording_update','recording_content','resolve_recording'),env)
        self.mind=cls();self.row=torrent(2);self.deleted=[]
        client=SimpleNamespace(delete=self.deleted.append)
        self.current=deepcopy(self.row)
        owner=SimpleNamespace(client=client,item=lambda identity:deepcopy(self.current))
        self.mind.source=SimpleNamespace(sources=[('jellyfin.local',owner)],
            client_for=lambda identity:(_ for _ in ()).throw(AssertionError('Must use local owner')))
        self.resolve=cls.resolve_recording.__get__(self.mind)
        self.mind.resolve_recording=lambda n:self.row
        self.mind.records={0x40000002:self.row};self.mind.cache={}
        self.mind.on_demand=SimpleNamespace(images=lambda *args,**kw:{})
        self.mind.recording=lambda *args:{}
        self.published=[];self.mind.publish_recording_map=lambda:self.published.append(True)

    def update(self,**kw):
        return self.mind.recording_update(dict(recordingId='tivo:rc.1073741826',**kw))

    def test_movie_and_episode_delete_only_exact_managed_library_item(self):
        for kind in ('Movie','Episode'):
            self.row['Type']=self.current['Type']=kind
            self.assertEqual(self.update(state='deleted'),dict(type='success'))
        self.assertEqual(self.deleted,['Items/'+self.row['Id']]*2)
        self.assertEqual(len(self.published),2)

    def test_replaced_path_identity_or_permission_never_deletes_dvr_or_other_media(self):
        for changes in (dict(Path='/srv/ordinary/file.mkv'),dict(Id=uuid.UUID(int=3).hex),
                        dict(CanDelete=False),dict(MediaSources=[dict(Path='/srv/other.mkv')])):
            self.current={**self.row,**changes}
            with self.subTest(changes=changes),self.assertRaises(ValueError):self.update(state='deleted')
        self.assertEqual(self.deleted,[])

    def test_unverified_managed_item_cannot_fall_through_to_recording_delete(self):
        self.row.pop('_torrent_download')
        with self.assertRaises(ValueError):self.update(state='deleted')
        self.assertEqual(self.deleted,[])

    def test_restored_recording_id_recovers_verified_completion_before_any_dvr_route(self):
        self.mind.records={};self.mind.restore={0x40000002:self.row['Id']}
        self.mind.native_downloads=lambda:SimpleNamespace(items=lambda:[self.row])
        def remember(item):
            self.mind.records[0x40000002]=item;return 0x40000002
        self.mind.remember=remember
        self.assertIs(self.resolve(0x40000002),self.row)
        self.assertTrue(self.mind.records[0x40000002]['_torrent_download'])

    def test_content_uses_exact_catalog_owner_resume_and_original_art_metadata(self):
        seen=[]
        def position(root,item,source,**kw):
            seen.append((item['Id'],item['_server'],source));return 41000
        with patch.dict(sys.modules,{'setup_linux_translation':SimpleNamespace(data_root=lambda:Path('fixture'))}), \
             patch('vod_resume.catalog_position',position):
            content=self.mind.recording_content(0x40000002,offers=False)
        self.assertEqual(content['bookmarkPosition'],41000)
        self.assertEqual(content['description'],'Original synopsis')
        self.assertEqual(seen,[(self.row['Id'],'jellyfin.local',self.mind.source)])

    def test_native_info_and_playback_responses_do_not_expose_local_provenance(self):
        env={'uuid':uuid,'datetime':datetime,'recording_item':lambda item,source:item,
             'title_year':lambda item,series_title=False:(item['Name'],None),
             'preview_metadata':lambda *args:{},'tivo_time':lambda value:value}
        cls=methods(TOOLS/'jellyfin_mind.py','JellyfinMind',
            ('item','recording','recording_content','recording_asset','_recording_state'),env)
        mind=cls();mind.records={0x40000002:self.row};mind.source=self.mind.source
        mind.resolve_recording=lambda n:self.row
        art_url='http://10.0.2.2:11408/art/fixture.png'
        mind.on_demand=SimpleNamespace(images=lambda *args,**kw:dict(imageUrl=art_url))
        with patch.dict(sys.modules,{'setup_linux_translation':SimpleNamespace(data_root=lambda:Path('fixture'))}), \
             patch('vod_resume.catalog_position',return_value=41000):
            rows=[mind.item(0x40000002,'-'),mind.recording(0x40000002,'-'),
                  mind.recording_content(0x40000002,offers=False),mind.recording_asset(0x40000002)]
        wire=json.dumps(rows)
        for internal in (self.row['Path'],'_server','_torrent_download','MediaSources','ProviderIds'):
            self.assertNotIn(internal,wire)
        self.assertIn('Original synopsis',wire);self.assertIn(art_url,wire)
        self.assertEqual(rows[-1]['url'],f'http://10.0.2.2:11408/vod/{self.row["Id"]}.ts')


if __name__=='__main__':unittest.main(verbosity=2)
