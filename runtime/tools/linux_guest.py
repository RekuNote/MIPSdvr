"""Execute a task-owned Tcl probe with original tivosh in this UI namespace."""
import argparse,json,os,shutil,subprocess,time
from pathlib import Path
from setup_linux_translation import data_root
DATA=data_root()

def storage_ready(session):
    """True once this session's original mfsd has finished starting."""
    try:
        with (Path(session)/'firmware.log').open('rb') as log:head=log.read(1<<20)
    except OSError:return False
    return b'TOTAL for mfsd' in head

def execute(script,timeout=60,library=None,session_id=None,fast_path=True):
    current=json.loads((DATA/'viewer-session.json').read_text())['session_id']
    if session_id is not None and current!=session_id:raise RuntimeError('MIPSdvr runtime session changed before Tcl probe')
    session=DATA/'linuxfs/sessions'/current
    pid=json.loads((session/'namespace.json').read_text())['child_pid']
    if not Path(f'/proc/{pid}/root/.opente3/qemu-mips').is_file():raise RuntimeError('MIPSdvr namespace is not running')
    # viewer-session.json says "running" before the firmware starts. A tivosh
    # started before mfsd has mounted MFS asserts in Init, and the firmware
    # watchdog then reboots the whole runtime (a boot loop if it repeats).
    if not storage_ready(session):raise RuntimeError('MIPSdvr firmware storage is not ready yet')
    target=session/f'etc/opente3-live-probe-{os.getpid()}-{time.time_ns()}.tcl';shutil.copyfile(script,target);target.chmod(0o644)
    if library is not None:
        library=Path(library).resolve(strict=True)
        if library.parent!=(DATA/'adapters').resolve():raise ValueError('Probe library must be in MIPSdvr adapters')
        shutil.copyfile(library,session/'etc'/library.name)
    environment={**os.environ,'OPENTE3_LINUX_USER':'1','OPENTE3_VHD_STORAGE':'1','TIVO_ROOT':'/','TVBUS_ALLOW_LOCAL_FAST_PATH':'1' if fast_path else '0','TMP_DIR':'/var/tmp','RSWS':'false',
        'TV_LOCALE':'enUS','locale_cache':'/var/locale-cache','hpk_implementation':'Gen07',
        'TV_URL_RESOURCE_BASE':'file:///tvres/cablecardatsc2_TiVo','TCL_LIBRARY':'/lib/tcl','MFS_DEVICE':'/dev/sda10'}
    process=subprocess.run(['nsenter','-t',str(pid),'-U','-m','-p','-n','-i','--root','--wdns=/tmp','--',
        '/.opente3/qemu-mips','-L','/','-E','LD_LIBRARY_PATH=/lib:/platform/lib',
        '-E','LD_PRELOAD=/.opente3/clock.so:/.opente3/nexus.so','-0','/tvbin/tivosh',
        '/tvbin/tivosh','/etc/'+target.name],env=environment,timeout=timeout,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    target.unlink(missing_ok=True)
    (session/'live-probe.log').write_text(process.stdout)
    if process.returncode:raise RuntimeError('Original Tcl probe failed: '+process.stdout[:1400]+'\nSee live-probe.log')
    return process.stdout

if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__);cli.add_argument('script',type=Path);cli.add_argument('--timeout',type=int,default=60);cli.add_argument('--library',type=Path)
    args=cli.parse_args();print(execute(args.script,args.timeout,args.library))
