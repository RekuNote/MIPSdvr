"""An actual accepted IP decoder can have no native programme title."""
import json
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from desktop_activity import NativeActivity,parse
from vod_resume import account
from test_desktop_activity import wire


class IpActivity(unittest.TestCase):
    def test_accepted_episode_uses_presented_owner_not_highlight_and_keeps_recording(self):
        with tempfile.TemporaryDirectory() as name:
            data=Path(name);run=data/'linuxfs/sessions/lease/run';run.mkdir(parents=True)
            (data/'viewer-session.json').write_text(json.dumps(dict(session_id='lease',running=True)))
            client=SimpleNamespace(url='http://example.invalid',user_id='permitted')
            proof=dict(schema=1,session='lease',owner='a'*32,id='c'*32,account=account(client),
                       duration_ms=3600000,start_ms=0,timestamp_offset_ms=1400)
            folder=data/'jellyfin';folder.mkdir()
            (folder/'current-media.json').write_text(json.dumps(dict(session='lease',owner=proof['owner'],id=proof['id'],kind='vod',title='Wrong highlighted item')))
            (run/'opente3-vod-active').write_text(proof['id'])
            (run/'opente3-vod-resume-state.json').write_text(json.dumps(proof))
            positions=folder/'viewing-positions'/proof['account'];positions.mkdir(parents=True)
            sample=dict(session='lease',owner=proof['owner'],position_ms=1014013,duration_ms=3600000,updated_ns=1700000000*10**9)
            (positions/(proof['id']+'.json')).write_text(json.dumps(dict(account=proof['account'],id=proof['id'],claim=dict(session='lease',owner=proof['owner']),sample=sample)))
            (data/'native-video.status.json').write_text(json.dumps(dict(observed_at=100,published_video_frames=10,visible=True,owner=7,decode_thread_alive=True)))
            item=dict(Id=proof['id'],Name='Chapter One',SeriesName='Jane the Virgin',Type='Episode',ParentIndexNumber=1,IndexNumber=1,PlayAccess='Full')
            owner=SimpleNamespace(client=client,item=lambda identity:dict(item))
            media=SimpleNamespace(generation=lambda:1,source=lambda:SimpleNamespace(sources=[('jellyfin.local',owner)]))
            cache=NativeActivity(data,reader=lambda lease:parse(wire('',[(31,'Current recording',900,1100)],kind='IP_STREAM')),clock=lambda:100,wall=lambda:1700000002,media=media)
            try:
                deadline=time.monotonic()+2
                while time.monotonic()<deadline:
                    status=cache.status()
                    if status['watching']['active']:break
                    time.sleep(.002)
                watching=status['watching']
                self.assertTrue(watching['active']);self.assertEqual(watching['title'],'Jane the Virgin')
                self.assertEqual((watching['season'],watching['episode_number'],watching['episode_title']),(1,1,'Chapter One'))
                self.assertEqual(watching['position_seconds'],1014.013)
                self.assertEqual(status['recordings'][0]['title'],'Current recording')
                (run/'opente3-vod-active').write_text('d'*32)
                self.assertFalse(cache.status()['watching']['active'])
            finally:cache.close()

    def test_metadata_refuses_another_account_and_denied_items(self):
        from desktop_activity import vod_metadata
        client=SimpleNamespace(url='http://example.invalid',user_id='permitted')
        item=dict(Id='c'*32,Name='Private film',Type='Movie',PlayAccess='Denied')
        owner=SimpleNamespace(client=client,item=lambda identity:dict(item))
        media=SimpleNamespace(source=lambda:SimpleNamespace(sources=[('jellyfin.local',owner)]))
        self.assertIsNone(vod_metadata(media,dict(account='a'*64,id=item['Id'])))
        self.assertIsNone(vod_metadata(media,dict(account=account(client),id=item['Id'])))


if __name__=='__main__':unittest.main()
