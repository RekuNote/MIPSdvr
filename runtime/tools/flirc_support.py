"""Program FLIRC buttons through the appliance's existing IR binding wizard."""
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
from urllib.request import urlopen

from input_bindings import learning, root, set_binding

URL='https://apt.flirc.tv/arch/x86_64/flirc.latest.x86_64.tar.gz'
RULES=Path('/etc/udev/rules.d/99-flirc.rules')
RULE_PATH=RULES
RULE='''# OpenTiVo: official FLIRC USB receiver permissions.
# The receiver stores its IR pairing internally; this only permits the
# vendor configuration utility and the normal HID input path to access it.
SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="20a0", ATTR{idProduct}=="0000", MODE="0666"
SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="20a0", ATTR{idProduct}=="0001", MODE="0666"
SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="20a0", ATTR{idProduct}=="0002", MODE="0666"
SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="20a0", ATTR{idProduct}=="0004", MODE="0666"
SUBSYSTEM=="hidraw", ATTRS{idVendor}=="20a0", ATTRS{idProduct}=="0005", MODE="0666"
SUBSYSTEM=="hidraw", ATTRS{idVendor}=="20a0", ATTRS{idProduct}=="0006", MODE="0666"
'''
# Letters, numbers, then F1-F8 give each wizard step a distinct HID key.
KEYS=list(zip(range(4,30),(30,48,46,32,18,33,34,35,23,36,37,38,50,49,24,25,16,19,31,20,22,47,17,45,21,44)))
KEYS+=list(zip(range(30,40),range(2,12)))
KEYS+=list(zip(range(58,66),range(59,67)))


def is_flirc(name,vendor,product):
    return 'flirc' in name.casefold() or (vendor.lower()=='20a0' and product.lower() in ('0001','0004','0006'))


def install_rule(path=RULE_PATH):
    """Publish FLIRC access rules while preserving other local rules."""
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    existing=path.read_text() if path.exists() else ''
    if RULE not in existing:
        pending=path.with_suffix('.new')
        pending.write_text(existing.rstrip()+'\n'+RULE if existing else RULE)
        pending.chmod(0o644)
        os.replace(pending,path)
    try:
        subprocess.run(['udevadm','control','--reload-rules'],check=False,capture_output=True,timeout=5)
        subprocess.run(['udevadm','trigger','--subsystem-match=usb','--attr-match=idVendor=20a0'],check=False,capture_output=True,timeout=5)
    except OSError:pass
    return path


def install_rules():
    return install_rule(RULES)


def utility():
    installed=root()/'toolchain/flirc/flirc_util'
    return str(installed) if installed.is_file() and os.access(installed,os.X_OK) else shutil.which('flirc_util')


def prepare():
    install_rules()
    if utility():return True
    if platform.machine().lower() not in ('x86_64','amd64'):
        raise ValueError('Install the FLIRC utility for this processor, then select Check Again.')
    target=root()/'toolchain/flirc/flirc_util'
    target.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='flirc-install-') as temporary:
        archive=Path(temporary)/'flirc.tar.gz'
        deadline=time.monotonic()+20
        with urlopen(URL,timeout=10) as response,archive.open('wb') as output:
            size=0
            while True:
                part=response.read(1024*1024)
                if not part:break
                size+=len(part)
                if size>80*1024*1024 or time.monotonic()>deadline:
                    raise ValueError('FLIRC download took too long. Select Check Again.')
                output.write(part)
        try:
            with tarfile.open(archive) as bundle:
                members=[m for m in bundle.getmembers() if Path(m.name).name=='flirc_util' and m.isfile()]
                if len(members)!=1 or not 0<members[0].size<8*1024*1024:
                    raise ValueError('FLIRC download does not contain its recording utility.')
                body=bundle.extractfile(members[0]).read()
        except tarfile.TarError as error:
            raise ValueError('The FLIRC download was incomplete. Select Check Again.') from error
        if body[:7]!=b'\x7fELF\x02\x01\x01' or body[18:20]!=b'\x3e\x00':
            raise ValueError('FLIRC utility does not support this processor.')
        pending=target.with_suffix('.new')
        try:
            pending.write_bytes(body)
            pending.chmod(0o755)
            os.replace(pending,target)
        finally:pending.unlink(missing_ok=True)
    return True


def status(state):
    try:
        value=json.loads((root()/'flirc-learning-status.json').read_text())
        return value.get('message','') if value.get('nonce')==state.get('nonce') else ''
    except (OSError,ValueError,AttributeError):return ''


class Recorder:
    def __init__(self,send):
        self.send=send
        self.nonce=None
        self.thread=None

    def update(self,state,devices):
        if not state or state.get('kind')!='ir' or not state.get('program_flirc'):return
        if state.get('nonce')==self.nonce or self.thread and self.thread.is_alive():return
        matches=[row for row in devices if row.get('flirc') and row['id']==state['program_flirc']]
        if not matches:return
        physical={row.get('flirc_device',row['id']) for row in devices if row.get('flirc')}
        if len(physical)>1:
            self.report(state,'Connect one FLIRC receiver while programming buttons.')
            return
        self.nonce=state['nonce']
        self.thread=threading.Thread(target=self.record,args=(dict(state),matches[0]),daemon=True,name='FLIRC button learning')
        self.thread.start()

    def current(self,state):
        active=learning()
        return bool(active and active.get('nonce')==state['nonce'] and
                    active.get('program_flirc')==state['program_flirc'])

    def report(self,state,message):
        path=root()/'flirc-learning-status.json'
        pending=path.with_suffix('.new')
        pending.write_text(json.dumps(dict(nonce=state['nonce'],message=message)))
        pending.chmod(0o644)
        pending.replace(path)

    def command(self,state,arguments):
        program=utility()
        if not program:raise ValueError('FLIRC utility is missing. Run Set Up FLIRC Remote again.')
        process=subprocess.Popen([program,*arguments],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
        try:
            while self.current(state):
                try:return process.communicate(timeout=.2)[0].decode(errors='replace')
                except subprocess.TimeoutExpired:pass
            return None
        finally:
            if process.poll() is None:
                process.terminate()
                try:process.communicate(timeout=1)
                except subprocess.TimeoutExpired:process.kill();process.communicate()

    def record(self,state,row):
        try:
            index=state.get('flirc_index')
            if type(index) is not int or not 0<=index<len(KEYS):return
            if state.get('flirc_erase'):
                self.report(state,'Press the button to erase its previous FLIRC assignment.')
                result=self.command(state,['delete'])
                if result is None:return
                if 'deleted successfully' not in result.casefold():
                    raise ValueError('Could not erase the button. Try again.')
                self.report(state,'Now press the same button again to record it.')
            hid,evdev=KEYS[index]
            result=self.command(state,['record_api','0',str(hid)])
            if result is None:return
            if not any(message in result.casefold() for message in ('successfully recorded','succesfully recorded')):
                raise ValueError('Button already programmed? Choose Erase and relearn, or use IR Remote Setup.')
            if not self.current(state):return
            code='key:'+str(evdev)
            # The adapter saves each recorded button immediately. Keep its
            # TiVo assignment alongside it even if the viewer cancels later.
            set_binding('ir',code,state['button'],row['id'])
            self.send(state,row,code)
        except (OSError,ValueError,subprocess.SubprocessError) as error:
            self.report(state,str(error)[:150])
        finally:
            program=utility()
            if program:
                try:subprocess.run([program,'normal'],capture_output=True,timeout=2)
                except (OSError,subprocess.SubprocessError):pass


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('rules','prepare'))
    args=parser.parse_args()
    install_rules() if args.action=='rules' else prepare()
