"""Linux SDL client of the installed original firmware translation service."""
import argparse
import json
import os
import subprocess
import time
from pathlib import Path
from debian_config import read_settings
from setup_linux_translation import data_root
from firmware_sdl import Viewer

DATA=data_root() if os.environ.get('OPENTE3_TRANSLATION_DATA') else Path('/var/lib/opente3')


def main():
    os.environ['OPENTE3_TRANSLATION_DATA']=str(DATA)
    os.chdir(Path(__file__).resolve().parents[1])
    cli=argparse.ArgumentParser(description=__doc__);cli.add_argument('--autostart',action='store_true')
    cli.add_argument('--startup-timeout',type=int,default=240,
                     help='seconds to wait for an on-demand runtime to become ready (default: 240)')
    cli.add_argument('--settings',action='store_true');cli.add_argument('--windowed',action='store_true');cli.add_argument('--kiosk',action='store_true');cli.add_argument('--mute',action='store_true');args=cli.parse_args();config=read_settings()
    if args.startup_timeout<=0:cli.error('--startup-timeout must be greater than zero')
    if args.settings:
        from debian_settings import main as settings
        return settings()
    from desktop_session import desktop_session
    if args.autostart and (desktop_session() or not config.getboolean('startup','autoboot',fallback=False)):return
    def start(report):
        report('Waiting for the original TiVo translation service…')
        path=DATA/'viewer-session.json'
        deadline=time.monotonic()+args.startup_timeout
        while args.kiosk or time.monotonic()<deadline:
            try:
                if (DATA/'first-run-active').exists() and not (DATA/'first-run-rendered').exists():
                    time.sleep(.2);continue
                session=json.loads(path.read_text())
                if session.get('engine')=='qemu-linux-user' and session.get('running'):return session
            except (OSError,ValueError):pass
            time.sleep(.2)
        raise TimeoutError('Runtime did not become ready; see journalctl -u opente3-runtime')
    Viewer(start,lambda session:None,fps=60,audio=not args.mute and config.getboolean('audio','enabled',fallback=True),
        video=True,audio_tcp_port=11415,fullscreen=not args.windowed,kiosk=args.kiosk,boot_image=DATA/'boot/AlmostThere.png').run()


if __name__=='__main__':main()
