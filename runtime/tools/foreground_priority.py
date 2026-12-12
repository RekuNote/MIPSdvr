"""Run sound, video and menus ahead of background work on two-core machines.

The firmware asks for real-time threads, which its Linux account may not have.
With both cores busy a menu draw then spent 200-450 ms queued for 65 ms of
work. Sound comes first, then the services the menus wait for, then the rest. The kernel still keeps 5%
of the processor for everything else.
"""
import os,time
from pathlib import Path

LEVELS={'pipewire':7,'pipewire-pulse':7,'slirp4netns':6,'linux_audio.py':6,'audio_player.py':6,
        'opente3-graphics':5,'present_server.py':5,'TvGraphicsCompositorDaemon':5,
        # The menus wait for the mind service and the relays that reach it.
        'mind_bridge.py':5,'busybox':5,'mindd':5,
        'tcdui':4,'HaxeHost':4,'SiHost':4,'view_debian_translation.py':4,'Xorg':4,
        # Live sound passes through these too; below the menus it broke up
        # whenever someone moved around Central.
        'nexus_decoder.py':4,'myworld':4,'mfsd':4,'linux_vhd_storage.py':4,'tuner_feeder.py':3}
# Their children (a browser for YouTube, for example) must not inherit this.
PRIVATE={'view_debian_translation.py','Xorg'}
INTERVAL=5


def low_end():return (os.cpu_count() or 1)<=2


def role(command):
    """The program a command line runs: itself, a Python script or a firmware binary."""
    names=[os.path.basename(part) for part in command if part]
    if not names:return None
    if names[0]=='qemu-mips':name=names[-1] if names[-1] in LEVELS else next((n for n in names[1:] if n in LEVELS),None)
    elif names[0].startswith('python3'):name=next((n for n in names[1:3] if n.endswith('.py')),None)
    else:name=names[0]
    return name if name in LEVELS else None


def short_pauses(root=Path('/sys/kernel/debug/sched/fair_server'),attempts=50):
    """Give ordinary work its 5% of each core in 2 ms slices.

    Linux otherwise lets it run for 50 ms at once each second, ahead of every
    real-time thread. That is longer than one audio period: a gap in the sound.
    """
    done=True
    for core in sorted(root.glob('cpu*')):
        for _ in range(attempts):
            # Never raise the share in between: the runtime shrinks first.
            for name,value in (('runtime',2000000),('period',40000000)):
                try:
                    if int((core/name).read_text())!=value:(core/name).write_text(str(value))
                except (OSError,ValueError):break  # busy while in use; try again
            try:
                if (int((core/'runtime').read_text()),int((core/'period').read_text()))==(2000000,40000000):break
            except (OSError,ValueError):pass
            time.sleep(.02)
        else:done=False
    return done


def interruptible_kernel(path=Path('/sys/kernel/debug/sched/preempt')):
    """Let urgent threads interrupt long kernel work.

    With Debian's default (voluntary), both cores of a Mac mini froze for
    26-31 ms about five times a second: gaps in sound and jerky menus. The
    worst delay with full preemption was 5 ms.
    """
    try:
        if '(full)' in path.read_text():return True
        path.write_text('full')
        return '(full)' in path.read_text()
    except OSError:return False  # fixed when this kernel was built


def apply(proc=Path('/proc')):
    changed=0
    for process in proc.iterdir():
        if not process.name.isdigit():continue
        try:name=role((process/'cmdline').read_bytes().decode(errors='replace').split('\0'))
        except OSError:continue
        if name is None:continue
        policy=os.SCHED_RR|(os.SCHED_RESET_ON_FORK if name in PRIVATE else 0)
        try:threads=[int(t.name) for t in (process/'task').iterdir()]
        except OSError:continue
        for thread in threads:
            try:
                current=os.sched_getscheduler(thread)&~os.SCHED_RESET_ON_FORK
                # An explicit idle worker (thumbnail OCR) must stay background.
                if current in (os.SCHED_IDLE,os.SCHED_BATCH) and os.getpriority(os.PRIO_PROCESS,thread)>=19:continue
                if current in (os.SCHED_RR,os.SCHED_FIFO):
                    # Leave threads that asked for more themselves (PipeWire's 20).
                    if os.sched_getparam(thread).sched_priority==LEVELS[name] or os.sched_getparam(thread).sched_priority>max(LEVELS.values()):continue
                os.sched_setscheduler(thread,policy,os.sched_param(LEVELS[name]));changed+=1
            except OSError:pass  # the thread ended, or this kernel refuses
    return changed


def main():
    if not low_end():return
    print('OPENTE3_FOREGROUND_PRIORITY preempt=%d short_pauses=%d threads=%d'%(interruptible_kernel(),short_pauses(),apply()),flush=True)
    while True:time.sleep(INTERVAL);apply()


if __name__=='__main__':main()
