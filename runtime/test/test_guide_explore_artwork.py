"""Guide Explore uses one confirmed native series and its provider cover."""
from concurrent.futures import Future
import copy
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from native_recording_metadata import NativeRecordingMetadata


class GuideExploreArtwork(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory();self.addCleanup(self.folder.cleanup)
        self.root=Path(self.folder.name);database=self.root/'linuxfs/runtime/db/PgDb.sqlite'
        database.parent.mkdir(parents=True)
        connection=sqlite3.connect(database)
        try:
            connection.execute('CREATE TABLE series(seriesId INTEGER PRIMARY KEY,title TEXT,episodic INTEGER)')
            connection.executemany('INSERT INTO series VALUES(?,?,1)',[(7279160,'Regular Show'),(7273246,'Regular Show: Lost Tapes')])
            connection.commit()
        finally:connection.close()
        self.client=SimpleNamespace(url='http://fixture.invalid',user_id='fixture-user',authorization='fixture-token')
        self.client.get=Mock(side_effect=AssertionError('no library lookup required'))
        self.client.post=Mock(return_value=[dict(Name='Regular Show',ProductionYear=2010,
            ProviderIds={'Tvdb':'154181'},Overview='Series overview',ImageUrl='https://art.invalid/regular-show.jpg')])
        self.source=SimpleNamespace(client=self.client,provider_section='jellyfin.local')
        self.art=SimpleNamespace(register_url=Mock(return_value='http://10.0.2.2:11405/art/'+'a'*32+'.jpg'))
        self.adapter=NativeRecordingMetadata(self.source,self.art,self.root)
        self.addCleanup(self.adapter.pool.shutdown)

    def row(self,**kwargs):
        return dict(type='content',title='Regular Show',collectionType='series',
                    collectionId='tivo:cl.7279160',contentId='tivo:ct.7395652',
                    description='Original episode synopsis',**kwargs)

    def ready(self,row):
        key,future=self.adapter.lookup(row);future.result(timeout=2)
        return self.adapter.adapt(dict(type='contentList',content=[row]))['content'][0]

    def test_episode_years_share_series_provider_lookup_and_cover(self):
        old=self.row(movieYear=2012)
        first=self.adapter.lookup(old);first[1].result(timeout=2)
        new=dict(self.row(movieYear=2015),contentId='tivo:ct.7395653')
        second=self.adapter.lookup(new)
        self.assertEqual(first[0],second[0]);self.assertIs(first[1],second[1])
        result=self.ready(new)
        self.client.post.assert_called_once_with('Items/RemoteSearch/Series',
            {'SearchInfo':{'Name':'Regular Show'},'IncludeDisabledProviders':False})
        self.assertEqual(len(result['image']),3)
        self.assertEqual(result['contentId'],new['contentId'])
        self.assertEqual(result['description'],'Original episode synopsis')
        self.assertEqual(result['movieYear'],2015)
        self.client.get.assert_not_called()

    def test_native_collection_corrects_episode_title_without_library_media(self):
        row=dict(self.row(),title='An episode-specific heading')
        result=self.ready(row)
        self.assertEqual(self.client.post.call_args.args[1]['SearchInfo']['Name'],'Regular Show')
        self.assertEqual(result['title'],'An episode-specific heading')
        self.assertEqual(result['collectionDescription'],'Series overview')
        self.assertEqual(result['image'][0]['imageUrl'],self.art.register_url.return_value)

    def test_later_content_reuses_real_art_from_exact_native_collection(self):
        image=dict(type='image',imageType='tvShowSeriesLogo',imageUrl='https://art.invalid/verified-existing.jpg')
        self.adapter.lookup=lambda row:None
        first=self.row(image=[image]);before=copy.deepcopy(first)
        self.adapter.adapt(dict(type='contentList',content=[first]))
        later=self.row();result=self.adapter.adapt(dict(type='contentList',content=[later]))['content'][0]
        self.assertEqual(result['image'],[image]);self.assertNotIn('image',later)
        self.assertEqual(first,before)

    def test_no_cross_collection_or_account_artwork_reuse(self):
        self.adapter.lookup=lambda row:None
        self.adapter.adapt_item(self.row(image=[dict(type='image',imageUrl='https://art.invalid/cover.jpg')]))
        other=dict(self.row(),collectionId='tivo:cl.7273246',title='Regular Show: Lost Tapes')
        self.assertNotIn('image',self.adapter.adapt_item(other))
        self.client.user_id='different-account'
        self.assertNotIn('image',self.adapter.adapt_item(self.row()))

    def test_broken_native_placeholder_is_never_shared(self):
        self.adapter.lookup=lambda row:None
        self.adapter.adapt_item(self.row(image=[dict(type='image',imageUrl=
            'http:////tvbin/haxeapps/tivo_tcdui/images/collection/0/showcaseBanner.jpg')]))
        self.assertNotIn('image',self.adapter.adapt_item(self.row()))

    def test_confirmed_provider_cover_is_reused_when_later_lookup_fails(self):
        first=self.ready(self.row(movieYear=2012))
        failed=Future();failed.set_exception(OSError('provider offline'))
        self.adapter.lookup=lambda row:('failed',failed)
        result=self.adapter.adapt_item(self.row(movieYear=2015))
        self.assertEqual(result['image'],first['image'])

    def test_movie_year_still_disambiguates_movies(self):
        row=dict(self.row(movieYear=2015),collectionType='movie')
        self.adapter.lookup(row)[1].result(timeout=2)
        self.client.post.assert_called_once_with('Items/RemoteSearch/Movie',
            {'SearchInfo':{'Name':'Regular Show','Year':2015},'IncludeDisabledProviders':False})

    def test_private_vod_namespaces_are_unchanged(self):
        row=dict(self.row(),collectionId='tivo:cl.536870913',contentId='tivo:ct.536870914')
        self.assertIs(self.adapter.adapt_item(row),row);self.client.post.assert_not_called()


if __name__=='__main__':unittest.main()
