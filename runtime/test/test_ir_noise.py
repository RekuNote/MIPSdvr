"""Buttons learned as raw codes must survive screen/lamp interference (Release54)."""
import random
import struct
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import ir_input
from test_ir_rc5 import encoded

# Interference recorded from an eHome receiver beside a lit screen: a stray
# pulse about every 8.3 ms. Positive pulse, negative space, microseconds.
NOISE=[int(value) for value in '''
    500 -7150 1200 -7450 800 -7500 800 -7600 700 -7700 600 -7950 350 -7700 600 -7500
    800 -7700 600 -7700 600 -7650 600 -7300 1000 -7550 800 -7450 800 -7600 700 -8050
    250 -7850 450 -7150 1150 -7450 850 -7300 1000 -8100 100 -7600 800 -7500 800 -7300
    1000 -7300 1000 -7800 500 -7300 1000 -7400 850 -7700 600 -7400 950 -7200 1100 -7450
    850 -7900 350 -7500 850 -7600 700 -7450 850 -7400 850 -7400 900 -7850 450 -7750
    550 -7500 850 -7500 750 -7250 1050 -7250 1050 -7550 750 -7550 750 -7400 900 -7500
    800 -7850 450 -7300 1000 -7650 650 -7500 800 -7300 1000 -7350 950 -7150 1150 -7250
    1050 -7300 950 -7800 500 -7550 750 -7650 650 -7500 800 -7350 950 -7350 950 -7350
    950 -7600 700 -7450 850 -7450 850 -7600 700 -7300 1000 -7550 750 -7500 750 -7500
    800 -7850 450 -7450 900 -15600 950 -7750 550 -7850 450 -7450 850 -7600 700 -7400
    900 -7300 1000 -7850 450 -7450 850 -7350 950 -7600 700 -7450 850 -7450 850 -7650
    650 -7400 900 -7450 850 -7250 1050 -7800 450 -7850 500 -7900 350 -7450 850 -7600
    750 -7550 700 -7650 700 -7500 750 -7650 650 -7500 800 -7750 550 -7450 850 -8100
    200 -7600 700 -7850 450 -7600 700 -7600 700 -7550 750 -7450 850 -7650 650 -7350
    950 -7250 1050 -7350 900 -7550 800 -7550 700 -7600 700 -7600 700 -7350 950 -7100
    1200 -7650 650 -7950 350 -7300 1000 -7550 750 -7750 550 -7300 1000 -8150 50 -7600
    800 -7500 750 -8000 350 -7650 600 -7750 600 -7550 750 -7500 750 -7850 450 -7300
    1000 -7200 1150 -7900 350 -7700 600 -7600 700 -7800 500 -7150 1150 -7450 850 -7600
    700 -7600 700 -7300 1000 -7750 550 -7650 650 -7500 800 -7250 1050 -7550 700 -7600
    700 -7450 850 -7600 750 -7550 700 -7400 900 -7400 900 -7950 350 -7450 850 -7550
    750 -7300 1000 -7600 700 -7550 750 -7750 550 -7650 650 -7500 800 -15450 1150 -7750
    550 -7650 650 -7700 600 -7700 600 -7550 700 -7800 550 -7500 750 -7750 600 -7400
    850 -7800 500 -7050 1300 -7450 800 -7750
'''.split()]
BUTTON=2608  # an RC5 code, bound below only by its two raw fingerprints


def busy(runs,start=0):
    """(start,end) times of every pulse."""
    out=[];at=start
    for pulse,us in runs:
        if pulse:out.append((at,at+us))
        at+=us
    return out

def received(frames,phase):
    """What one receiver reports for button frames on top of the interference."""
    spans=[]
    for at,frame in frames:spans+=busy(frame,at)
    noise=[(value>0,abs(value)) for value in NOISE]
    spans+=[(a-phase,b-phase) for a,b in busy(noise) if b>phase]
    merged=[]
    for a,b in sorted((max(0,a),b) for a,b in spans if b>0):
        if merged and a-merged[-1][1]<40:merged[-1][1]=max(merged[-1][1],b)
        else:merged.append([a,b])
    out=[]
    for at,(a,b) in enumerate(merged):
        if at:out.append((False,a-merged[at-1][1]))
        out.append((True,b-a))
    return out


