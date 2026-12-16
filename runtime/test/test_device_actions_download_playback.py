"""Desktop Watch on DVR retains the verified download's native Resume route."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import sys,threading,unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from desktop_device_actions import DeviceActions


class DownloadPlayback(unittest.TestCase):
    def prepare(self,*,section='jellyfin.local',**changes):
        identity='a'*32
        item=dict(Id=identity,Type='Episode',Name='Chapter One',SeriesName='Example',
                  Path='/var/lib/opentivo-torrents/media/shows/Example/Season 1/Episode 1.mkv')
        item.update(changes)
        owner=SimpleNamespace(item=Mock(return_value=item),client=SimpleNamespace(
            user_id='owner',get=Mock(return_value={'Policy':{}})))
        catalog=SimpleNamespace(lock=threading.RLock(),items={},numbers={},bookmarks={})
        adapter=SimpleNamespace(source=SimpleNamespace(sources=[(section,owner)]),on_demand=catalog,
            lock=threading.RLock(),remember=Mock(return_value=0x40000001))
        downloads=SimpleNamespace(item=lambda key:None,read=lambda key:None,file=lambda key:None)
        actions=DeviceActions(lambda:adapter,downloads_factory=lambda source:downloads,play_verified=True)
        result=actions.prepare(dict(action='play',identity=identity,section=section))
        return item,adapter.remember.call_args.args[0],result

    def test_selected_completed_episode_keeps_download_provenance_for_resume_and_info(self):
        original,registered,result=self.prepare()
        self.assertIs(registered['_torrent_download'],True)
        self.assertNotIn('_torrent_download',original)
        self.assertEqual(result['_native_request'],dict(type='uiNavigate',uri='x-tivo:classicui:playback',
            parameters={'recordingId':'tivo:rc.1073741825'}))

    def test_an_external_servers_path_does_not_claim_local_download_ownership(self):
        self.assertNotIn('_torrent_download',self.prepare(section='jellyfin')[1])

    def test_an_ordinary_local_library_file_keeps_its_original_route(self):
        original,registered,_=self.prepare(Path='/ordinary/library/episode.mkv')
        self.assertIsNot(original,registered)
        self.assertNotIn('_torrent_download',registered)

    def test_mixed_local_and_external_media_sources_do_not_claim_exclusive_ownership(self):
        self.assertNotIn('_torrent_download',self.prepare(MediaSources=[dict(Path='/ordinary/library/episode.mkv')])[1])

    def test_placeholder_and_missing_items_never_acquire_completion_provenance(self):
        for flag in ('IsMissing','IsVirtualItem','IsPlaceHolder'):
            with self.subTest(flag=flag):self.assertNotIn('_torrent_download',self.prepare(**{flag:True})[1])


if __name__=='__main__':unittest.main()
