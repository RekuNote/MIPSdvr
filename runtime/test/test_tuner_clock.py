"""PCR/PES clocks survive reconnects without rewriting native transport bytes."""
import io
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError,URLError

sys.path.insert(0,str(Path(__file__).resolve().parent.parent/'tools'))
from tuner_clock import ClockStats,TuneEpoch,WRAP,CLOCK_RATE,pes_stamp,unwrap
import tuner_feeder


def stamp(value,prefix=2):
    value%=WRAP
    return bytes([(prefix<<4)|((value>>29)&14)|1,(value>>22)&255,((value>>14)&254)|1,(value>>7)&255,((value<<1)&254)|1])


def pes(pts,dts=None):
    return b'\x00\x00\x01\xe0\x00\x00\x80'+bytes([0xc0 if dts is not None else 0x80,10 if dts is not None else 5])+stamp(pts,3 if dts is not None else 2)+(stamp(dts,1) if dts is not None else b'')


def packet(*,pcr=None,payload=b'',pid=256,pusi=False,counter=0,discontinuity=False):
    head=bytes([0x47,(pid>>8)|(0x40 if pusi else 0),pid&255,(0x30 if payload else 0x20)|counter])
    length=183-len(payload)
    if length<7 and pcr is not None:raise ValueError('Fixture adaptation field too small')
    field=bytes([(0x10 if pcr is not None else 0)|(0x80 if discontinuity else 0)]) if length else b''
    if pcr is not None:
        value=pcr%WRAP
        field+=bytes([(value>>25)&255,(value>>17)&255,(value>>9)&255,(value>>1)&255,((value&1)<<7)|0x7e,0])
    return head+bytes([length])+field+bytes([255])*(length-len(field))+payload


class ClockPackets(unittest.TestCase):
    def test_pcr_and_pts_dts_highwater(self):
        clock=ClockStats();clock.feed(packet(pcr=90000,payload=pes(150000,120000),pusi=True))
        self.assertEqual(clock.highwater,150000);self.assertEqual(clock.samples,1)
        self.assertEqual(clock.pts_samples,1);self.assertEqual(clock.dts_samples,1)
        self.assertEqual(clock.snapshot()['highest_timestamp_seconds'],150000/CLOCK_RATE)

    def test_every_network_read_boundary_preserves_packet_and_pes(self):
        raw=packet(pcr=90000,payload=pes(150000,120000),pusi=True)+packet(pcr=180000)
        for boundary in range(1,len(raw)):
            clock=ClockStats();clock.feed(raw[:boundary]);clock.feed(raw[boundary:])
            self.assertEqual((clock.samples,clock.highwater,clock.pts_samples,clock.dts_samples),(2,180000,1,1))
            self.assertEqual(clock.tail,b'')

    def test_pes_header_crosses_ts_packet_boundary(self):
        data=pes(240000,210000);clock=ClockStats()
        clock.feed(packet(payload=data[:7],pusi=True,counter=3))
        clock.feed(packet(payload=data[7:],counter=4))
        self.assertEqual((clock.highwater,clock.pts_samples,clock.dts_samples),(240000,1,1))
        self.assertFalse(clock.headers)

    def test_all_pes_header_split_positions(self):
        data=pes(240000,210000)
        for boundary in range(1,len(data)):
            clock=ClockStats();clock.feed(packet(payload=data[:boundary],pusi=True,counter=15))
            clock.feed(packet(payload=data[boundary:],counter=0))
            self.assertEqual((clock.highwater,clock.pts_samples,clock.dts_samples),(240000,1,1))

    def test_lost_pes_payload_is_not_concatenated(self):
        data=pes(240000,210000);clock=ClockStats()
        clock.feed(packet(payload=data[:7],pusi=True,counter=3));clock.feed(packet(payload=data[7:],counter=5))
        self.assertIsNone(clock.highwater);self.assertFalse(clock.headers)

    def test_duplicate_continuation_does_not_duplicate_header_bytes(self):
        data=pes(240000,210000);clock=ClockStats()
        clock.feed(packet(payload=data[:7],pusi=True,counter=3))
        middle=packet(payload=data[7:11],counter=4);clock.feed(middle);clock.feed(middle)
        clock.feed(packet(payload=data[11:],counter=5))
        self.assertEqual((clock.pts_samples,clock.dts_samples),(1,1))

    def test_new_connection_drops_old_partial_packets_and_pes(self):
        clock=ClockStats();clock.feed(packet(pcr=90000));clock.feed(packet(pcr=180000)[:90])
        clock.begin_stream(3);self.assertEqual(clock.tail,b'');clock.feed(packet(pcr=360000))
        self.assertEqual(clock.samples,2);self.assertEqual(clock.highwater,360000)
        self.assertEqual(clock.backward_jumps,0)

    def test_33_bit_pcr_pts_dts_wrap_remains_forward(self):
        clock=ClockStats();clock.feed(packet(pcr=WRAP-90000,payload=pes(WRAP-30000,WRAP-45000),pusi=True))
        clock.feed(packet(pcr=90000,payload=pes(150000,120000),pusi=True,counter=1))
        self.assertEqual(clock.highwater,WRAP+150000);self.assertEqual(clock.ticks,180000)
        self.assertEqual(clock.backward_jumps,0)

    def test_idle_multiple_wraps_uses_next_mux_offset_anchor(self):
        clock=ClockStats();clock.feed(packet(pcr=90000));offset=(3*WRAP+180000)/CLOCK_RATE
        clock.begin_stream(offset);clock.feed(packet(pcr=270000,payload=pes(300000),pusi=True))
        self.assertEqual(clock.highwater,3*WRAP+300000)
        self.assertEqual(clock.ticks,3*WRAP+180000)

    def test_bad_markers_and_tables_do_not_become_timestamps(self):
        clock=ClockStats();body=bytearray(pes(240000));body[11]&=0xfe
        clock.feed(packet(payload=bytes(body),pusi=True));clock.feed(packet(payload=b'\x00\x00\xb0table',pid=0,pusi=True))
        self.assertIsNone(clock.highwater);self.assertEqual(clock.pts_samples,0)

    def test_transport_error_and_invalid_adaptation_do_not_advance_clock(self):
        clock=ClockStats();bad=bytearray(packet(pcr=90000));bad[1]|=0x80;clock.feed(bytes(bad))
        bad=bytearray(packet(pcr=90000));bad[4]=255;clock.feed(bytes(bad))
        self.assertIsNone(clock.highwater);self.assertEqual(clock.samples,0)

    def test_pes_header_cache_is_bounded(self):
        clock=ClockStats()
        for pid in range(500):clock.feed(packet(payload=b'\x00',pid=pid,pusi=True))
        self.assertLessEqual(len(clock.headers),64)

    def test_cross_stream_backward_jump_is_visible_in_status(self):
        clock=ClockStats();clock.begin_stream(0);clock.feed(packet(pcr=300000))
        clock.begin_stream(0);clock.feed(packet(pcr=90000))
        status=clock.snapshot();self.assertEqual(status['backward_jumps'],1);self.assertEqual(status['upstream_reopens'],1)
        self.assertEqual(clock.highwater,300000)

    def test_discontinuity_flag_is_observed_without_resetting_epoch(self):
        clock=ClockStats();clock.feed(packet(pcr=90000));clock.begin_stream(2)
        clock.feed(packet(pcr=270000,discontinuity=True))
        self.assertEqual(clock.highwater,270000);self.assertEqual(clock.discontinuities,1)


