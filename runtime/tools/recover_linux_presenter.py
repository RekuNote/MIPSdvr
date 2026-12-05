"""Recover only this translation session's failed frame transport."""
import json,os,socket,subprocess,sys,time
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
DATA=Path('/mnt/d/OpenTE3-Translation')


def main():
    if sys.platform!='linux':raise SystemExit('Run inside Debian')
    session=json.loads((DATA/'viewer-session.json').read_text())
    if not session.get('running') or session.get('engine')!='qemu-linux-user':
        raise SystemExit('No active translation session')
    try:
        with socket.create_connection(('127.0.0.1',11413),timeout=.2):
            raise SystemExit('Existing frame transport is already listening')
    except OSError:pass
    folder=DATA/'linuxfs/sessions'/session['session_id']
    namespace=json.loads((folder/'namespace.json').read_text())['child_pid']
    command=[sys.executable,str(ROOT/'tools/present_server.py'),str(DATA/'completed-frames.live'),
             '--session',str(DATA/'linux-present-session.json'),'--tcp-port','11413',
             '--events',str(folder/'frame-events.jsonl')]
    if os.geteuid()==0:command=['runuser','-u','USER','--',*command]
    with (DATA/'recovered-presentation.log').open('ab') as output:
        child=subprocess.Popen(command,stdout=output,stderr=subprocess.STDOUT)
        print('Recovered presentation process',child.pid,flush=True)
        try:
            while child.poll() is None:
                current=json.loads((DATA/'viewer-session.json').read_text())
                if not current.get('running') or current['session_id']!=session['session_id'] or not Path(f'/proc/{namespace}').exists():break
                time.sleep(.1)
        finally:
            if child.poll() is None:
                child.terminate();child.wait(timeout=3)


if __name__=='__main__':main()
