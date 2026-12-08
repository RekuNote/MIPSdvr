"""Settings > Audio > Audio Output: listing, choosing and restoring outputs."""
import copy,json,os,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import audio_output_policy as audio

LEVEL={'front-left':{'value':45000},'front-right':{'value':45000}}


class Server:
    """A Mac mini: one card, one active output at a time."""
    def __init__(self):
        p=lambda sources,priority:dict(sinks=1,sources=sources,priority=priority,available=True)
        self.card=dict(index=3,name='card',active_profile='output:hdmi',properties={'device.bus':'pci'},
            profiles={'output:hdmi':p(0,5700),'output:analog':p(0,6500),'output:analog+input':p(1,6565)},
            ports={'speaker':dict(type='Speaker',description='Speakers',priority=10000,availability='availability unknown',profiles=['output:analog','output:analog+input']),
                   'jack':dict(type='Headphones',description='Headphones',priority=9900,availability='not available',profiles=['output:analog']),
                   'analog-input-mic':dict(type='Mic',priority=1,availability='availability unknown',profiles=['output:analog+input']),
                   'tv':dict(type='HDMI',description='HDMI',priority=5700,availability='available',profiles=['output:hdmi'],properties={'device.product.name':'LG TV'})})
        self.default='';self.ignore=0;self.calls=[];self.use('output:hdmi')
    def use(self,profile):
        self.card['active_profile']=profile;names=['tv'] if 'hdmi' in profile else ['speaker','jack'];self.default=profile.split('+')[0].split(':')[1]
        self.sink=dict(index=9,name=self.default,card=3,channel_map='front-left,front-right',volume=LEVEL,mute=False,active_port=names[0],
            ports=[dict(self.card['ports'][n],name=n) for n in names])
    def snapshot(self):return copy.deepcopy(([self.sink],[self.card],self.default))
    def inputs(self):return []
    def command(self,name,*values):
        self.calls.append(name)
        if name=='set-card-profile':
            if self.ignore:self.ignore-=1
            else:self.use(values[1])
        elif name=='set-sink-port':self.sink['active_port']=values[1]


class Choice(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup);self.folder=Path(folder.name)
        change=patch.dict(os.environ,{'OPENTE3_TRANSLATION_DATA':folder.name});change.start();self.addCleanup(change.stop)
        self.server=Server()
    def reconcile(self):
        with patch('builtins.print'):audio.Policy(self.server).reconcile()

    def test_only_connected_outputs_are_listed(self):
        rows,current=audio.choices(*self.server.snapshot())
        self.assertEqual([r['label'] for r in rows],["This device's speaker",'TV (HDMI): LG TV']);self.assertEqual(current['port'],'tv')

    def test_chosen_speaker_is_used_although_the_tv_is_connected_and_survives_a_restart(self):
        rows,_=audio.choices(*self.server.snapshot());audio.choose(rows[0]);self.reconcile()
        self.assertEqual((self.server.card['active_profile'],self.server.sink['active_port']),('output:analog+input','speaker'))
        self.server.use('output:hdmi');self.reconcile();self.assertEqual(self.server.default,'analog')

    def test_choice_is_applied_again_after_the_session_manager_overrides_it(self):
        audio.choose(dict(card='card',port='speaker',label='x'));self.server.ignore=2;now=[0.0];policy=audio.Policy(self.server,lambda:now[0])
        with patch('builtins.print'):
            for _ in range(4):policy.reconcile();now[0]+=6
        self.assertEqual(self.server.default,'analog');self.assertFalse(policy.blocked)

    def test_chosen_output_keeps_its_own_volume(self):
        audio.choose(dict(card='card',port='speaker',label='x'));self.reconcile()
        self.assertNotIn('set-sink-volume',self.server.calls)

    def test_service_without_a_login_environment_finds_the_audio_server(self):
        with patch.dict(os.environ):
            os.environ.pop('XDG_RUNTIME_DIR',None)
            with patch.object(audio.subprocess,'run') as run:run.return_value.returncode=0;run.return_value.stdout='';audio.Pulse().command('info')
        self.assertEqual(run.call_args[1]['env'].get('XDG_RUNTIME_DIR'),'/run/user/'+str(os.getuid()))

    def test_automatic_returns_to_the_tv(self):
        audio.choose(dict(card='card',port='speaker',label='x'));self.reconcile();audio.choose(None);self.reconcile()
        self.assertEqual(self.server.default,'hdmi');self.assertIsNone(audio.preference())

    def test_disconnected_choice_falls_back_but_is_remembered(self):
        audio.choose(dict(card='card',port='jack',label='x'));self.reconcile()
        self.assertEqual(self.server.default,'hdmi');self.assertEqual(audio.preference()['port'],'jack')

    def test_damaged_preference_is_automatic(self):
        (self.folder/'audio-output.json').write_text('{"card":3}');self.assertIsNone(audio.preference())


class Menu(unittest.TestCase):
    def test_audio_menu_gains_one_item_and_keeps_every_reference(self):
        import host_settings_resources as resources
        source=Path(os.environ.get('OPENTE3_FIRMWARE','/var/lib/opente3/linuxfs/firmware'))/resources.ROOT/resources.AUDIO_MENU
        try:original=source.read_bytes()
        except OSError:self.skipTest('original firmware is not available')
        built=resources.audio_menu(original);self.assertEqual(built.count(b'Audio Output'),1)
        self.assertIn(bytes([7,0x0d,0x10,0x13,0x16,0x19,0x1c,33]),built);self.assertIn(bytes([19])+bytes(range(35,54)),built)
        with self.assertRaises(ValueError):resources.audio_menu(built)


if __name__=='__main__':unittest.main()
