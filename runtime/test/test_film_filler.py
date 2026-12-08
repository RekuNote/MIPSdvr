"""The player always receives something, and never half a packet."""
import threading,time,unittest
from jellyfin_media import Filler


def packets(data):return [data[n:n+188] for n in range(0,len(data),188)]


class Fill(unittest.TestCase):
    def setUp(self):
        self.out=bytearray();self.filler=Filler(self.out.extend);self.filler.EVERY=.05;self.addCleanup(self.filler.close)
        self.film=b''.join(bytes((0x47,1,n&255,0x10))+bytes(184) for n in range(400))
    def test_film_survives_any_block_size(self):
        for at in range(0,len(self.film),1000):self.filler.write(self.film[at:at+1000]);time.sleep(.0005)
        self.assertEqual(bytes(self.out),self.film[:len(self.film)//188*188])
    def test_filler_goes_only_between_whole_packets(self):
        self.filler.write(self.film[:300]);time.sleep(.1);self.filler.idle();self.assertEqual(len(self.out),188)
        self.filler.write(self.film[300:376]);time.sleep(.1);self.filler.idle();self.assertEqual(packets(self.out)[2],Filler.PACKET)
        self.assertEqual(len(Filler.PACKET),188);self.assertEqual((Filler.PACKET[1]&0x1f)<<8|Filler.PACKET[2],0x1fff)
    def test_a_long_wait_is_filled_then_the_film_follows(self):
        self.filler.start();time.sleep(.9);self.filler.stop();count=len(self.out)//188;self.assertGreaterEqual(count,2);self.assertEqual(set(packets(bytes(self.out))),{Filler.PACKET})
        self.filler.write(self.film);time.sleep(.5);self.assertEqual(bytes(self.out[count*188:]),self.film)
    def test_rest_of_the_old_stream_is_dropped(self):
        self.filler.write(self.film[:200]);self.filler.start();self.filler.stop();self.filler.write(self.film[:188]);self.assertTrue(all(p[0]==0x47 and len(p)==188 for p in packets(bytes(self.out))))
    def test_a_player_that_left_is_noticed(self):
        def gone(_):raise BrokenPipeError
        filler=Filler(gone);filler.EVERY=0;filler.start();time.sleep(.6)
        with self.assertRaises(BrokenPipeError):filler.stop()
        with self.assertRaises(BrokenPipeError):filler.write(self.film)
        filler.close()


if __name__=='__main__':unittest.main()
