"""Capture actual MIPSdvr firmware pixels or the displayed kiosk frame."""
import base64,io,os,sys
from pathlib import Path
from PIL import Image,ImageGrab
if '--screen' in sys.argv:
    os.environ['XAUTHORITY']='/home/tivo/.Xauthority'
    im=ImageGrab.grab(xdisplay=':0').convert('RGB')
else:
    from linux_frames import LinuxFramebuffer
    f=LinuxFramebuffer(11413)
    try:
        data=f.capture_pixels()
        if data is None:raise RuntimeError('No completed firmware frame')
        p,s=data;im=Image.frombytes('RGBA',(f.width,f.height),p,'raw','ARGB',s).convert('RGB')
    finally:f.close()
root=Path('/var/lib/opente3/previews');root.mkdir(exist_ok=True)
im.save(root/('dvr-screen-current.png' if '--screen' in sys.argv else 'dvr-firmware-current.png'))
im.thumbnail((640,360));b=io.BytesIO();im.save(b,format='JPEG',quality=55)
v=base64.b64encode(b.getvalue()).decode();print('B64LEN',len(v))
for i in range(0,len(v),32):print('OP3IMG:'+v[i:i+32])
