"""Play the firmware's sound in its own process (two-core machines).

Inside the viewer, sound shared Python's interpreter lock with drawing: each
large picture made it wait, which left holes in menu beeps and live sound.
The viewer writes '1' or '0' to stdin to mute media; end of input stops it.
"""
import argparse,sys,threading
from firmware_audio import receive


def main():
    cli=argparse.ArgumentParser(description=__doc__);cli.add_argument('--tcp-port',type=int);args=cli.parse_args()
    stop=threading.Event();muted=threading.Event()
    def control():
        for line in sys.stdin:
            if line.strip()=='1':muted.set()
            else:muted.clear()
        stop.set()
    threading.Thread(target=control,daemon=True).start()
    receive(stop,lambda text:print(text,flush=True),tcp_port=args.tcp_port,mute_media=muted.is_set)


if __name__=='__main__':main()
