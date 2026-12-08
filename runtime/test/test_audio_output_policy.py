"""Actual HDMI policy selection/orchestration fixtures. No audio server/device I/O."""
import ast
import contextlib
import copy
import importlib.util
import io
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

TOOLS=Path(__file__).resolve().parents[1]/'tools'
sys.path.insert(0,str(TOOLS))
import audio_output_policy as audio
import display_policy as display


def volume(level):
    return {name:{'value':level} for name in ('front-left','front-right')}


def sink(index,name,port,availability='available',level=22000,mute=False,kind='HDMI'):
    return {'index':index,'name':name,'card':0,'channel_map':'front-left,front-right',
            'volume':volume(level),'mute':mute,'active_port':port,
            'ports':[{'name':port,'type':kind,'availability':availability,'priority':100}]}


def card(state='available',profile='HiFi'):
    profiles={'HiFi':{'name':'HiFi','available':'yes','sinks':2,'sources':1,'priority':100},
              'output:analog-stereo':{'available':'yes','sinks':1,'sources':0,'priority':80},
              'output:hdmi-stereo':{'available':'yes','sinks':1,'sources':0,'priority':60}}
    return {'index':0,'name':'alsa_card.fixture','active_profile':profile,'profiles':profiles,
            'ports':{'[Out] HDMI1':{'availability':state,'type':'HDMI','profiles':[profiles['HiFi']]},
                     'analog-output-speaker':{'availability':'unknown','type':'Speaker','profiles':['output:analog-stereo']}}}


