"""Episode metadata survives the native My Shows to Desktop boundary."""
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from desktop_media import Media
from desktop_myshows import MyShows


class EpisodeMetadataTests(unittest.TestCase):
    def setUp(self):
        client=SimpleNamespace()
        source=SimpleNamespace(sources=[('jellyfin',SimpleNamespace(client=client))])
        self.media=Media()
        self.media.source=lambda:source
        self.episode=dict(Id='a'*32,Name='Penny Pinching',Type='Episode',
            SeriesName='One Day at a Time',SeriesId='b'*32,Overview='An episode synopsis.',
            ParentIndexNumber=4,IndexNumber=2,RunTimeTicks=12860000000,
            DateCreated='2026-10-15T18:55:37Z',_server='jellyfin')
        self.root=[dict(myShowsItemId='tivo:cl.100',title='One Day at a Time',
                       collectionType='series',isFolder=False)]
        self.children=[dict(myShowsItemId='tivo:ct.101',title='One Day at a Time',
                           episodeTitle='Penny Pinching',isFolder=False)]
        self.service=SimpleNamespace(identity='fixture-device',media=self.media,torrents=Mock())
        def read(request):
            return dict(items=self.children if request.get('parent') else self.root,
                media_items={'tivo:ct.101':self.episode} if request.get('parent') else {},is_bottom=True)
        self.shows=MyShows(self.service,reader=read)
        self.parent=self.shows.page()['items'][0]['id']

    def test_episode_name_synopsis_and_duration_come_from_the_same_provider_item(self):
        row=self.shows.page(parent=self.parent)['items'][0]
        self.assertEqual((row['title'],row['episode'],row['description']),
                         ('Penny Pinching','Penny Pinching','An episode synopsis.'))
        self.assertEqual((row['season'],row['episode_number'],row['duration_seconds']),(4,2,1286))
        self.assertEqual(row['recorded_at'],'2026-10-15T18:55:37Z')
        self.assertEqual(row['stream_url'],'/v1/media/'+row['id']+'/stream')
        self.assertEqual(row['actions_url'],'/v1/media/'+row['id']+'/actions')
        self.assertEqual(self.media.resolve(row['id'])[0]['Id'],self.episode['Id'])

    def test_native_episode_title_is_available_without_provider_metadata(self):
        self.shows.reader=lambda request:dict(items=self.children,media_items={},is_bottom=True)
        row=self.shows.page(parent=self.parent)['items'][0]
        self.assertEqual(row['title'],'Penny Pinching')
        self.assertEqual(row['description'],'')
        self.assertEqual(row['stream_url'],'')

    def test_native_inventory_keeps_one_row_per_item_and_does_not_refetch_torrents(self):
        self.root.append(dict(myShowsItemId='tivo:rc.102',title='A completed movie',isFolder=False))
        self.service.rooms=SimpleNamespace(recordings=SimpleNamespace(database=lambda:[]))
        rows=self.shows.page()['items']
        self.assertEqual([row['title'] for row in rows],
                         ['One Day at a Time','A completed movie','Recently Deleted'])
        self.service.torrents.get.assert_not_called()
        self.service.torrents.files.assert_not_called()


if __name__=='__main__':unittest.main()
