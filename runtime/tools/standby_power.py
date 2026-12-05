"""Follow the original firmware's standby state with the Linux host's power.

TiVo standby (Settings & Messages > Standby, or auto-standby) puts Linux into
suspend-to-RAM; waking Linux (power button, keyboard, remote receiver) wakes
the TiVo. The firmware reports standby on its own log, for example:

  QeConsole: FIRMWARE: Got standby mode update.  Standby: YES
  QeConsole: FIRMWARE: Got standby mode update.  Standby: NO

Suspend is used, not hibernation: MIPSdvr installs have no swap partition
to hibernate into, and suspend resumes in seconds. Resume is detected from
CLOCK_BOOTTIME advancing past CLOCK_MONOTONIC (only the former counts time
asleep); the TiVo is then woken with its own remote-control service.
"""
import json,re,subprocess,sys,time
from pathlib import Path

STATE=re.compile(rb'Got standby mode update\.\s+Standby:\s+(YES|NO)')
CONFIRM=5.0        # seconds the TiVo must stay in standby before Linux sleeps
BOOT_GRACE=240.0   # never sleep in a firmware session's first minutes
WAKE_KEY='TIVO'    # any button wakes the original firmware; TIVO is verified
REMOTE_PORT=31340


def asleep_seconds():
    return time.clock_gettime(time.CLOCK_BOOTTIME)-time.clock_gettime(time.CLOCK_MONOTONIC)


def can_suspend():
    try:states=Path('/sys/power/state').read_text().split()
    except OSError:return False
    return 'mem' in states or 'freeze' in states


def suspend(log,rtc_wake=None):
    if Path('/var/lib/opente3/no-sleep').exists():
        log('OPENTE3_STANDBY_SLEEP_SKIPPED reason=no-sleep-flag');return False
    if not can_suspend():
        log('OPENTE3_STANDBY_SLEEP_SKIPPED reason=unsupported');return False
    if rtc_wake:
        # Testing only: suspend with an RTC alarm so an unattended device wakes.
        subprocess.Popen(['rtcwake','-m','mem','-s',str(int(rtc_wake))],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        log(f'OPENTE3_STANDBY_SLEEP requested rtc_wake={int(rtc_wake)}');return True
    result=subprocess.run(['systemctl','suspend'],capture_output=True,text=True,timeout=30)
    if result.returncode:
        log('OPENTE3_STANDBY_SLEEP_FAILED '+(result.stderr.strip().splitlines() or ['?'])[-1][:160]);return False
    log('OPENTE3_STANDBY_SLEEP requested');return True


def wake_tivo(log):
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    from tivo_remote import RemoteControl
    for attempt in range(20):
        try:
            remote=RemoteControl(REMOTE_PORT);remote.press(WAKE_KEY);remote.close()
            log(f'OPENTE3_STANDBY_WAKE key={WAKE_KEY} attempt={attempt+1}');return True
        except OSError:time.sleep(1)
    log('OPENTE3_STANDBY_WAKE_FAILED');return False


class Follower:
    """Reads new lines of the current session's firmware log."""
    def __init__(self,data):
        self.data=data;self.path=None;self.handle=None;self.buffer=b''
    def current(self):
        view=json.loads((self.data/'viewer-session.json').read_text())
        if not view.get('running'):return None
        return self.data/'linuxfs/sessions'/view['session_id']/'firmware.log'
    def lines(self):
        try:path=self.current()
        except (OSError,ValueError,KeyError):path=None
        if path!=self.path:
            if self.handle:self.handle.close()
            self.path=path;self.handle=None;self.buffer=b''
            if path and path.is_file():
                self.handle=path.open('rb');self.handle.seek(0,2)  # only new events
        if not self.handle:return []
        self.buffer+=self.handle.read()
        *complete,self.buffer=self.buffer.split(b'\n')
        return complete


def main():
    import argparse
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--rtc-wake',type=int,help='testing: wake automatically after this many seconds')
    args=cli.parse_args()
    from setup_linux_translation import data_root
    data=data_root()
    def log(text):print(time.strftime('%H:%M:%S ')+text,flush=True)
    follower=Follower(data);standby=False;since=0.;slept=False
    entered=False  # the UI's own "Standby entered" for this standby period
    session=None;session_started=time.monotonic()
    baseline=asleep_seconds()
    log('OPENTE3_STANDBY_POWER_READY suspend=%d'%can_suspend())
    while True:
        from desktop_session import handle_reboot_request
        def reboot_desktop():
            log('OPENTIVO_REBOOT_TO_DESKTOP requested=1')
            time.sleep(2)  # let the native menu receive its acknowledgement
            subprocess.run(['systemctl','reboot'],check=True)
        handle_reboot_request(data,reboot_desktop)
        for line in follower.lines():
            if b'Standby entered' in line:entered=True
            elif b'Standby exited' in line:entered=False
            match=STATE.search(line)
            if not match:continue
            standby=match.group(1)==b'YES';since=time.monotonic();slept=False
            if not standby:entered=False
            log('OPENTE3_STANDBY_STATE standby=%d ui=%d'%(standby,entered))
        if follower.path!=session:
            # A new firmware session: its start-up can report standby before
            # the UI runs (2026-11-26 the laptop slept during a restart).
            session=follower.path;session_started=time.monotonic();standby=entered=False
        settled=time.monotonic()-session_started>=BOOT_GRACE
        if standby and entered and settled and not slept and time.monotonic()-since>=CONFIRM:
            slept=True;baseline=asleep_seconds()
            suspend(log,args.rtc_wake)
        gap=asleep_seconds()-baseline
        if gap>2:
            # Linux was asleep. Wake the TiVo if it is still in standby.
            log('OPENTE3_STANDBY_RESUMED asleep_seconds=%.0f'%gap)
            baseline=asleep_seconds()
            if standby:wake_tivo(log)
        time.sleep(.5)


if __name__=='__main__':main()