class Pulse:
    def __init__(self,state='available',muted=True):
        self.sinks=[sink(10,'speaker','analog-output-speaker','unknown',32000,muted,'Speaker'),
                    sink(20,'hdmi','[Out] HDMI1',state,65536,False)]
        self.cards=[card(state)]
        self.default='speaker'
        self.streams=[{'index':50,'sink':10,'mute':True,'volume':volume(14000)},
                      {'index':51,'sink':10,'mute':False,'volume':volume(31000)}]
        self.calls=[]
        self.fail_profile=False
        self.defer_profile=False

    def snapshot(self):return copy.deepcopy((self.sinks,self.cards,self.default))
    def inputs(self):return copy.deepcopy(self.streams)
    def command(self,*args):
        self.calls.append(args)
        command,*values=args
        if command=='set-card-profile':
            if self.fail_profile:raise audio.AudioError('fixture profile failure')
            self.cards[0]['active_profile']=values[1]
            if not self.defer_profile:
                self.sinks=[sink(20,'hdmi','[Out] HDMI1',level=65536,mute=False)]
                self.default='hdmi' # server automatically adopts its new sink
        elif command=='set-default-sink':self.default=values[0]
        elif command=='set-sink-mute':next(s for s in self.sinks if s['name']==values[0])['mute']=values[1]=='1'
        elif command=='set-sink-volume':
            target=next(s for s in self.sinks if s['name']==values[0])
            target['volume']={name:{'value':int(level)} for name,level in zip(target['channel_map'].split(','),values[1:])}
        elif command=='move-sink-input':
            next(s for s in self.streams if str(s['index'])==values[0])['sink']=next(s['index'] for s in self.sinks if s['name']==values[1])
        elif command=='set-sink-port':next(s for s in self.sinks if s['name']==values[0])['active_port']=values[1]
        else:raise AssertionError('Unexpected mutation '+str(args))
        return ''


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.quiet=contextlib.redirect_stdout(io.StringIO());self.quiet.__enter__()
    def tearDown(self):self.quiet.__exit__(None,None,None)

    def test_startup_moves_ui_and_media_and_carries_volume_and_mute(self):
        pulse=Pulse();before=copy.deepcopy(pulse.streams)
        policy=audio.Policy(pulse);route=policy.reconcile()
        self.assertEqual(route.kind,'hdmi');self.assertEqual(pulse.default,'hdmi')
        self.assertTrue(pulse.sinks[1]['mute']);self.assertEqual(pulse.sinks[1]['volume'],volume(32000))
        self.assertTrue(all(s['sink']==20 for s in pulse.streams))
        self.assertEqual([(s['mute'],s['volume']) for s in before],[(s['mute'],s['volume']) for s in pulse.streams])
        self.assertLess(pulse.calls.index(('set-sink-mute','hdmi','1')),pulse.calls.index(('set-default-sink','hdmi')))

    def test_unmuted_route_uses_exact_current_volume_before_unmute(self):
        pulse=Pulse(muted=False);audio.Policy(pulse).reconcile()
        self.assertEqual(pulse.sinks[1]['volume'],volume(32000));self.assertFalse(pulse.sinks[1]['mute'])
        self.assertLess(pulse.calls.index(('set-sink-volume','hdmi','32000','32000')),pulse.calls.index(('set-sink-mute','hdmi','0')))

    def test_unknown_or_unavailable_hdmi_keeps_working_speaker_unchanged(self):
        for state in ('unknown','not available','no',None):
            with self.subTest(state=state):
                pulse=Pulse(state);before=copy.deepcopy(pulse.snapshot());audio.Policy(pulse).reconcile()
                self.assertEqual(pulse.default,'speaker');self.assertEqual(pulse.snapshot(),before);self.assertEqual(pulse.calls,[])

    def test_explicit_available_ucm_port_names_with_spaces(self):
        pulse=Pulse();route=audio.Policy(pulse).reconcile()
        self.assertEqual(route.port,'[Out] HDMI1');self.assertEqual(audio.identity('[Out] HDMI1'),'[Out] HDMI1')
        self.assertEqual(audio.identity('HiFi (HDMI1, Mic1, Speaker)'),'HiFi (HDMI1, Mic1, Speaker)')
        for bad in ('--bad','name\ncommand','name\0tail',''):
            with self.assertRaises(audio.AudioError):audio.identity(bad)

    def test_card_explicit_unavailable_overrides_stale_available_sink(self):
        pulse=Pulse();pulse.cards[0]['ports']['[Out] HDMI1']['availability']='not available'
        self.assertEqual(audio.Policy(pulse).reconcile().kind,'fallback');self.assertEqual(pulse.calls,[])

    def test_hotplug_then_unplug_restores_working_fallback_and_current_master(self):
        pulse=Pulse('not available');policy=audio.Policy(pulse);policy.reconcile()
        pulse.sinks[1]['ports'][0]['availability']='available';pulse.cards[0]['ports']['[Out] HDMI1']['availability']='available'
        policy.reconcile();self.assertEqual(pulse.default,'hdmi')
        pulse.sinks[1]['volume']=volume(18000);pulse.sinks[1]['mute']=False
        pulse.sinks[1]['ports'][0]['availability']='not available';pulse.cards[0]['ports']['[Out] HDMI1']['availability']='not available'
        policy.reconcile();self.assertEqual(pulse.default,'speaker')
        self.assertEqual(pulse.sinks[0]['volume'],volume(18000));self.assertFalse(pulse.sinks[0]['mute'])
        self.assertTrue(all(s['sink']==10 for s in pulse.streams))

    def test_multiple_hdmi_keeps_current_valid_choice_without_oscillation(self):
        pulse=Pulse();pulse.sinks.append(sink(30,'hdmi2','hdmi-output-2',level=32000,mute=True));pulse.default='hdmi2'
        policy=audio.Policy(pulse);self.assertEqual(policy.reconcile().sink,'hdmi2')
        pulse.calls.clear()
        for _ in range(5):policy.reconcile()
        self.assertEqual(pulse.calls,[])

    def test_new_stream_on_saved_internal_route_is_moved_to_hdmi(self):
        pulse=Pulse();policy=audio.Policy(pulse);policy.reconcile();pulse.calls.clear()
        pulse.streams.append({'index':99,'sink':10,'mute':False,'volume':volume(14000)})
        policy.reconcile();self.assertEqual(pulse.calls,[('move-sink-input','99','hdmi')])

    def test_server_auto_switch_to_new_hdmi_keeps_previous_logical_master(self):
        pulse=Pulse('not available');policy=audio.Policy(pulse);policy.reconcile()
        pulse.sinks[1]['ports'][0]['availability']='available';pulse.cards[0]['ports']['[Out] HDMI1']['availability']='available'
        pulse.default='hdmi'
        policy.reconcile();self.assertEqual(pulse.sinks[1]['volume'],volume(32000));self.assertTrue(pulse.sinks[1]['mute'])

    def test_server_auto_fallback_after_unplug_keeps_last_hdmi_volume_and_mute(self):
        pulse=Pulse();policy=audio.Policy(pulse);policy.reconcile()
        pulse.sinks[1]['volume']=volume(18000);pulse.sinks[1]['mute']=True;policy.reconcile()
        pulse.sinks[1]['ports'][0]['availability']='not available';pulse.cards[0]['ports']['[Out] HDMI1']['availability']='not available'
        pulse.sinks[0]['volume']=volume(65000);pulse.sinks[0]['mute']=False;pulse.default='speaker'
        policy.reconcile();self.assertEqual(pulse.sinks[0]['volume'],volume(18000));self.assertTrue(pulse.sinks[0]['mute'])

    def test_inactive_hdmi_profile_and_server_auto_default_keep_pre_switch_master(self):
        pulse=Pulse();pulse.sinks=pulse.sinks[:1]
        pulse.cards[0]['active_profile']='output:analog-stereo'
        pulse.cards[0]['ports']['[Out] HDMI1']['profiles']=['output:hdmi-stereo']
        policy=audio.Policy(pulse);policy.reconcile()
        self.assertEqual(pulse.default,'hdmi');self.assertEqual(pulse.sinks[0]['volume'],volume(32000));self.assertTrue(pulse.sinks[0]['mute'])
        self.assertEqual([c for c in pulse.calls if c[0]=='set-card-profile'],[('set-card-profile','alsa_card.fixture','output:hdmi-stereo')])
        pulse.calls.clear();policy.reconcile();self.assertEqual(pulse.calls,[])

    def test_ucm_shared_hifi_profile_can_be_activated(self):
        pulse=Pulse();pulse.sinks=pulse.sinks[:1];pulse.cards[0]['active_profile']='off'
        audio.Policy(pulse).reconcile()
        self.assertIn(('set-card-profile','alsa_card.fixture','HiFi'),pulse.calls);self.assertEqual(pulse.default,'hdmi')

    def test_shared_ucm_sink_uses_available_speaker_port_when_hdmi_unavailable(self):
        pulse=Pulse('not available');shared=pulse.sinks[1];shared['name']='shared-hdmi-analog'
        shared['ports'].append({'name':'analog-output-speaker','type':'Speaker','availability':'available','priority':200})
        shared['volume']=volume(32000);shared['mute']=True;pulse.sinks=[shared];pulse.default=shared['name']
        for row in pulse.streams:row['sink']=20
        policy=audio.Policy(pulse);route=policy.reconcile()
        self.assertEqual(route.kind,'fallback');self.assertEqual(shared['active_port'],'analog-output-speaker')
        self.assertIn(('set-sink-port','shared-hdmi-analog','analog-output-speaker'),pulse.calls)
        self.assertEqual(shared['volume'],volume(32000));self.assertTrue(shared['mute'])
        pulse.calls.clear();policy.reconcile();self.assertEqual(pulse.calls,[])

    def test_failed_profile_does_not_repeatedly_switch_working_fallback(self):
        pulse=Pulse();pulse.sinks=pulse.sinks[:1];pulse.cards[0]['active_profile']='off';pulse.fail_profile=True
        policy=audio.Policy(pulse);policy.reconcile();count=len(pulse.calls)
        for _ in range(5):policy.reconcile()
        self.assertEqual(len(pulse.calls),count);self.assertEqual(pulse.default,'speaker')

    def test_delayed_missing_profile_sink_is_not_reconfigured_in_loop(self):
        pulse=Pulse();pulse.sinks=pulse.sinks[:1];pulse.cards[0]['active_profile']='off';pulse.defer_profile=True
        now=[0];policy=audio.Policy(pulse,lambda:now[0]);policy.reconcile();policy.reconcile()
        self.assertEqual(len([c for c in pulse.calls if c[0]=='set-card-profile']),1)
        now[0]=6;policy.reconcile();self.assertEqual(pulse.default,'speaker')
        self.assertEqual(len([c for c in pulse.calls if c[0]=='set-card-profile']),1)

    def test_server_restart_discards_pending_state_and_uses_new_server_volume(self):
        pulse=Pulse();policy=audio.Policy(pulse);policy.reconcile()
        policy.pending=(audio.Route('hdmi',card='old',profile='old'),(volume(65000),False),0)
        policy.reset();pulse.default='speaker';pulse.sinks[0]['volume']=volume(9000);pulse.sinks[0]['mute']=True
        policy.reconcile();self.assertEqual(pulse.sinks[1]['volume'],volume(9000));self.assertTrue(pulse.sinks[1]['mute'])

    def test_pactl_json_command_contract_has_no_shell_and_uses_c_locale(self):
        responses=[subprocess.CompletedProcess([],0,'[]',''),subprocess.CompletedProcess([],0,'[]',''),subprocess.CompletedProcess([],0,'speaker\n','')]
        with patch.object(audio.subprocess,'run',side_effect=responses) as runner:
            self.assertEqual(audio.Pulse().snapshot(),([],[],'speaker'))
        self.assertEqual(runner.call_args_list[0].args[0],['pactl','--format=json','list','sinks'])
        self.assertNotIn('shell',runner.call_args.kwargs);self.assertEqual(runner.call_args.kwargs['env']['LC_ALL'],'C')

    def test_startup_and_committed_ota_paths_integrate_new_policy(self):
        tree=ast.parse((TOOLS/'firmware_sdl.py').read_text())
        viewer=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='Viewer')
        run=next(n for n in viewer.body if isinstance(n,ast.FunctionDef) and n.name=='run')
        calls=[n for n in ast.walk(run) if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id=='start_audio_output_policy']
        self.assertEqual(len(calls),1);self.assertLess(calls[0].lineno,next(n.lineno for n in ast.walk(run) if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr=='CDLL'))
        ota=(TOOLS/'usb_updates.py').read_text();self.assertLess(ota.index("journal['phase']='committed'"),ota.index("'--ensure-user-session'"))
        self.assertIn('audio_output_policy.py --start',(TOOLS/'install_kiosk.py').read_text())


