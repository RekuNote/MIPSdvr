"""Real policy process/event-loop fixture, with local fake pactl/xrandr only."""
import copy
import fcntl
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

from test_audio_output_policy import Pulse

TOOLS=Path(__file__).resolve().parents[1]/'tools'

CLI=r'''#!/usr/bin/python3
import fcntl,json,os,sys,time
from pathlib import Path
root=Path(os.environ['OPENTE3_AUDIO_FIXTURE_DIR'])
def load():return json.loads((root/'state.json').read_text())
def save(state):
 temporary=root/('state-'+str(os.getpid())+'.new')
 temporary.write_text(json.dumps(state));os.replace(temporary,root/'state.json')
args=sys.argv[1:]
if Path(sys.argv[0]).name=='pactl' and args==['subscribe']:
 with (root/'state.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX);state=load();state['subscribers']+=1;save(state)
 generation=state['generation'];sequence=state['sequence']
 while True:
  state=load()
  if state['generation']!=generation:break
  if state['sequence']!=sequence:
   sequence=state['sequence'];print("Event 'change' on server #0",flush=True)
  time.sleep(.05)
 sys.exit(0)
with (root/'state.lock').open('a') as lock:
 fcntl.flock(lock,fcntl.LOCK_EX);state=load();changed=False
 if Path(sys.argv[0]).name=='xrandr':
  if args in (['--prop'],['--current','--prop']):
   print('HDMI-fixture connected' if state['connected'] else 'HDMI-fixture disconnected')
   print(' audio: '+('on' if state['audio_on'] else 'auto'));print('  supported: auto, on, off')
  elif args==['--output','HDMI-fixture','--set','audio','on']:
   assert state['connected'];state['audio_on']=True;changed=True
   state['sinks'][1]['ports'][0]['availability']='available';state['cards'][0]['ports']['[Out] HDMI1']['availability']='available'
  else:raise RuntimeError('Unexpected display command')
 elif args[:2]==['--format=json','list']:
  print(json.dumps(state[{'sinks':'sinks','cards':'cards','sink-inputs':'inputs'}[args[2]]]))
 elif args==['get-default-sink']:print(state['default'])
 elif args[0]=='set-default-sink':state['default']=args[1];changed=True
 elif args[0]=='set-sink-volume':
  sink=next(s for s in state['sinks'] if s['name']==args[1]);sink['volume']={name:{'value':int(value)} for name,value in zip(sink['channel_map'].split(','),args[2:])};changed=True
 elif args[0]=='set-sink-mute':next(s for s in state['sinks'] if s['name']==args[1])['mute']=args[2]=='1';changed=True
 elif args[0]=='move-sink-input':next(s for s in state['inputs'] if str(s['index'])==args[1])['sink']=next(s['index'] for s in state['sinks'] if s['name']==args[2]);changed=True
 else:raise RuntimeError('Unexpected audio command')
 if changed:
  state['calls'].append([Path(sys.argv[0]).name,*args]);state['sequence']+=1;save(state)
'''


class WatchTests(unittest.TestCase):
    def test_real_watcher_hotplug_server_reconnect_singleton_and_no_oscillation(self):
        with tempfile.TemporaryDirectory(prefix='mipsdvr-audio-watch-') as name:
            root=Path(name);binary=root/'bin';binary.mkdir()
            for command in ('pactl','xrandr'):
                path=binary/command;path.write_text(CLI);path.chmod(0o755)
            pulse=Pulse('not available')
            state=dict(sinks=pulse.sinks,cards=pulse.cards,default=pulse.default,inputs=pulse.streams,
                       generation=1,sequence=1,connected=True,audio_on=False,calls=[],subscribers=0)
            (root/'state.json').write_text(json.dumps(state));(root/'state.lock').touch()
            def read():return json.loads((root/'state.json').read_text())
            def update(action):
                with (root/'state.lock').open('a') as lock:
                    fcntl.flock(lock,fcntl.LOCK_EX);value=read();action(value);value['sequence']+=1
                    temporary=root/'state-parent.new';temporary.write_text(json.dumps(value));os.replace(temporary,root/'state.json')
            def wait_for(predicate,limit=10):
                deadline=time.monotonic()+limit
                while time.monotonic()<deadline:
                    value=read()
                    if predicate(value):return value
                    time.sleep(.05)
                self.fail('Watcher did not reach expected state: '+json.dumps(read()))
            env=dict(os.environ,PATH=str(binary)+':'+os.environ['PATH'],XDG_RUNTIME_DIR=str(root/'runtime'),OPENTE3_AUDIO_FIXTURE_DIR=str(root))
            command=[sys.executable,str(TOOLS/'audio_output_policy.py'),'--watch']
            process=subprocess.Popen(command,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,start_new_session=True)
            try:
                value=wait_for(lambda s:s['default']=='hdmi' and all(i['sink']==20 for i in s['inputs']))
                self.assertTrue(value['audio_on']);self.assertEqual(value['sinks'][1]['volume']['front-left']['value'],32000);self.assertTrue(value['sinks'][1]['mute'])
                self.assertEqual([c for c in value['calls'] if c[0]=='xrandr'],[['xrandr','--output','HDMI-fixture','--set','audio','on']])
                duplicate=subprocess.run(command,env=env,capture_output=True,timeout=4)
                self.assertEqual(duplicate.returncode,0);self.assertEqual(read()['subscribers'],1)
                time.sleep(.6);mutations=len(read()['calls']);time.sleep(.6);self.assertEqual(len(read()['calls']),mutations)
                def unplug(s):
                    s['connected']=False;s['sinks'][1]['ports'][0]['availability']='not available';s['cards'][0]['ports']['[Out] HDMI1']['availability']='not available'
                update(unplug)
                value=wait_for(lambda s:s['default']=='speaker' and all(i['sink']==10 for i in s['inputs']))
                self.assertEqual(value['sinks'][0]['volume']['front-left']['value'],32000);self.assertTrue(value['sinks'][0]['mute'])
                def replug(s):s['connected']=True;s['audio_on']=False
                update(replug)
                value=wait_for(lambda s:s['default']=='hdmi' and all(i['sink']==20 for i in s['inputs']))
                self.assertEqual(value['sinks'][1]['volume']['front-left']['value'],32000);self.assertTrue(value['sinks'][1]['mute'])
                def restart(s):
                    s['generation']+=1;s['default']='speaker';s['sinks'][0]['volume']={key:{'value':9000} for key in s['sinks'][0]['volume']};s['sinks'][0]['mute']=False
                    s['sinks'][1]['volume']={key:{'value':65536} for key in s['sinks'][1]['volume']};s['sinks'][1]['mute']=True
                    for item in s['inputs']:item['sink']=10
                update(restart)
                value=wait_for(lambda s:s['subscribers']>=2 and s['default']=='hdmi' and all(i['sink']==20 for i in s['inputs']),limit=12)
                self.assertEqual(value['sinks'][1]['volume']['front-left']['value'],9000);self.assertFalse(value['sinks'][1]['mute'])
                self.assertEqual([(i['mute'],i['volume']) for i in value['inputs']],[(i['mute'],i['volume']) for i in pulse.streams])
                self.assertIsNone(process.poll())
            finally:
                try:os.killpg(process.pid,signal.SIGTERM)
                except ProcessLookupError:pass
                process.wait(timeout=4)
                if process.stderr:process.stderr.close()


if __name__=='__main__':unittest.main(verbosity=2)
