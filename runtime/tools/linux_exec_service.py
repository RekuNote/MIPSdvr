"""Start one original service inside the selected MIPSdvr namespace."""
import argparse,json,os,subprocess
from pathlib import Path

def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('service',choices=('KnownHostComponent','RendezvousDaemon'))
    args=cli.parse_args()
    data=Path('/mnt/d/OpenTE3-Translation')
    session=max((data/'linuxfs/sessions').iterdir(),key=lambda p:p.name)
    pid=json.loads((session/'namespace.json').read_text())['child_pid']
    if not Path(f'/proc/{pid}/root/.opente3/qemu-mips').is_file():raise SystemExit('Selected MIPSdvr namespace is not running')
    (session/'var/tmp'/args.service).mkdir(exist_ok=True)
    env={**os.environ,'OPENTE3_LINUX_ADAPTER':'1','OPENTE3_LINUX_USER':'1',
        'OPENTE3_PRELOAD':'/.opente3/clock.so:/.opente3/nexus.so','TIVO_ROOT':'/',
        'TV_LOCALE':'enUS','locale_cache':'/var/locale-cache','hpk_implementation':'Gen07','RSWS':'false',
        'TV_URL_RESOURCE_BASE':'file:///tvres/cablecardatsc2_TiVo','OPENTE3_VHD_STORAGE':'1',
        'TCL_LIBRARY':'/lib/tcl','MFS_DEVICE':'/dev/sda10','primary_drive':'sda','internal_drive':'sda',
        'BROWSE_LIST':'_tivo-mindrpc._tcp;_tivo-hme._tcp;_tivo-music._tcp;_tivo-photos._tcp;_tivo-videos._tcp;_tivo-videostream._tcp;_tivo-xcode._tcp'}
    command=['nsenter','-t',str(pid),'-U','-m','-p','-n','-i','--root','--wdns=/tmp','--','/.opente3/qemu-mips','-L','/',
        '-E','LD_LIBRARY_PATH=/lib:/platform/lib','-E','LD_PRELOAD=/.opente3/clock.so:/.opente3/nexus.so',
        '-0','sh','/bin/sh','-c',f'cd /var/tmp/{args.service} && exec /tvbin/{args.service}']
    with (session/(args.service+'.log')).open('ab') as output:
        process=subprocess.Popen(command,env=env,stdout=output,stderr=subprocess.STDOUT,start_new_session=True)
    print('Started original service',args.service,'host PID',process.pid)

if __name__=='__main__':main()