class DisplayAudioTests(unittest.TestCase):
    def test_only_connected_supported_external_outputs_are_enabled(self):
        text='''HDMI-A-9 connected 1920x1080+0+0
 audio: auto
  supported: force-dvi, off, auto, on
HDMI-2 disconnected
 audio: auto
  supported: off, auto, on
DP-4 connected
 audio: off
  supported: off, auto, on
eDP-1 connected
 audio: auto
  supported: off, auto, on
HDMI-3 connected
 audio: auto
  supported: off, auto
HDMI-5 connected
 audio: on
  supported: off, auto, on
'''
        self.assertEqual(display.hdmi_audio_commands(text),[
            ['xrandr','--output','HDMI-A-9','--set','audio','on'],
            ['xrandr','--output','DP-4','--set','audio','on']])

    def test_other_supported_property_does_not_enable_audio(self):
        text='''HDMI-1 connected
 audio: auto
 Broadcast RGB: Automatic
  supported: on, off
'''
        self.assertEqual(display.hdmi_audio_commands(text),[])

    def test_command_orchestration_never_toggles_link_off_or_reapplies_on(self):
        result=subprocess.CompletedProcess([],0,'HDMI-7 connected\n audio: auto\n  supported: auto, on\n','')
        with patch.object(display.subprocess,'run',return_value=result) as runner:
            display.enable_hdmi_audio()
        self.assertEqual([call.args[0] for call in runner.call_args_list],[['xrandr','--current','--prop'],['xrandr','--output','HDMI-7','--set','audio','on']])
        result.stdout=result.stdout.replace('audio: auto','audio: on')
        with patch.object(display.subprocess,'run',return_value=result) as runner:
            display.enable_hdmi_audio()
        self.assertEqual(runner.call_count,1)


if __name__=='__main__':unittest.main(verbosity=2)
