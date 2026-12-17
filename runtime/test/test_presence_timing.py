"""Authoritative position and live viewing session regressions; no real DVR."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import desktop_activity as activity
from test_desktop_activity import CacheTests,wire,hextext


class TimingTests(unittest.TestCase):
    def test_opening_desktop_does_not_reset_existing_live_viewing_timer(self):
        with tempfile.TemporaryDirectory() as temporary:
            data=Path(temporary);run=data/'linuxfs/sessions/lease/run';run.mkdir(parents=True)
            path=run/'opente3-live-channel';path.write_text('1 0 '+'a'*32);os.utime(path,(1000,1000))
            self.assertEqual(activity.live_start(data,'lease',5000,1600),4400)
    def test_recording_timeline_is_relative_to_its_beginning(self):
        position='OTACT_P\t'+'\t'.join(hextext(x) for x in ('PT33M4S','PT1M','PT1H31M'))+'\n'
        result=activity.parse(wire(kind='RECORDING').replace('OTACT_DONE',position+'OTACT_DONE'))
        self.assertEqual(result['watching']['position_seconds'],1924)

    def test_optional_unavailable_timing_does_not_hide_watching(self):
        position='OTACT_P\t'+'\t'.join(hextext(x) for x in ('invalid','PT0S','PT1H'))+'\n'
        result=activity.parse(wire(kind='RECORDING').replace('OTACT_DONE',position+'OTACT_DONE'))
        self.assertEqual(result['watching']['title'],'Actual native programme')
        self.assertNotIn('position_seconds',result['watching'])

    def test_live_buffer_position_is_not_a_viewing_duration(self):
        position='OTACT_P\t'+'\t'.join(hextext(x) for x in ('PT30M','PT0S','PT30M'))+'\n'
        self.assertNotIn('position_seconds',activity.parse(wire().replace('OTACT_DONE',position+'OTACT_DONE'))['watching'])

    def test_vod_position_requires_current_owner_and_presented_sample(self):
        with tempfile.TemporaryDirectory() as temporary:
            data=Path(temporary);run=data/'linuxfs/sessions/lease/run';run.mkdir(parents=True)
            (data/'viewer-session.json').write_text(json.dumps(dict(session_id='lease',running=True)))
            proof=dict(schema=1,session='lease',owner='a'*32,id='c'*32,account='b'*64,
                       duration_ms=3600000,start_ms=0,timestamp_offset_ms=1400)
            jellyfin=data/'jellyfin';jellyfin.mkdir()
            (jellyfin/'current-media.json').write_text(json.dumps(dict(session='lease',owner=proof['owner'],id=proof['id'],kind='vod')))
            (run/'opente3-vod-active').write_text(proof['id'])
            (run/'opente3-vod-resume-state.json').write_text(json.dumps(proof))
            folder=jellyfin/'viewing-positions'/proof['account'];folder.mkdir(parents=True)
            sample=dict(session='lease',owner=proof['owner'],position_ms=655863,duration_ms=3600000,updated_ns=1700000000*10**9)
            value=dict(account=proof['account'],id=proof['id'],claim=dict(session='lease',owner=proof['owner']),sample=sample)
            path=folder/(proof['id']+'.json');path.write_text(json.dumps(value))
            self.assertEqual(activity.vod_position(data,1700000002),655.863)
            self.assertIsNone(activity.vod_position(data,1700000010))
            self.assertEqual(activity.vod_position(data,1700000010,True),655.863)
            sample['owner']='d'*32;path.write_text(json.dumps(value))
            self.assertIsNone(activity.vod_position(data,1700000002,True))


class LiveClockTests(CacheTests):
    def test_programme_change_keeps_live_elapsed_and_new_runtime_resets_it(self):
        cache=self.cache();self.assertEqual(self.ready(cache)['watching']['elapsed_seconds'],0)
        self.now+=60;self.video();self.assertEqual(self.ready(cache)['watching']['elapsed_seconds'],60)
        self.view('lease2');self.now+=1;self.video()
        self.assertEqual(self.ready(cache)['watching']['elapsed_seconds'],0)


if __name__=='__main__':unittest.main()