class EpochPolicy(unittest.TestCase):
    def test_first_zero_then_elapsed_time(self):
        epoch=TuneEpoch('same');self.assertEqual(epoch.offset(10),0);self.assertEqual(epoch.offset(13),3)

    def test_microsecond_offsets_are_decimal_ffmpeg_durations(self):
        epoch=TuneEpoch('same');epoch.offset(10);value=epoch.offset(10.000001)
        self.assertEqual(value,.001);self.assertNotIn('e',str(value))

    def test_clock_highwater_bounds_fast_mux_or_wall_clock(self):
        epoch=TuneEpoch('same');epoch.offset(10);epoch.clock.feed(packet(pcr=90000,payload=pes(900000,850000),pusi=True))
        self.assertAlmostEqual(epoch.offset(11),10.1);self.assertEqual(epoch.offset(30),20)

    def test_clock_regression_cannot_lower_highwater(self):
        epoch=TuneEpoch('same');epoch.offset(10);epoch.clock.feed(packet(pcr=900000));epoch.clock.feed(packet(pcr=100000))
        self.assertAlmostEqual(epoch.offset(11),10.1)

    def test_backwards_monotonic_test_input_is_clamped(self):
        epoch=TuneEpoch('same');epoch.offset(10);self.assertEqual(epoch.offset(9),0)

    def test_independent_tuners_and_epochs_never_alias(self):
        first=TuneEpoch('same');second=TuneEpoch('same');first.clock.feed(packet(pcr=900000))
        self.assertIsNone(second.clock.highwater);self.assertIsNot(first.clock,second.clock)
        a=tuner_feeder.Tuner(0,object(),'unused');b=tuner_feeder.Tuner(1,object(),'unused')
        self.assertIsNot(a.clock,b.clock)


