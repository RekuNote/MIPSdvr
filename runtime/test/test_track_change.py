"""Moving through the subtitle list must not restart the film each time."""
import threading,time,unittest
from jellyfin_media import TrackChange
from jellyfin_tracks import Tracks

OFF,ENGLISH,CZECH=(False,-1),(True,49),(True,27)


class Change(unittest.TestCase):
    def setUp(self):
        self.now=100.;self.prepared=[];self.gate=threading.Event();self.gate.set()
        def prepare(choice):self.prepared.append(choice);self.gate.wait(5)
        self.change=TrackChange(OFF,prepare,lambda:self.now)
    def at(self,seconds,choice):
        self.now=100+seconds;result=self.change.update(choice)
        if self.change.ready and self.gate.is_set():self.change.ready.wait(2);result=result or self.change.update(choice)
        return result
    def test_only_the_last_choice_restarts(self):
        for step in range(8):self.assertFalse(self.at(step*.5,(True,step)))
        self.assertEqual(self.prepared,[]);self.assertFalse(self.at(4,(True,7)));self.assertTrue(self.at(5,(True,7)));self.assertEqual(self.prepared,[(True,7)])
    def test_returning_to_the_current_choice_changes_nothing(self):
        self.assertFalse(self.at(0,CZECH));self.assertFalse(self.at(.5,OFF));self.assertFalse(self.at(30,OFF));self.assertEqual(self.prepared,[])
    def test_old_stream_plays_until_subtitles_are_here(self):
        self.gate.clear();self.at(0,ENGLISH);self.assertFalse(self.at(2,ENGLISH));self.assertFalse(self.at(10,ENGLISH));self.assertEqual(self.prepared,[ENGLISH])
        self.gate.set();self.change.ready.wait(2);self.assertTrue(self.at(10.2,ENGLISH))
    def test_a_stuck_server_does_not_block_the_choice_forever(self):
        self.gate.clear();self.at(0,ENGLISH);self.at(2,ENGLISH);self.assertTrue(self.at(22,ENGLISH));self.gate.set()
    def test_failure_still_applies_the_choice(self):
        def fail(_):raise OSError
        self.change.prepare=fail;self.at(0,ENGLISH);self.assertTrue(self.at(2,ENGLISH))


class Prepare(unittest.TestCase):
    def test_only_a_known_enabled_track_is_fetched(self):
        tracks=Tracks.__new__(Tracks);tracks.subtitles=[{'Index':27}];fetched=[];tracks.subtitle_path=fetched.append
        for choice in (OFF,(False,27),(True,5),CZECH):tracks.prepare(choice)
        self.assertEqual(fetched,[27])

    def test_menu_starts_with_full_english_subtitles(self):
        tracks=Tracks.__new__(Tracks);tracks.subtitles=[dict(Index=n,Language=l,IsForced=f) for n,(l,f) in enumerate((('ces',True),('eng',True),('ces',False),('eng',False),('eng',False)))]
        self.assertEqual([s['Index'] for s in tracks.menu_order()],[3,4,2,1,0])


if __name__=='__main__':unittest.main()
