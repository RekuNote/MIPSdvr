"""Sound on two-core machines: buffering, and its own process."""
import os,signal,sys,tempfile,threading,time,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from firmware_audio import PcmBuffer

STAND_IN='''import os,sys
with open(LOG,'a',buffering=1) as f:
    print('start',os.getpid(),file=f)
    for line in sys.stdin:print(line.strip(),file=f)
    print('end',file=f)
'''
MONO=(32000,16,1);BLOCK=32000//50*2


class Buffer(unittest.TestCase):
    def played(self,buffer,events):
        """Bytes handed to the device at each (time, blocks received)."""
        out=[]
        for now,blocks in events:
            if blocks:buffer.push(b'\1'*(BLOCK*blocks),now)
            out.append(sum(map(len,buffer.ready(now)))//BLOCK)
        return out

    def test_beep_with_an_80_ms_hole_plays_whole_on_a_slow_machine(self):
        events=[(0,1),(.02,1),(.10,2),(.12,1)]
        self.assertEqual(self.played(PcmBuffer(MONO,slow=True),events),[0,0,4,1])
        self.assertEqual(self.played(PcmBuffer(MONO,slow=False),events),[1,1,2,1])

    def test_very_short_effect_is_not_lost(self):
        self.assertEqual(self.played(PcmBuffer(MONO,slow=True),[(0,2),(.05,0),(.11,0)]),[0,0,2])

    def test_each_effect_is_buffered_again(self):
        buffer=PcmBuffer(MONO,slow=True);self.played(buffer,[(0,4)])
        self.assertEqual(self.played(buffer,[(1,1),(1.02,3)]),[0,4])



class Tail(unittest.TestCase):
    LOUD=bytes([0,32])*(BLOCK//2);QUIET=bytes([2,0])*(BLOCK//2)

    def test_silence_after_a_beep_does_not_delay_the_next_one(self):
        from firmware_audio import without_tail
        kept=without_tail([self.LOUD]*4+[self.QUIET]*25,0,BLOCK*5)
        self.assertEqual(kept,[self.LOUD]*4+[self.QUIET])
        self.assertEqual(without_tail([self.LOUD]*4,BLOCK*5,BLOCK*5),[self.LOUD]*4)

    def test_silence_is_kept_while_little_is_queued(self):
        from firmware_audio import without_tail
        self.assertEqual(without_tail([self.QUIET],BLOCK,BLOCK*5),[self.QUIET])

    def test_one_sound_is_one_device_write_and_media_is_never_trimmed(self):
        from firmware_audio import LinuxAudioOut
        out=object.__new__(LinuxAudioOut);out.average=BLOCK*50;out.device=1;writes=[];out.write=writes.append
        out.api=type('Api',(),{'SDL_GetQueuedAudioSize':staticmethod(lambda device:BLOCK*9)})
        out.play([self.LOUD]*4+[self.QUIET]*3,False);out.play([self.QUIET]*3,True);out.play([self.QUIET],False)
        self.assertEqual(writes,[self.LOUD*4,self.QUIET*3])


@unittest.skipUnless(sys.platform=='linux','Linux viewer')
class Process(unittest.TestCase):
    def test_player_is_muted_restarted_and_stopped(self):
        import firmware_sdl
        with tempfile.TemporaryDirectory() as folder:
            log=Path(folder)/'log';(Path(folder)/'audio_player.py').write_text(STAND_IN.replace('LOG',repr(str(log))))
            stop=threading.Event();state=[False];lines=lambda:log.read_text().split('\n')[:-1] if log.exists() else []
            def until(check):
                end=time.monotonic()+6
                while time.monotonic()<end and not check(lines()):time.sleep(.02)
                self.assertTrue(check(lines()),lines())
            with patch.object(firmware_sdl,'__file__',str(Path(folder)/'firmware_sdl.py')):
                thread=threading.Thread(target=firmware_sdl.play_separately,args=(stop,lambda text:None,5,lambda:state[0]),daemon=True);thread.start();self.addCleanup(stop.set)
                until(lambda l:l[-1:]==['0']);state[0]=True;until(lambda l:l[-1:]==['1'])
                os.kill(int(lines()[0].split()[1]),signal.SIGKILL);until(lambda l:sum(x.startswith('start') for x in l)==2 and l[-1]=='1')
                stop.set();thread.join(5);self.assertFalse(thread.is_alive());self.assertEqual(lines()[-1],'end')


class ShortPauses(unittest.TestCase):
    def test_both_cores_are_set_even_if_the_kernel_is_busy_at_first(self):
        import foreground_priority as f
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            for core in ('cpu0','cpu1'):
                (root/core).mkdir();(root/core/'runtime').write_text('50000000');(root/core/'period').write_text('1000000000')
            real=Path.write_text;order=[];busy=[3]
            def write(path,text,*a,**k):
                if busy[0]:busy[0]-=1;raise OSError(16,'busy')
                order.append(path.name);return real(path,text,*a,**k)
            with patch.object(Path,'write_text',write):self.assertTrue(f.short_pauses(root))
            for core in ('cpu0','cpu1'):self.assertEqual(((root/core/'runtime').read_text(),(root/core/'period').read_text()),('2000000','40000000'))
            self.assertEqual(order,['runtime','period']*2)

    def test_preemption_is_set_once_and_optional(self):
        import foreground_priority as f
        with tempfile.TemporaryDirectory() as folder:
            switch=Path(folder)/'preempt';switch.write_text('none (voluntary) full ')
            self.assertFalse(f.interruptible_kernel(switch));self.assertEqual(switch.read_text(),'full')
            switch.write_text('none voluntary (full) ');self.assertTrue(f.interruptible_kernel(switch));self.assertIn('(full)',switch.read_text())
        self.assertFalse(f.interruptible_kernel(Path('/nonexistent/preempt')))

    def test_older_kernels_have_nothing_to_set(self):
        import foreground_priority as f
        self.assertTrue(f.short_pauses(Path('/nonexistent')))


if __name__=='__main__':unittest.main()