class FeederEpochs(unittest.TestCase):
    def tuner(self):
        source=SimpleNamespace(client=object());tuner=tuner_feeder.Tuner(0,source,'unused')
        tuner.owner_worker=object()  # Unit policy fixture; no background thread.
        return tuner
    def start(self,tuner,identity):
        with patch.object(tuner_feeder,'tuned',return_value=identity),tuner.lock:tuner.start()
        return tuner.owner

    def test_same_channel_stop_start_keeps_clock_and_epoch(self):
        tuner=self.tuner();old=self.start(tuner,'same');clock=tuner.clock;epoch=tuner.epoch
        clock.feed(packet(pcr=900000));tuner.stop();new=self.start(tuner,'same')
        self.assertIs(new.epoch,epoch);self.assertIs(tuner.clock,clock);self.assertEqual(clock.highwater,900000)
        self.assertIsNot(old,new)

    def test_actual_retune_resets_epoch_even_when_returning_to_prior_channel(self):
        tuner=self.tuner();first=self.start(tuner,'one');first.epoch.clock.feed(packet(pcr=900000))
        tuner.stop();second=self.start(tuner,'two');tuner.stop();third=self.start(tuner,'one')
        self.assertIsNot(first.epoch,second.epoch);self.assertIsNot(first.epoch,third.epoch)
        self.assertIsNone(second.epoch.clock.highwater);self.assertIsNone(third.epoch.clock.highwater)

    def test_existing_live_stream_gets_offset_and_native_modes_unchanged(self):
        import jellyfin_media
        tuner=self.tuner();ticket=self.start(tuner,'same');ticket.epoch.clock.feed(packet(pcr=900000))
        with patch.object(jellyfin_media,'LiveStream',return_value=object()) as construct:
            tuner._open_stream('same',tuner.source,ticket=ticket)
        self.assertAlmostEqual(construct.call_args.kwargs['timestamp_offset'],10.1)
        self.assertEqual(construct.call_args.kwargs['best'],True);self.assertEqual(construct.call_args.kwargs['realtime'],True)

    def test_source_transport_failure_keeps_its_owner_without_provider_rediscovery(self):
        import jellyfin_media,jellyfin_source
        for error in (TimeoutError(),URLError('fixture'),HTTPError('http://fixture',502,'Bad gateway',{},None)):
            with self.subTest(error=type(error).__name__):
                tuner=self.tuner();ticket=self.start(tuner,'same')
                with patch.object(jellyfin_media,'LiveStream',side_effect=error),patch.object(jellyfin_source,'configured_source') as rebuild:
                    with self.assertRaises(type(error)):tuner._open_stream('same',tuner.source,ticket=ticket)
                    rebuild.assert_not_called()

    def test_wrapped_gateway_failure_does_not_refresh_unrelated_providers(self):
        import jellyfin_media,jellyfin_source
        error=ValueError('Jellyfin returned HTTP 502');error.__cause__=HTTPError('http://fixture',502,'Bad gateway',{},None)
        tuner=self.tuner();ticket=self.start(tuner,'same')
        with patch.object(jellyfin_media,'LiveStream',side_effect=error),patch.object(jellyfin_source,'configured_source') as rebuild:
            with self.assertRaises(ValueError):tuner._open_stream('same',tuner.source,ticket=ticket)
            rebuild.assert_not_called()

    def test_cancelled_same_channel_ticket_cannot_touch_new_epoch(self):
        import jellyfin_media,jellyfin_source
        tuner=self.tuner();old=self.start(tuner,'same');tuner.stop();latest=self.start(tuner,'same')
        with patch.object(jellyfin_media,'LiveStream') as construct,patch.object(jellyfin_source,'configured_source') as configure:
            with self.assertRaises(RuntimeError):tuner._open_stream('same',tuner.source,ticket=old)
        self.assertIsNone(latest.epoch.origin);self.assertEqual(latest.timestamp_offset,0)
        construct.assert_not_called();configure.assert_not_called()

    def test_retry_recomputes_elapsed_offset_without_resetting_observation(self):
        import jellyfin_media,jellyfin_source
        tuner=self.tuner();ticket=self.start(tuner,'same');ticket.epoch.clock.feed(packet(pcr=900000))
        with patch.object(ticket.epoch,'offset',side_effect=[10.1,10.1,12,14]),patch.object(jellyfin_media,'LiveStream',side_effect=[ValueError('fixture'),object()]) as construct,patch.object(jellyfin_source,'configured_source',return_value=tuner.source):
            tuner._open_stream('same',tuner.source,ticket=ticket)
        self.assertEqual([call.kwargs['timestamp_offset'] for call in construct.call_args_list],[10.1,14])
        self.assertEqual(ticket.epoch.clock.highwater,900000)


if __name__=='__main__':unittest.main()
