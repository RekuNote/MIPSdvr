"""Battery follows the original HD-menu clock; updater scope stays separate."""
import json,time
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont
from usb_update_state import read,active
from scene_visibility import battery_scene

RESOURCES=Path(__file__).resolve().parents[1]/'resources'

class CentralStatus:
    def __init__(self,data):
        self.data=Path(data);self.checked=0;self.key=None;self.pixels=None
        self.fonts={};self.background=None;self.meter=None
        self.visibility_key=None
    def font(self,size):
        if size not in self.fonts:self.fonts[size]=ImageFont.truetype(str(RESOURCES/'HelveticaNeueLTCom-Lt.ttf'),size)
        return self.fonts[size]
    def state(self,size):
        if tuple(size)!=(1280,720):return None
        scene_blocked,guide=battery_scene(self.data)
        if scene_blocked and not guide:return None
        flags=[]
        try:
            marker=self.data/'system-info/central-visible'
            # The original Guide's own lifecycle is authoritative while the
            # separate Haxe menu clock/heartbeat can be paused underneath it.
            if not guide:
                flags=marker.read_text().split()
                if time.time()-marker.stat().st_mtime>1.5 or not flags or flags[0] not in ('0','1','2'):return None
            battery=json.loads((marker.parent/'battery.json').read_text())
        except (OSError,ValueError):battery={}
        if not guide and not flags:return None
        state=read()
        update={k:state.get(k) for k in ('phase','percent','message')} if not guide and flags[0] in ('1','2') and active(state) and len(flags)>1 and flags[1]=='1' else None
        clock_visible=guide or (flags[2]=='1' if len(flags)>2 else flags[0]=='1')
        percent=battery.get('percentage') if clock_visible and battery.get('show') and battery.get('available') else None
        brightness=255
        if not guide and len(flags)>3:
            try:
                value=int(flags[3])
                if 0<=value<=255:brightness=value
            except ValueError:pass
        return (percent,update,guide,brightness) if percent is not None or update else None
    def update(self,size):
        now=time.monotonic()
        # Native Guide Enter changes these markers before its first frame.
        # Visibility invalidation must bypass the progress refresh throttle.
        revision=[tuple(size)]
        for name in ('central-visible','native-scene'):
            try:revision.append((self.data/'system-info'/name).stat().st_mtime_ns)
            except OSError:revision.append(None)
        revision=tuple(revision)
        if revision!=self.visibility_key:self.checked=0;self.visibility_key=revision
        if now<self.checked:return False
        self.checked=now+.2
        state=self.state(size);key=json.dumps(state,sort_keys=True)
        if key==self.key:return False
        self.key=key;self.pixels=None
        if state is None:return True
        percent,update,guide,brightness=state
        image=Image.new('RGBA',(1280,720));draw=ImageDraw.Draw(image)
        if percent is not None:
            # Original My Shows meter artwork, placed under the mini-player,
            # immediately before Central's clock, rather than over the video.
            if self.meter is None:self.meter=Image.open(RESOURCES/'tivo_hd_image_disk_space_meter_bg_any.png').convert('RGBA')
            # The native clock uses the original Encore clock typeface.
            # Match its rasterized weight with a half-pixel stroke, keeping
            # the same asset and size instead of substituting a bold font.
            text=str(percent)+'%';font_size=24 if guide else 28
            label=Image.new('RGBA',(320,100));label_draw=ImageDraw.Draw(label)
            label_draw.text((0,0),text,font=self.font(font_size*2),fill=(148,148,148,255),stroke_width=1)
            # Guide's own clock is smaller, in the clear band immediately
            # above its time grid. Keep the percentage beside that clock.
            x=978-round(draw.textlength(text,font=self.font(font_size))) if guide else 911
            image.alpha_composite(label.resize((160,50),Image.Resampling.LANCZOS),(x,242 if guide else 238))
            image.alpha_composite(self.meter,(990,246))
            width=round(max(0,min(100,percent))*112/100)
            if width:draw.rounded_rectangle((996,249,996+width,254),radius=2,fill=(148,148,148,255))
            if brightness!=255:
                # The native modal already dims the firmware frame behind us.
                # Modulate battery RGB while retaining edge alpha, matching
                # that same compositing order for both text and meter artwork.
                table=[(value*brightness+127)//255 for value in range(256)]
                image=image.point(table*3+list(range(256)))
                draw=ImageDraw.Draw(image)
        if update:
            # Half-pixel weight at native resolution, rather than a full
            # pixel outline. Keep the original background fully transparent.
            labels=Image.new('RGBA',(1680,380));label_draw=ImageDraw.Draw(labels)
            def label(xy,value,size,color):
                label_draw.text((xy[0]*2,xy[1]*2),value,font=self.font(size*2),fill=color,stroke_width=1)
            label((94,28),'Updating MIPSdvr',30,(208,218,224,255))
            message=str(update.get('message') or 'Preparing update...')
            while len(message)>1 and draw.textlength(message,font=self.font(22))>650:message=message[:-2]+'…'
            label((95,70),message,22,(190,205,216,255))
            value=max(0,min(100,float(update.get('percent') or 0)))
            draw.rounded_rectangle((95,109,747,131),radius=7,fill=(1,12,24,255),outline=(103,155,185,255),width=1)
            width=round(648*value/100)
            if width:draw.rounded_rectangle((97,111,97+width,129),radius=6,fill=(68,175,224,255))
            label((758,106),str(round(value))+'%',22,(208,218,224,255))
            label((96,143),'Live TV and My Shows remain available.',20,(174,195,209,255))
            image.alpha_composite(labels.resize((840,190),Image.Resampling.LANCZOS),(0,0))
        self.pixels=image.tobytes('raw','BGRA')
        return True
