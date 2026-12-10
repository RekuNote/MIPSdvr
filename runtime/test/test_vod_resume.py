"""Resume persists visible media timestamps, never transport/read-ahead progress."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import vod_resume as resume


class ViewingPositions(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory();self.addCleanup(self.temporary.cleanup)
        self.data=Path(self.temporary.name);self.client=SimpleNamespace(
            url='http://fixture.invalid:8096/base',user_id='fixture-user',authorization='SECRET-NEVER-STORED')
        self.identity=uuid.UUID(int=1).hex;self.owner=uuid.UUID(int=101).hex
        self.folder=self.session('fixture-1');self.accept(self.identity,self.owner)

    def session(self,lease):
        (self.data/'viewer-session.json').write_text(json.dumps({'running':True,'session_id':lease}))
        folder=self.data/'linuxfs/sessions'/lease/'run';folder.mkdir(parents=True,exist_ok=True)
        return folder

    def accept(self,identity,owner,kind='vod'):
        self.folder.joinpath('opente3-vod-active').write_text(identity)
        media=self.data/'jellyfin/current-media.json';media.parent.mkdir(exist_ok=True)
        media.write_text(json.dumps(dict(session=self.folder.parent.name,kind=kind,id=identity,owner=owner)))

    def begin(self,**kwargs):
        return resume.begin(self.data,self.identity,self.owner,self.client,600000,**kwargs)

    def item(self,**kwargs):
        return dict(Id=self.identity,Type='Movie',RunTimeTicks=6000000000,**kwargs)

    def saved(self,**kwargs):return resume.position(self.data,self.item(**kwargs),self.client)

    def witness(self,seconds=101.4,**kwargs):
        self.assertIsNotNone(self.begin(**kwargs))
        witness=resume.DecoderWitness(self.data);self.assertTrue(witness.presented(seconds));return witness

    def test_open_without_presented_picture_preserves_existing_fallback(self):
        self.assertIsNotNone(self.begin(start_ms=300000))
        self.assertEqual(resume.position(self.data,self.item(),self.client,fallback=25000),25000)

    def test_presented_timestamp_removes_transport_clock_lead(self):
        self.witness(124.856)
        self.assertEqual(self.saved(),123456)
        # A wall-clock delay and a decoder control event add no viewing time.
        with patch.object(resume.time,'monotonic',return_value=1000000000):
            witness=resume.DecoderWitness(self.data);witness.control(True)
        self.assertEqual(self.saved(),123456)

    def test_transport_can_declare_its_own_timestamp_origin(self):
        self.witness(42,timestamp_offset_ms=0)
        self.assertEqual(self.saved(),42000)

    def test_paused_seek_preroll_saves_the_picture_actually_shown(self):
        witness=self.witness()
        witness.presented(31.4,paused=True);witness.control(True,0)
        self.assertEqual(self.saved(),30000)

    def test_rewind_does_not_keep_the_furthest_position(self):
        witness=self.witness(401.4)
        witness.presented(121.4,trick_mode=2);witness.control(False,-3,2)
        self.assertEqual(self.saved(),120000)

    def test_close_flushes_last_picture_without_advancing_it(self):
        with patch.object(resume.time,'monotonic',return_value=50):
            witness=self.witness(101.4)
            self.assertFalse(witness.presented(102.4))
            self.assertEqual(self.saved(),100000)
            witness.close()
        self.assertEqual(self.saved(),101000)
        self.assertFalse(witness.presented(202.4))

    def test_pause_flushes_last_picture_without_wall_clock_estimation(self):
        with patch.object(resume.time,'monotonic',return_value=50):
            witness=self.witness(101.4);witness.presented(102.4)
            witness.control(True,0)
        self.assertEqual(self.saved(),101000)

    def test_new_owner_same_item_preserves_old_bookmark_until_a_picture(self):
        old=self.witness(301.4)
        newer=uuid.UUID(int=102).hex;self.accept(self.identity,newer)
        self.assertIsNotNone(resume.begin(self.data,self.identity,newer,self.client,600000,start_ms=20000))
        self.assertEqual(self.saved(),300000)
        new=resume.DecoderWitness(self.data);self.assertTrue(new.presented(21.4))
        self.assertFalse(old.presented(501.4,paused=True));old.close()
        self.assertEqual(self.saved(),20000)

    def test_old_item_callback_cannot_write_a_new_items_bookmark(self):
        old=self.witness(301.4)
        second=uuid.UUID(int=2).hex;newer=uuid.UUID(int=102).hex;self.accept(second,newer)
        self.assertIsNotNone(resume.begin(self.data,second,newer,self.client,600000))
        self.assertFalse(old.presented(401.4,paused=True));old.close()
        self.assertEqual(self.saved(),300000)
        self.assertIsNone(resume.position(self.data,dict(self.item(),Id=second),self.client))

    def test_witness_never_rebinds_after_owner_switch(self):
        old=self.witness()
        newer=uuid.UUID(int=102).hex;self.accept(self.identity,newer)
        resume.begin(self.data,self.identity,newer,self.client,600000)
        self.assertFalse(old.presented(201.4))
        self.assertEqual(old.proof['owner'],self.owner)

    def test_unbound_old_epoch_cannot_adopt_a_new_media_owner(self):
        old=resume.DecoderWitness(self.data)
        newer=uuid.UUID(int=102).hex;self.accept(self.identity,newer)
        resume.begin(self.data,self.identity,newer,self.client,600000)
        self.assertFalse(old.presented(201.4));self.assertIsNone(old.proof)
        self.assertIsNone(self.saved())

    def test_epoch_can_capture_owner_before_gateway_publishes_its_begin_proof(self):
        witness=resume.DecoderWitness(self.data)
        self.assertIsNotNone(self.begin())
        self.assertTrue(witness.presented(101.4))
        self.assertEqual(self.saved(),100000)

    def test_same_http_track_reopen_retains_proof_and_absolute_source_clock(self):
        witness=self.witness(101.4);proof=dict(witness.proof)
        self.assertEqual(self.begin(start_ms=30000),proof)
        witness.presented(31.4);witness.close()
        self.assertEqual(self.saved(),30000)

    def test_only_explicit_fresh_epoch_can_accept_a_late_same_content_owner(self):
        old=self.witness();predecessor=old.handoff();old.close()
        ordinary=resume.DecoderWitness(self.data)
        fresh=resume.DecoderWitness(self.data,predecessor=predecessor)
        newer=uuid.UUID(int=102).hex;self.accept(self.identity,newer)
        proof=resume.begin(self.data,self.identity,newer,self.client,600000,start_ms=30000)
        self.assertEqual(proof['previous_owner'],self.owner)
        self.assertFalse(ordinary.presented(31.4));self.assertFalse(old.presented(31.4))
        self.assertIsNone(ordinary.handoff())
        self.assertTrue(fresh.presented(31.4));self.assertEqual(self.saved(),30000)

    def test_rapid_seek_handoff_requires_no_invented_intermediate_picture(self):
        old=self.witness();fresh=resume.DecoderWitness(self.data,predecessor=old.handoff());old.close()
        second=uuid.UUID(int=102).hex;self.accept(self.identity,second)
        resume.begin(self.data,self.identity,second,self.client,600000,start_ms=30000)
        # A second native STOP can precede any visible picture at this seek.
        proof=fresh.handoff();self.assertEqual(proof['owner'],second)
        self.assertEqual(self.saved(),100000)
        next_epoch=resume.DecoderWitness(self.data,predecessor=proof);fresh.close()
        third=uuid.UUID(int=103).hex;self.accept(self.identity,third)
        resume.begin(self.data,self.identity,third,self.client,600000,start_ms=20000)
        self.assertTrue(next_epoch.presented(21.4));self.assertEqual(self.saved(),20000)

    def test_explicit_epoch_handoff_rejects_account_content_and_unlinked_owners(self):
        for change in ('account','content','unlinked'):
            with self.subTest(change=change):
                self.accept(self.identity,self.owner);old=self.witness()
                fresh=resume.DecoderWitness(self.data,predecessor=old.handoff());old.close()
                identity=uuid.UUID(int=2).hex if change=='content' else self.identity
                client=SimpleNamespace(**{**vars(self.client),'user_id':'other'}) if change=='account' else self.client
                newer=uuid.uuid4().hex;self.accept(identity,newer)
                proof=resume.begin(self.data,identity,newer,client,600000,start_ms=30000)
                self.assertIsNotNone(proof)
                if change=='unlinked':
                    proof['previous_owner']=uuid.UUID(int=999).hex
                    (self.folder/resume.STATE).write_text(json.dumps(proof))
                self.assertFalse(fresh.presented(31.4))

    def test_live_epoch_never_polls_resume_files_per_picture(self):
        self.accept(self.identity,self.owner,'live')
        witness=resume.DecoderWitness(self.data)
        with patch.object(resume,'_read',side_effect=AssertionError('live frame polled disk')) as read:
            for n in range(120):self.assertFalse(witness.presented(n/60))
            read.assert_not_called()

    def test_pending_proof_polling_is_bounded_and_can_later_bind(self):
        witness=resume.DecoderWitness(self.data)
        with patch.object(resume.time,'monotonic',return_value=50):
            self.assertFalse(witness.presented(101.4))
            with patch.object(resume,'_read',side_effect=AssertionError('pending frame polled disk')) as read:
                for n in range(120):self.assertFalse(witness.presented(101.4+n/60))
                read.assert_not_called()
        self.assertIsNotNone(self.begin())
        with patch.object(resume.time,'monotonic',return_value=51):
            self.assertTrue(witness.presented(101.4))
        self.assertEqual(self.saved(),100000)

    def test_trick_and_pause_pictures_are_throttled_without_disk_reads_per_frame(self):
        with patch.object(resume.time,'monotonic',return_value=50):
            witness=self.witness()
            with patch.object(resume,'_read',side_effect=AssertionError('frame polled disk')):
                for n in range(120):self.assertFalse(witness.presented(101.4+n/60,paused=True,trick_mode=2))
            witness.close()
        self.assertEqual(self.saved(),101983)

    def test_session_switch_invalidates_previous_decoder(self):
        old=self.witness()
        self.folder=self.session('fixture-2');self.accept(self.identity,self.owner)
        self.assertIsNotNone(self.begin())
        self.assertFalse(old.presented(201.4,paused=True))
        self.assertEqual(self.saved(),100000)

    def test_stop_marker_and_live_source_reject_stale_pictures(self):
        witness=self.witness()
        self.folder.joinpath('opente3-vod-active').unlink()
        self.assertFalse(witness.presented(201.4,paused=True))
        self.accept(self.identity,self.owner,'live')
        self.assertFalse(witness.presented(201.4,paused=True))
        self.assertEqual(self.saved(),100000)

    def test_scope_includes_account_server_and_exact_media(self):
        self.witness()
        for changes in ({'user_id':'other'},{'url':'http://other.invalid:8096/base'}):
            client=SimpleNamespace(**{**vars(self.client),**changes})
            self.assertEqual(resume.position(self.data,self.item(),client,fallback=12000),12000)
        self.assertEqual(resume.position(self.data,dict(self.item(),Id=uuid.UUID(int=2).hex),self.client,fallback=12000),12000)

    def test_local_copy_requires_real_account_instead_of_synthetic_client(self):
        self.assertIsNone(resume.begin(self.data,self.identity,self.owner,None,600000))
        synthetic=SimpleNamespace(url='opentivo-local://download',user_id='local')
        self.assertIsNone(resume.begin(self.data,self.identity,self.owner,synthetic,600000))
        self.witness()
        self.assertEqual(resume.position(self.data,self.item(_local_download=True),self.client),100000)

    def test_invalid_positions_never_replace_saved_progress(self):
        witness=self.witness()
        for value in (None,True,False,'42',-100,float('nan'),float('inf'),10**500,700):
            self.assertFalse(witness.presented(value,paused=True))
        self.assertEqual(self.saved(),100000)

    def test_completed_and_watched_metadata_is_preserved(self):
        self.witness()
        original=self.item(UserData={'Played':True,'PlaybackPositionTicks':20000000})
        self.assertIsNone(resume.position(self.data,original,self.client,fallback=2000))
        self.assertEqual(original['UserData'],{'Played':True,'PlaybackPositionTicks':20000000})
        self.assertIsNone(self.saved(_metadata_only=True))

    def test_presented_end_suppresses_resume_without_marking_watched(self):
        self.witness(601.4)
        original=self.item(UserData={'Played':False})
        self.assertIsNone(resume.position(self.data,original,self.client,fallback=25000))
        self.assertEqual(original['UserData'],{'Played':False})

    def test_changed_media_duration_does_not_reuse_stale_local_progress(self):
        self.witness()
        self.assertEqual(resume.position(self.data,dict(self.item(),RunTimeTicks=9000000000),self.client,fallback=10000),10000)

    def test_record_is_atomic_private_and_contains_no_connection_secrets(self):
        self.witness()
        path=resume._path(self.data,resume.account(self.client),self.identity)
        raw=path.read_text();value=json.loads(raw)
        self.assertEqual(value['sample']['position_ms'],100000)
        self.assertNotIn('SECRET',raw);self.assertNotIn('fixture.invalid',raw);self.assertNotIn('fixture-user',raw)
        self.assertFalse(list(path.parent.glob('.resume-*')))

    def test_corrupt_record_uses_existing_provider_bookmark(self):
        self.witness();path=resume._path(self.data,resume.account(self.client),self.identity)
        path.write_text('{bad')
        self.assertEqual(resume.position(self.data,self.item(),self.client,fallback=9000),9000)


if __name__=='__main__':unittest.main()