class InterferenceTest(unittest.TestCase):
    def press(self,toggle,phase,frames=True,button=BUTTON,profile=None,count=3):
        row={'id':'ehome','path':'/dev/input/event11','kind':'rc'}
        loop=ir_input.InputLoop(None);sent=[]
        loop.remote=types.SimpleNamespace(press=sent.append,connection=None,close=lambda:None)
        loop.profile={'ehome':profile or {ir_input.raw_fingerprint(encoded(BUTTON,t)):'NOWSHOWING' for t in (0,1)}}
        # A short tap: three frames, 114 ms apart, as RC5 remotes send.
        runs=received([(30000+114000*n,encoded(button,toggle)) for n in range(count)] if frames else [],phase)
        values=[91,row,[],0];at=10.0
        with patch.object(ir_input,'learning',return_value=None):
            for pulse,us in runs+[(None,125000)]:
                at+=us/1e6;word=(3<<24 if pulse is None else (int(pulse)<<24))|us
                with patch.object(ir_input.os,'read',return_value=struct.pack('I',word)),                     patch.object(ir_input.time,'monotonic',return_value=at):
                    loop.read_raw(values,at);loop.flush_raw(at)
            with patch.object(ir_input.time,'monotonic',return_value=at+1):loop.flush_raw(at+1)
        return sent

    def test_short_taps_arrive_through_interference(self):
        choose=random.Random(54);arrived=0
        for number in range(200):
            sent=self.press(number&1,choose.randrange(0,1000000))
            self.assertLessEqual(set(sent),{'NOWSHOWING'});self.assertLessEqual(len(sent),2)
            arrived+=bool(sent)
        self.assertGreaterEqual(arrived,MINIMUM)

    def test_interference_alone_never_presses_a_button(self):
        for phase in range(0,1000000,50000):self.assertEqual(self.press(0,phase,False),[])

    def test_interference_never_turns_one_button_into_another(self):
        # Neighbouring codes, half learned as scancodes and half as raw codes.
        profile={}
        for scan in range(2560,2688,3):
            if scan&1:profile['scan:'+str(scan)]=str(scan)
            else:profile.update({ir_input.raw_fingerprint(encoded(scan,t)):str(scan) for t in (0,1)})
        choose=random.Random(7)
        for scan in list(range(2560,2688))*3:
            sent=self.press(scan>>1&1,choose.randrange(0,1000000),button=scan,profile=profile)
            self.assertLessEqual(set(sent),{str(scan)} if not (scan-2560)%3 else set(),scan)

    def test_two_different_noisy_frames_are_not_one_button(self):
        known={ir_input.raw_fingerprint(encoded(scan,t)):str(scan) for scan in range(2560,2688) for t in (0,1)}
        wrong=0
        for first in range(2560,2688,5):
            for second in range(2561,2688,7):
                if first==second:continue
                for fingerprint,_ in ir_input.without_noise(encoded(first,0),encoded(second,1),known):
                    wrong+=known.get(fingerprint) not in (str(first),str(second),None)
        self.assertEqual(wrong,0)


class LearnDecodedCodeTest(unittest.TestCase):
    def test_learning_saves_the_decoded_code_not_one_waveform(self):
        loop=ir_input.InputLoop(None);learned=[]
        loop.send_learning=lambda state,row,code:learned.append(code)
        row={'id':'ehome','path':'/dev/input/event11','kind':'rc'};frame=encoded(2581,0)
        loop.raw_pending=[(10.0,9.97,row,ir_input.raw_fingerprint(frame),ir_input.rc5_frame(frame),None)]
        with patch.object(ir_input,'learning',return_value={'kind':'ir','nonce':'n'}),             patch.object(ir_input.time,'monotonic',return_value=11):loop.flush_raw(11)
        self.assertEqual(learned,['scan:2581'])


class AppleReceiverTest(unittest.TestCase):
    def test_mac_mini_receiver_is_listed_with_apple_remote_buttons(self):
        with tempfile.TemporaryDirectory() as folder:
            for number,(name,vendor,product) in enumerate((('Apple Computer, Inc. IR Receiver','05ac','8242'),
                                                           ('Apple Inc. Apple Keyboard','05ac','0250'))):
                device=Path(folder)/f'event{number}'/'device';(device/'id').mkdir(parents=True)
                for path,value in (('name',name),('id/vendor',vendor),('id/product',product)):(device/path).write_text(value)
            rows=ir_input.receivers(Path(folder))
        self.assertEqual([row['name'] for row in rows],['Apple Computer, Inc. IR Receiver'])
        loop=ir_input.InputLoop(None);sent=[]
        loop.remote=types.SimpleNamespace(press=sent.append,connection=None)
        with patch.object(ir_input,'learning',return_value=None):
            for at,code in enumerate((139,115,114,158,159,28,164)):
                with patch.object(ir_input.time,'monotonic',return_value=10+at):
                    loop.key(rows[0],set(),None,code,1);loop.key(rows[0],set(),None,code,0)
        self.assertEqual(sent,['TIVO','UP','DOWN','LEFT','RIGHT','SELECT','PAUSE'])


MINIMUM=195

if __name__=='__main__':unittest.main()
