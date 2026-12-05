"""Save actual completed firmware pixels from the Linux translation host."""
import argparse
from pathlib import Path
from PIL import Image
from linux_frames import LinuxFramebuffer

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('output',type=Path)
    parser.add_argument('--video',action='store_true',help='include the real decoded Nexus video plane')
    args=parser.parse_args();frame=LinuxFramebuffer()
    try:
        pixels,pitch=frame.capture_pixels()
        if args.video:
            from linux_video import LinuxVideoPlane
            from video_plane import composite
            plane=LinuxVideoPlane()
            try:
                video=plane.capture();composite(pixels,(frame.width,frame.height),pitch,video).save(args.output)
                print('Decoded video:',{k:video[k] for k in ('visible','size','frames','pts90k')} if video else None)
            finally:plane.close()
        else:Image.frombytes('RGBA',(frame.width,frame.height),pixels,'raw','ARGB',pitch,1).save(args.output)
        print('Captured original completed draw',frame.completed_frames)
    finally:frame.close()

if __name__=='__main__':main()
