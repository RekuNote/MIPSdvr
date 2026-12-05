"""Open the native SDL viewer for original TiVo processes translated in WSL."""
import argparse,json,os,re,socket,subprocess,sys,threading,time
from pathlib import Path
from firmware_sdl import Viewer

ROOT=Path(__file__).resolve().parents[1]
DATA=Path('D:/OpenTE3-Translation')

class Runtime:
    def __init__(self,attach,seconds):
        self.attach=attach;self.seconds=seconds;self.child=None;self.output=None;self.closed=threading.Event();self.session=None
        self.stop_file=DATA/f'ui-stop-win-{os.getpid()}-{time.time_ns()}.flag'
    def start(self,report):
        path=DATA/'viewer-session.json'
        old=json.loads(path.read_text()).get('session_id') if path.exists() else None
        if not self.attach:
            linux_root=subprocess.check_output(['wsl.exe','-d','Debian','--exec','wslpath','-u',str(ROOT)],text=True).strip()
            self.output=(DATA/'viewer-runtime.log').open('wb')
            self.child=subprocess.Popen(['wsl.exe','-d','Debian','-u','root','--exec','python3',
                linux_root+'/tools/run_linux_translation_host.py','--linux-adapter','--graphics','--storage',
                '--ui-session','--seconds',str(self.seconds),'--stop-file','/mnt/d/OpenTE3-Translation/'+self.stop_file.name],stdout=self.output,stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            report('Starting original TiVo processes through Linux translation…')
        deadline=time.monotonic()+30
        while not self.closed.is_set():
            if self.child and self.child.poll() is not None:raise RuntimeError('Translation stopped; see D:/OpenTE3-Translation/viewer-runtime.log')
            if path.exists():
                try:
                    session=json.loads(path.read_text())
                    if session.get('engine')=='qemu-linux-user' and (self.attach or session.get('session_id')!=old):
                        self.session=session;report('Original TiVo UI — Linux process translation')
                        return session
                except ValueError:pass
            if time.monotonic()>deadline:raise TimeoutError('Translation did not create a viewer session')
            self.closed.wait(.1)
        raise RuntimeError('Viewer closed during startup')
    def stop(self,session):
        self.closed.set()
        if self.attach:return
        self.stop_file.write_text('Viewer closed\n')
        if self.child:
            try:self.child.wait(timeout=12)
            except subprocess.TimeoutExpired:
                self.child.terminate();self.child.wait(timeout=3)
        if self.output:self.output.close()

def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--attach',action='store_true',help='close only this viewer, leaving its existing runtime running')
    cli.add_argument('--seconds',type=int,default=86400)
    cli.add_argument('--mute',action='store_true',help='disable the verified original UI PCM output')
    args=cli.parse_args()
    if sys.platform!='win32':cli.error('This entry point hosts the Windows SDL window; the firmware processes run in Debian')
    if not (DATA/'runtime.ext4').is_file():cli.error('Connect the MIPSdvr storage SSD')
    runtime=Runtime(args.attach,args.seconds)
    Viewer(runtime.start,runtime.stop,fps=60,audio=not args.mute,video=True,audio_tcp_port=11415).run()

if __name__=='__main__':main()
