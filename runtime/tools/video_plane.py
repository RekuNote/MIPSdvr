"""Read coherent decoded Nexus surfaces alongside the original OSD surface."""
import mmap
import struct
from pathlib import Path

# Preserve the wire offsets while decoding Nexus destination origins as signed.
HEADER=struct.Struct('>4s6I2i7I2Q')
OFFSET=128

class VideoPlane:
    def __init__(self,path):
        self.path=Path(path);self.file=None;self.memory=None;self.sequence=None;self.latest=None
    def capture(self):
        if self.memory is None:
            if not self.path.is_file():return None
            self.file=self.path.open('rb')
            self.memory=mmap.mmap(self.file.fileno(),0,access=mmap.ACCESS_READ)
        for _ in range(3):
            head=bytes(self.memory[:HEADER.size]);h=HEADER.unpack(head)
            if h[0]!=b'OTVP' or h[1]!=1 or h[2]&1 or h[2]==self.sequence:return None
            width,height,pitch=h[3:6]
            if not 0<=width<=3840 or not 0<=height<=2160 or pitch!=width*4:return None
            preview=struct.unpack_from('>2i2I',self.memory,HEADER.size)
            pixels=bytes(self.memory[OFFSET:OFFSET+pitch*height]) if h[6] else b''
            if head!=self.memory[:HEADER.size]:continue
            self.sequence=h[2]
            self.latest={'pixels':pixels,'size':(width,height),'pitch':pitch,'visible':bool(h[6]),
                         'output_size':struct.unpack_from('>2I',self.memory,HEADER.size+16),'rect':h[7:11],'preview_rect':preview if preview[2] and preview[3] else None,'fps':h[11:13],'sar':h[13:15],
                         'frames':h[15],'pts90k':h[16],'time_ns':h[17]}
            return self.latest
    def close(self):
        if self.memory:self.memory.close()
        if self.file:self.file.close()
        self.memory=self.file=None

def transparent_bounds(osd,size,pitch):
    from PIL import Image
    alpha=Image.frombytes('RGBA',size,osd,'raw','ARGB',pitch,1).getchannel('A')
    return alpha.point(lambda value:255 if value<8 else 0).getbbox()

def presentation_rect(video,bounds,size):
    """Map the current hardware window into the firmware's logical canvas.

    Output resolution and the OSD canvas are independent. The actual OSD
    preview aperture is authoritative while Central is visible; cached Nexus
    preview coordinates can belong to a previously selected output mode.
    """
    rect=tuple(video['rect'])
    preview=video.get('preview_rect')
    if bounds and size[0] and size[1]:
        left,top,right,bottom=bounds
        if (left>size[0]/2 and top<8 and 0<=size[0]-right<=8
                and bottom<size[1]/2):
            return (round(left*1280/size[0]),round(top*720/size[1]),
                    round((right-left)*1280/size[0]),round((bottom-top)*720/size[1]))
        # Central's idle timeout may clear the OSD without another hardware
        # window command. Do not leave its last preview in the screen corner.
        if (preview and rect==tuple(preview) and left<=8 and top<=8
                and right>=size[0]-8 and bottom>=size[1]-8):
            return (0,0,1280,720)
    x,y,w,h=rect
    # A full-origin hardware window uses the selected output dimensions,
    # including SD modes. No fixed list of output resolutions is required.
    if x==0 and y==0 and w>0 and h>0:return (0,0,1280,720)
    output=video.get('output_size')
    if output and output[0] and output[1]:
        return (round(x*1280/output[0]),round(y*720/output[1]),
                round(w*1280/output[0]),round(h*720/output[1]))
    return rect


def composite(osd,size,pitch,video):
    """Actual firmware ARGB OSD over the decoded hardware video plane."""
    from PIL import Image
    background=Image.new('RGBA',size,(0,0,0,255))
    if video and video['visible']:
        image=Image.frombytes('RGBA',video['size'],video['pixels'],'raw','BGRA',video['pitch'],1)
        x,y,w,h=presentation_rect(video,transparent_bounds(osd,size,pitch),size)
        # Nexus main display is 1280x720; SD OSD is independently scaled.
        x,y,w,h=(round(x*size[0]/1280),round(y*size[1]/720),
                 round(w*size[0]/1280),round(h*size[1]/720))
        if w and h:background.alpha_composite(image.resize((w,h)),(x,y))
    return Image.alpha_composite(background,Image.frombytes('RGBA',size,osd,'raw','ARGB',pitch,1))
