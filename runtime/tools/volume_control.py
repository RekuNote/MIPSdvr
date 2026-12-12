"""Master volume for appliance input, with sounds read from the user's VHD."""
import os
from pathlib import Path
import subprocess
import sys
from audio_output_policy import Pulse, AudioError, identity, master

KEYS = frozenset(('VOLUMEUP','VOLUMEDOWN','MUTE'))
ALIASES = {'VOLUP':'VOLUMEUP', 'VOLDOWN':'VOLUMEDOWN'}


def sound(name, data=None):
    if data is None:
        from setup_linux_translation import data_root
        data = data_root()
    resource = Path(data)/'linuxfs/firmware/tvres/cablecardatsc2_TiVo/enUS/mediaresources/sound'/name
    if not resource.is_file():return
    environment = dict(os.environ)
    environment.setdefault('XDG_RUNTIME_DIR', '/run/user/'+str(os.getuid()))
    try:
        subprocess.run(['paplay','--raw','--format=s16be','--rate=32000','--channels=2',
                        '--client-name=MIPSdvr','--stream-name=Volume feedback',str(resource)],
                       env=environment,capture_output=True,timeout=2,check=False)
    except (OSError, subprocess.TimeoutExpired):pass


def adjust(key, pulse=None, feedback=sound):
    key=ALIASES.get(key,key)
    if key not in KEYS:raise ValueError('Unknown volume button')
    pulse=pulse or Pulse()
    sinks, _, default=pulse.snapshot()
    selected=next((s for s in sinks if s.get('name')==default),None)
    state=master(selected)
    if state is None:raise AudioError('No default audio output')
    levels, muted=state
    target=identity(default)
    if key=='MUTE':
        # Finish the native feedback before muting; do not unmute a muted
        # output merely to play feedback. Unmute first on the return press.
        if not muted:feedback('deselect_2.pcm')
        pulse.command('set-sink-mute',target,'0' if muted else '1')
        if muted:feedback('select_2.pcm')
        return
    maximum=max(levels.values())
    wanted=min(65536,max(0,maximum+(3277 if key=='VOLUMEUP' else -3277)))
    values=[round(v*wanted/maximum) if maximum else wanted for v in levels.values()]
    pulse.command('set-sink-volume',target,*map(str,values))
    if muted:pulse.command('set-sink-mute',target,'0')
    feedback('updown_2.pcm')


def press(key):
    key=ALIASES.get(key,key)
    if key not in KEYS:return False
    if sys.platform!='linux':return True
    if os.geteuid()==0:
        from linux_host import user_command
        subprocess.run(user_command(sys.executable,Path(__file__).resolve(),key),
                       capture_output=True,timeout=10,check=True)
    else:adjust(key)
    return True


if __name__=='__main__':
    if len(sys.argv)!=2:raise SystemExit('Expected a volume button')
    press(sys.argv[1])
