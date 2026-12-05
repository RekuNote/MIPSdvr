#!/usr/bin/python3
"""MIPSdvr four-screen live installer. GTK/Cairo; no web runtime."""
import collections,datetime,json,math,os,re,subprocess,sys,threading,time,urllib.request
from pathlib import Path
import gi
gi.require_version('Gtk','3.0')
gi.require_version('PangoCairo','1.0')
from gi.repository import Gtk,Gdk,GLib,Pango,PangoCairo,GdkPixbuf
from install_system import disks,install,update,existing_install

REGIONS=['United States','Canada','United Kingdom','Australia','Other / Rest of World']
ZONES={'United States':'America/Los_Angeles','Canada':'America/Toronto','United Kingdom':'Europe/London','Australia':'Australia/Sydney','Other / Rest of World':'Etc/UTC'}

class Installer(Gtk.Window):
    def __init__(self):
        super().__init__(title='MIPSdvr Installer')
        self.set_default_size(1672,941);self.fit_screen();self.fullscreen();scr=self.get_screen();scr.connect('size-changed',lambda *_:self.fit_screen());scr.connect('monitors-changed',lambda *_:self.fit_screen());self.step=1;self.selected=0;self.region=REGIONS[0];self.zone=ZONES[self.region];self.boxname='My MIPSdvr';self.entries=[];self.selected_disk=None;self.network=False;self.message='';self.installing=False;self.complete=False
        self.kb=None;self.wifi=None;self.modal=None;self.failed=False;self.pct=0.0;self.t0=None;self.logs=collections.deque(maxlen=400);self.redraw_pending=False
        self.network_checking=False;self.confirm_pending=False
        # 'install' erases the drive; 'update' keeps an existing MIPSdvr's data.
        self.mode='install';self.existing={}
        self.preview='--preview' in sys.argv
        # Installed-system copy of the network page, opened by
        # opentivo-network-watchdog after 10 minutes without internet.
        self.network_only='--network-only' in sys.argv
        if self.network_only:self.step=4
        self.logo=GdkPixbuf.Pixbuf.new_from_file(str(Path(__file__).with_name('tivo-white.png')))
        import ctypes
        fc=ctypes.CDLL('libfontconfig.so.1');fc.FcConfigGetCurrent.restype=ctypes.c_void_p
        fc.FcConfigAppFontAddFile.argtypes=[ctypes.c_void_p,ctypes.c_char_p]
        fc.FcConfigAppFontAddFile(fc.FcConfigGetCurrent(),str(Path(__file__).with_name('HelveticaNeue.ttf')).encode())
        css=Gtk.CssProvider();css.load_from_data(b'''dialog { background: #00263d; color: #f3f6fa; font: 22px "Helvetica Neue LT Pro"; } label { color: #f3f6fa; } entry { background: #153d55; color: white; border: 2px solid #92c5dc; border-radius: 10px; padding: 12px; } button { background: linear-gradient(#416780,#15364b); color: white; border: 2px solid #7da7bf; border-radius: 12px; padding: 7px 20px; } list { background: #002034; } row { padding: 10px 28px; color: white; } row:selected { background: #eaf4f6; color: #061620; border-radius: 12px; } row:selected label { color: #061620; }''');Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(),css,Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.canvas=Gtk.DrawingArea();self.add(self.canvas);self.canvas.connect('draw',self.draw);self.canvas.add_events(Gdk.EventMask.BUTTON_PRESS_MASK);self.canvas.connect('button-press-event',self.click);self.connect('key-press-event',self.key)
        self.connect('delete-event',lambda *_:True);GLib.timeout_add_seconds(30,lambda:self.canvas.queue_draw() or True);self.show_all()
        if self.network_only:GLib.idle_add(lambda:(self.check_network(),False)[1])
    def fit_screen(self):
        # The live session runs without a window manager, which ignores
        # fullscreen(); size the window to the whole monitor explicitly.
        try:
            d=Gdk.Display.get_default();m=d.get_primary_monitor() or d.get_monitor(0);g=m.get_geometry()
            self.set_default_size(g.width,g.height);self.move(g.x,g.y);self.resize(g.width,g.height)
        except Exception:pass
    def text(self,c,s,x,y,size=36,color=(.96,.97,.97),bold=False,width=None):
        l=PangoCairo.create_layout(c);f=Pango.FontDescription('Helvetica Neue LT Pro '+('Bold ' if bold else ''));f.set_absolute_size(size*Pango.SCALE);l.set_font_description(f);l.set_text(s,-1)
        if width:l.set_width(int(width*Pango.SCALE));l.set_wrap(Pango.WrapMode.WORD_CHAR)
        c.set_source_rgb(*color);c.move_to(x,y);PangoCairo.show_layout(c,l);return l
    def rounded(self,c,x,y,w,h,r,fill,stroke=None):
        import math
        c.new_sub_path()
        for xx,yy,a in [(x+w-r,y+r,-math.pi/2),(x+w-r,y+h-r,0),(x+r,y+h-r,math.pi/2),(x+r,y+r,math.pi)]:c.arc(xx,yy,r,a,a+math.pi/2)
        c.close_path();c.set_source_rgba(*fill);c.fill_preserve()
        if stroke:c.set_source_rgba(*stroke);c.set_line_width(3);c.stroke()
        else:c.new_path()
    def draw(self,widget,c):
        import cairo
        self.scale=min(widget.get_allocated_width()/1672,widget.get_allocated_height()/941);self.ox=(widget.get_allocated_width()-1672*self.scale)/2;self.oy=(widget.get_allocated_height()-941*self.scale)/2
        c.set_source_rgb(0,0,0);c.paint();c.translate(self.ox,self.oy);c.scale(self.scale,self.scale)
        g=cairo.RadialGradient(700,220,0,740,350,1150);g.add_color_stop_rgb(0,.025,.25,.37);g.add_color_stop_rgb(1,0,.035,.07);c.set_source(g);c.rectangle(0,0,1672,941);c.fill()
        c.move_to(0,650);c.curve_to(700,780,850,990,1672,830);c.line_to(1672,941);c.line_to(0,941);c.close_path();c.set_source_rgba(.01,.17,.32,.45);c.fill()
        c.move_to(500,0);c.curve_to(880,240,1130,-90,1672,40);c.line_to(1672,0);c.close_path();c.set_source_rgba(.01,.22,.35,.35);c.fill()
        c.save();c.translate(82,21);c.scale(73/self.logo.get_width(),104/self.logo.get_height());Gdk.cairo_set_source_pixbuf(c,self.logo,0,0);c.paint();c.restore()
        self.text(c,'MIPSdvr',192,18,48,color=(.68,.87,.98));self.text(c,'Network Setup' if self.network_only else self.install_status() if self.t0 else f'Installer (Step {min(self.step,4)} of 4)',197,83,26,color=(.75,.85,.91));self.text(c,datetime.datetime.now().strftime('%I:%M%p').lstrip('0').lower(),1490,50,26)
        c.set_source_rgb(.1,.62,.78);c.rectangle(0,150,1672,3);c.fill()
        self.maybe_confirm()
        if self.t0:
            self.draw_progress_bar(c);self.draw_logs(c)
            if self.modal:self.draw_modal(c)
            return False
        if self.kb:self.draw_kb(c);return False
        if self.wifi is not None:self.draw_wifi(c);return False
        titles={1:('Choose Your Region','Select the region where you will use MIPSdvr.'),2:('Select Installation Drive','Choose the drive where MIPSdvr will be installed.'),3:('Set Up Your MIPSdvr','Set your time zone and choose a name for this device.'),4:('Connect to the Internet','MIPSdvr needs the internet for Jellyfin, live TV and the TV guide.' if self.network_only else 'Connect to download the packages needed to install MIPSdvr.')}
        a,b=titles[self.step];self.text(c,a,245 if self.step==2 else 215,184,41,bold=True);self.text(c,b,250 if self.step==2 else 218,250,27)
        if self.step==1:self.rows(c,REGIONS,295,345,1080,68)
        elif self.step==2:
            self.rounded(c,250,318,1170,105,18,(.3,.08,.12,.75),(.8,.29,.35,1));self.text(c,'⚠',283,325,46,color=(1,.86,.25));self.text(c,'Warning: Installing erases the selected drive.',394,330,27,color=(1,.96,.76),bold=True);self.text(c,'All data on that drive will be lost. A drive that already has MIPSdvr can be updated instead.',397,374,22)
            if self.entries:self.rows(c,[f"Drive {i} – {d['size']/1e9:.0f} GB\n{d['model']}"+(f"  ·  MIPSdvr installed ({self.existing[d['path']]['hostname'] or 'this device'}) – Update available" if self.existing.get(d['path']) else '') for i,d in enumerate(self.entries)],250,451,1170,97)
            else:self.text(c,'No eligible installation drive was found.',280,490,32)
        elif self.step==3:self.rows(c,[('Region',self.region),('Time Zone',self.zone),('Device Name',self.boxname)],225,335,1220,92)
        else:
            self.rounded(c,220,318,1230,106,18,(.02,.2,.29,.6),(.44,.69,.8,1));self.text(c,'Ethernet Recommended',384,330,29,bold=True);self.text(c,'For the most reliable connection, use a wired connection if possible.' if self.network_only else 'For the fastest and most reliable installation, use a wired connection if possible.',384,374,22)
            self.rows(c,['Use Wired (Ethernet) Connection','Connect to Wi-Fi','Help with Network Setup'],220,455,1230,76)
            if self.message:self.text(c,self.message,225,751,23,color=(.73,.89,1),width=1200)
        if self.step>1:self.button(c,90,818,180,52,'‹  Close' if self.network_only else '‹  Back')
        if self.step>1:self.button(c,1320,818,265,52,'Done  ›' if self.network_only else 'Continue  ›',enabled=(bool(self.entries) if self.step==2 else self.network if self.step==4 else True))
        if self.modal:self.draw_modal(c)
        return False
    def rows(self,c,rows,x,y,w,h,sel=None):
        sel=self.selected if sel is None else sel;self.row_box=(x,y,w,h,len(rows));self.rounded(c,x,y,w,h*len(rows)+12,19,(0,.075,.12,.65),(.5,.81,.91,1))
        for i,s in enumerate(rows):
            yy=y+15+i*h
            if i==sel:self.rounded(c,x-15,yy+5,w+30,h-5,17,(.91,.95,.96,1),(.95,1,1,1))
            color=(.015,.04,.05) if i==sel else (.97,.98,.98)
            if isinstance(s,tuple):
                self.text(c,s[0],x+72,yy+18,29,color=color,width=410)
                self.text(c,s[1],x+650,yy+18,29,color=color,width=w-735)
                self.text(c,'›',x+w-45,yy+11,34,color=color)
                continue
            lines=s.split('\n');self.text(c,lines[0],x+72,yy+13,33 if self.step==1 else 29,color=color)
            if len(lines)>1:self.text(c,lines[1],x+72,yy+52,21,color=color)
            if self.step!=2:self.text(c,'›',x+w-45,yy+11,34,color=color)
    def button(self,c,x,y,w,h,label,enabled=True):
        self.rounded(c,x,y,w,h,18,(.12,.26,.35,.95),(.43,.59,.69,1));self.text(c,label,x+27,y+10,25,color=(.96,.98,1) if enabled else (.51,.59,.64))
    def click(self,w,event):
        x=(event.x-self.ox)/self.scale;y=(event.y-self.oy)/self.scale
        if self.modal:self.modal_click(x,y);self.canvas.queue_draw();return
        if self.installing or self.complete:return
        if self.kb:self.kb_click(x,y);self.canvas.queue_draw();return
        if self.wifi is not None:self.wifi_click(x,y);self.canvas.queue_draw();return
        if 818<=y<=870:
            if 90<=x<=270 and self.network_only:Gtk.main_quit();return
            if 90<=x<=270 and self.step>1:self.step-=1;self.selected=0
            elif 1320<=x<=1585 and self.step>1:self.next()
        else:
            bx,by,bw,bh,n=getattr(self,'row_box',(0,0,0,1,0));i=int((y-by-15)/bh)
            if bx-15<x<bx+bw+15 and by<y<by+bh*n+12 and 0<=i<n:self.selected=i;self.activate()
        self.canvas.queue_draw()
    def key(self,w,e):
        if self.modal:self.modal_key(e);self.canvas.queue_draw();return True
        if self.installing or self.complete:return True
        if self.kb:self.kb_key(e);self.canvas.queue_draw();return True
        if self.wifi is not None:self.wifi_key(e);self.canvas.queue_draw();return True
        n=getattr(self,'row_box',(0,0,0,0,1))[-1]
        if e.keyval==Gdk.KEY_Down:self.selected=min(n-1,self.selected+1)
        elif e.keyval==Gdk.KEY_Up:self.selected=max(0,self.selected-1)
        elif e.keyval in (Gdk.KEY_Return,Gdk.KEY_KP_Enter):self.activate()
        elif e.keyval==Gdk.KEY_Escape and self.network_only:Gtk.main_quit();return True
        elif e.keyval==Gdk.KEY_Left and self.network_only:Gtk.main_quit();return True
        elif e.keyval==Gdk.KEY_Left and self.step>1:self.step-=1;self.selected=0
        elif e.keyval==Gdk.KEY_Right and self.step>1:self.next()
        elif e.keyval==Gdk.KEY_Escape and self.step>1:self.step-=1;self.selected=0
        self.canvas.queue_draw();return True
    # ---- On-screen keyboard (arrow keys + Enter, mouse, or a physical keyboard) ----
    KB_ROWS={False:['abcdefghijklm','nopqrstuvwxyz','1234567890-_.'],True:['!"#$%&\'()*+,/',':;<=>?@[\\]^`{','|}~1234567890']}
    KB_X,KB_Y,KB_W,KB_H,KB_GX,KB_GY=216,404,96,72,8,82
    def open_kb(self,title,subtitle,value,done,secret=False,maxlen=63,cancel=None):
        self.kb=dict(title=title,subtitle=subtitle,value=value,done=done,cancel=cancel,secret=secret,show=False,shift=False,symbols=False,r=0,c=0,maxlen=maxlen,error='')
        self.canvas.queue_draw()
    def kb_specials(self):
        k=self.kb;keys=[('shift','Shift',2),('sym','abc' if k['symbols'] else '&123',2),('space','Space',2.5 if k['secret'] else 3.5),('del','Delete',2),('clear','Clear',1.5)]
        if k['secret']:keys.append(('show','Hide' if k['show'] else 'Show',1.5))
        keys.append(('done','Done',1.5 if k['secret'] else 2));return keys
    def kb_special_spans(self):
        out=[];u=0
        for kid,label,units in self.kb_specials():out.append((kid,label,u,units));u+=units
        return out
    def kb_char(self,r,col):
        k=self.kb;ch=self.KB_ROWS[k['symbols']][r][col]
        return ch.upper() if k['shift'] and ch.isalpha() else ch
    def draw_kb(self,c):
        k=self.kb;self.text(c,k['title'],215,184,41,bold=True);self.text(c,k['subtitle'],218,250,27,width=1240)
        self.rounded(c,215,306,1242,74,16,(.02,.14,.21,.92),(.57,.82,.93,1))
        shown=k['value'] if not k['secret'] or k['show'] else '\u2022'*len(k['value'])
        l=self.text(c,shown,240,322,32);tw=l.get_pixel_size()[0]
        c.set_source_rgb(.57,.82,.93);c.rectangle(242+tw,320,3,44);c.fill()
        for r,row in enumerate(self.KB_ROWS[k['symbols']]):
            for col in range(len(row)):self.kb_key_box(c,self.KB_X+col*self.KB_W,self.KB_Y+r*self.KB_GY,self.KB_W-self.KB_GX,self.kb_char(r,col),k['r']==r and k['c']==col)
        for i,(kid,label,u,units) in enumerate(self.kb_special_spans()):
            on=(kid=='shift' and k['shift']) or (kid=='show' and k['show'])
            self.kb_key_box(c,self.KB_X+u*self.KB_W,self.KB_Y+3*self.KB_GY,units*self.KB_W-self.KB_GX,label,k['r']==3 and k['c']==i,small=True,on=on)
        if k['error']:self.text(c,k['error'],218,738,24,color=(1,.75,.6),width=1240)
        else:self.text(c,'Use the arrow keys to move and Enter to select. You can also type on a keyboard.',218,738,22,color=(.73,.85,.92))
        self.button(c,90,818,180,52,'\u2039  Back')
    def kb_key_box(self,c,x,y,w,label,focused,small=False,on=False):
        fill=(.91,.95,.96,1) if focused else (.16,.4,.53,.95) if on else (.05,.17,.25,.92)
        self.rounded(c,x,y,w,self.KB_H,13,fill,(.95,1,1,1) if focused else (.36,.58,.7,1))
        size=24 if small else 30;l=PangoCairo.create_layout(c);f=Pango.FontDescription('Helvetica Neue LT Pro');f.set_absolute_size(size*Pango.SCALE);l.set_font_description(f);l.set_text(label,-1)
        lw,lh=l.get_pixel_size();c.set_source_rgb(*((.015,.04,.05) if focused else (.97,.98,.98)));c.move_to(x+(w-lw)/2,y+(self.KB_H-lh)/2);PangoCairo.show_layout(c,l)
    def kb_press(self):
        k=self.kb;k['error']=''
        if k['r']<3:
            if len(k['value'])<k['maxlen']:k['value']+=self.kb_char(k['r'],k['c'])
            return
        kid=self.kb_specials()[k['c']][0]
        if kid=='shift':k['shift']=not k['shift']
        elif kid=='sym':k['symbols']=not k['symbols']
        elif kid=='space':
            if len(k['value'])<k['maxlen']:k['value']+=' '
        elif kid=='del':k['value']=k['value'][:-1]
        elif kid=='clear':k['value']=''
        elif kid=='show':k['show']=not k['show']
        elif kid=='done':
            cur=k;err=k['done'](k['value'])
            if err:cur['error']=err
            elif self.kb is cur:self.kb=None
    def kb_close(self):
        cancel=self.kb['cancel'];self.kb=None
        if cancel:cancel()
    def kb_move(self,dr,dc):
        k=self.kb;cols=len(self.KB_ROWS[False][0]);spans=self.kb_special_spans()
        if dc:
            n=len(spans) if k['r']==3 else cols;k['c']=(k['c']+dc)%n;return
        if k['r']==3:
            if dr<0:kid,label,u,units=spans[k['c']];k['r']=2;k['c']=min(cols-1,int(u+units/2))
            return
        nr=k['r']+dr
        if nr<0:return
        if nr==3:
            centre=k['c']+.5;k['c']=next((i for i,(kid,label,u,units) in enumerate(spans) if u<=centre<u+units),len(spans)-1)
        k['r']=nr
    def kb_key(self,e):
        k=self.kb;v=e.keyval
        if v==Gdk.KEY_Escape:self.kb_close()
        elif v==Gdk.KEY_Left:self.kb_move(0,-1)
        elif v==Gdk.KEY_Right:self.kb_move(0,1)
        elif v==Gdk.KEY_Up:self.kb_move(-1,0)
        elif v==Gdk.KEY_Down:self.kb_move(1,0)
        elif v in (Gdk.KEY_Return,Gdk.KEY_KP_Enter):self.kb_press()
        elif v==Gdk.KEY_BackSpace:k['value']=k['value'][:-1];k['error']=''
        elif not e.state&(Gdk.ModifierType.CONTROL_MASK|Gdk.ModifierType.MOD1_MASK):
            ch=chr(Gdk.keyval_to_unicode(v) or 0)
            if ' '<=ch<='~' and len(k['value'])<k['maxlen']:
                # Typed on a physical keyboard: put focus on Done so Enter submits.
                k['value']+=ch;k['error']='';k['r']=3;k['c']=len(self.kb_specials())-1
    def kb_click(self,x,y):
        k=self.kb
        if 818<=y<=870 and 90<=x<=270:self.kb_close();return
        r=int((y-self.KB_Y)//self.KB_GY)
        if not (0<=r<=3) or (y-self.KB_Y)-r*self.KB_GY>self.KB_H:return
        u=(x-self.KB_X)/self.KB_W
        if r<3:
            col=int(u)
            if 0<=col<len(self.KB_ROWS[False][0]):k['r'],k['c']=r,col;self.kb_press()
            return
        for i,(kid,label,su,units) in enumerate(self.kb_special_spans()):
            if su<=u<su+units:k['r'],k['c']=3,i;self.kb_press();return

    # ---- Wi-Fi network picker ----
    WIFI_VISIBLE=5
    def open_wifi(self):
        self.wifi=dict(networks=[],sel=0,top=0,status='Searching for Wi-Fi networks...',busy=True)
        self.canvas.queue_draw();self.scan_wifi()
    @staticmethod
    def nmcli_fields(line):
        out=[''];i=0
        while i<len(line):
            ch=line[i]
            if ch=='\\' and i+1<len(line):out[-1]+=line[i+1];i+=2;continue
            if ch==':':out.append('')
            else:out[-1]+=ch
            i+=1
        return out
    def scan_wifi(self):
        w=self.wifi;w['busy']=True;w['status']='Searching for Wi-Fi networks...'
        def work():
            nets={};status=''
            try:
                subprocess.run(['nmcli','radio','wifi','on'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=15)
                r=subprocess.run(['nmcli','-t','-e','yes','-f','IN-USE,SSID,SIGNAL,SECURITY','device','wifi','list','--rescan','yes'],capture_output=True,text=True,timeout=40)
                for line in r.stdout.splitlines():
                    f=self.nmcli_fields(line)
                    if len(f)<4 or not f[1]:continue
                    sig=int(f[2]) if f[2].isdigit() else 0;sec=f[3].strip() not in ('','--')
                    old=nets.get(f[1])
                    if not old or sig>old['signal']:nets[f[1]]=dict(ssid=f[1],signal=sig,secure=sec,active=f[0].strip()=='*')
                if r.returncode and not nets:status='No Wi-Fi adapter was found. Use a wired (Ethernet) connection.'
            except FileNotFoundError:status='Wi-Fi is not available on this device. Use a wired (Ethernet) connection.'
            except subprocess.TimeoutExpired:status='The Wi-Fi search timed out. Select Search Again.'
            def done():
                if self.wifi is not w:return False
                w['networks']=sorted(nets.values(),key=lambda n:(-n['signal'],n['ssid'].lower()));w['busy']=False
                w['status']=status or ('Select your Wi-Fi network.' if w['networks'] else 'No Wi-Fi networks were found. Select Search Again.')
                w['sel']=min(w['sel'],len(self.wifi_items())-1);self.wifi_scroll();self.canvas.queue_draw();return False
            GLib.idle_add(done)
        threading.Thread(target=work,daemon=True).start()
    def wifi_items(self):
        items=[]
        for n in self.wifi['networks']:
            q='Excellent' if n['signal']>=75 else 'Good' if n['signal']>=50 else 'Fair' if n['signal']>=30 else 'Weak'
            items.append((n['ssid'],('Connected, ' if n['active'] else '')+('Secured, ' if n['secure'] else 'Open, ')+q+' signal'))
        return items+[('Search Again',''),('Other Network...','Enter a hidden network name')]
    def wifi_scroll(self):
        w=self.wifi;v=self.WIFI_VISIBLE
        if w['sel']<w['top']:w['top']=w['sel']
        elif w['sel']>=w['top']+v:w['top']=w['sel']-v+1
    def draw_wifi(self,c):
        import math
        w=self.wifi;items=self.wifi_items();v=self.WIFI_VISIBLE
        self.text(c,'Choose a Wi-Fi Network',215,184,41,bold=True);self.text(c,w['status'],218,250,27,width=1240)
        vis=items[w['top']:w['top']+v];self.rows(c,vis,220,318,1230,76,sel=w['sel']-w['top'])
        c.set_source_rgb(.57,.82,.93)
        if w['top']>0:c.move_to(835,300);c.line_to(855,300);c.line_to(845,288);c.close_path();c.fill()
        if w['top']+v<len(items):c.move_to(835,318+76*len(vis)+22);c.line_to(855,318+76*len(vis)+22);c.line_to(845,318+76*len(vis)+34);c.close_path();c.fill()
        if self.message:self.text(c,self.message,225,751,23,color=(.73,.89,1),width=1200)
        self.button(c,90,818,180,52,'\u2039  Back')
    def wifi_key(self,e):
        w=self.wifi;n=len(self.wifi_items())
        if e.keyval==Gdk.KEY_Down:w['sel']=min(n-1,w['sel']+1)
        elif e.keyval==Gdk.KEY_Up:w['sel']=max(0,w['sel']-1)
        elif e.keyval in (Gdk.KEY_Return,Gdk.KEY_KP_Enter):self.wifi_activate()
        elif e.keyval==Gdk.KEY_Escape:self.wifi=None;self.selected=1
        self.wifi_scroll() if self.wifi is not None else None
    def wifi_click(self,x,y):
        if 818<=y<=870 and 90<=x<=270:self.wifi=None;self.selected=1;return
        w=self.wifi;i=int((y-318-15)//76)
        if 205<x<1465 and 318<y<318+76*self.WIFI_VISIBLE+12 and 0<=w['top']+i<len(self.wifi_items()) and i<self.WIFI_VISIBLE:w['sel']=w['top']+i;self.wifi_activate()
    def wifi_activate(self):
        w=self.wifi
        if w['busy']:return
        nets=w['networks'];i=w['sel']
        if i<len(nets):
            n=nets[i]
            if n['active']:self.wifi=None;self.step=4;self.selected=1;self.check_network(restart=True);return
            if n['secure']:self.ask_wifi_password(n['ssid'],False)
            else:self.connect_wifi(n['ssid'],'',False)
        elif i==len(nets):self.message='';self.scan_wifi()
        else:
            def ssid(v):
                if not v.strip():return 'Enter the network name.'
                self.kb=None;self.ask_wifi_password(v.strip(),True)
            self.open_kb('Other Network','Enter the name (SSID) of the hidden Wi-Fi network.','',ssid,maxlen=32)
    def ask_wifi_password(self,ssid,hidden):
        def pw(v):
            if not v and not hidden:return 'Enter the Wi-Fi password.'
            self.kb=None;self.connect_wifi(ssid,v,hidden)
        self.open_kb('Enter Wi-Fi Password',f'Enter the password for \u201c{ssid}\u201d.','',pw,secret=True,maxlen=63)
    def connect_wifi(self,ssid,password,hidden):
        w=self.wifi;w['busy']=True;w['status']=f'Connecting to \u201c{ssid}\u201d...';self.message='';self.canvas.queue_draw()
        def work():
            def profiles():
                try:return set(subprocess.run(['nmcli','-t','-g','NAME','connection','show'],capture_output=True,text=True,timeout=15).stdout.splitlines())
                except Exception:return set()
            before=profiles()
            cmd=['nmcli','-w','45','device','wifi','connect',ssid]+(['password',password] if password else [])+(['hidden','yes'] if hidden else [])
            try:r=subprocess.run(cmd,capture_output=True,text=True,timeout=60);ok=r.returncode==0;err=(r.stderr or r.stdout).lower()
            except Exception:ok=False;err=''
            if not ok and ssid not in before and ssid in profiles():
                # Drop only the profile this failed attempt created, so a retry asks again.
                subprocess.run(['nmcli','connection','delete','id',ssid],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            def done():
                if self.wifi is not w:return False
                w['busy']=False
                if ok:self.wifi=None;self.step=4;self.selected=1;self.check_network(restart=True)
                else:
                    w['status']='Select your Wi-Fi network.'
                    self.message=f'Could not connect to \u201c{ssid}\u201d. '+('Check the password and try again.' if 'secret' in err or 'password' in err or 'auth' in err else 'Move closer to the router or try again.')
                self.canvas.queue_draw();return False
            GLib.idle_add(done)
        threading.Thread(target=work,daemon=True).start()
    def choose(self,title,options,initial):
        d=Gtk.Dialog(title=title,transient_for=self,modal=True);d.set_default_size(620,420);d.add_button('Back',Gtk.ResponseType.CANCEL);d.add_button('Continue',Gtk.ResponseType.OK)
        box=Gtk.ListBox();box.set_selection_mode(Gtk.SelectionMode.SINGLE)
        for s in options:box.add(Gtk.Label(label=s,xalign=0))
        box.connect('row-activated',lambda *_:d.response(Gtk.ResponseType.OK));d.get_content_area().add(box);d.show_all();box.select_row(box.get_row_at_index(options.index(initial)))
        result=options[box.get_selected_row().get_index()] if d.run()==Gtk.ResponseType.OK else None;d.destroy();return result
    def activate(self):
        if self.step==1:
            self.region=REGIONS[self.selected];self.zone=ZONES[self.region];self.entries=disks();self.step=2;self.selected=0
            self.existing={d['path']:existing_install(d['path']) for d in self.entries}
        elif self.step==2:
            if self.entries:
                self.selected_disk=self.entries[self.selected];self.mode='install'
                if self.existing.get(self.selected_disk['path']):self.modal=dict(kind='mode',focus=2)
                else:self.step=3;self.selected=0
        elif self.step==3:
            if self.selected==0:
                region=self.choose('Region',REGIONS,self.region)
                if region:self.region=region;self.zone=ZONES[region]
            elif self.selected==1:
                def zone(v):
                    v=v.strip()
                    if not v or '..' in v or not (Path('/usr/share/zoneinfo')/v).is_file():return 'Unknown time zone. Use a name such as America/New_York.'
                    self.zone=v
                self.open_kb('Time Zone','Enter a time zone, such as America/New_York.',self.zone,zone,maxlen=40)
            else:
                def name(v):
                    v=v.strip()
                    if not v:return 'Enter a name for this device.'
                    self.boxname=v
                self.open_kb('Device Name','Choose a name for this MIPSdvr.',self.boxname,name,maxlen=32)
        elif self.step==4:
            if self.selected==0:
                if self.network and not self.network_only:self.next()
                else:self.check_network()
            elif self.selected==1:self.message='';self.open_wifi()
            else:self.message='Plug in Ethernet, or select Connect to Wi-Fi, choose your network and enter its password.'
    @staticmethod
    def dns_query(server,name,timeout=3):
        """Minimal DNS A-record lookup sent straight to one server over UDP."""
        import socket,struct,random
        qid=random.randrange(65536)
        q=struct.pack('>HHHHHH',qid,0x0100,1,0,0,0)+b''.join(bytes([len(p)])+p.encode() for p in name.split('.'))+b'\0'+struct.pack('>HH',1,1)
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
            sock.settimeout(timeout);sock.sendto(q,(server,53));data=sock.recv(4096)
        rid,flags,qd,an,_,_=struct.unpack('>HHHHHH',data[:12])
        if rid!=qid or flags&0xF:return []
        def skip(i):
            while True:
                n=data[i]
                if n==0:return i+1
                if n>=0xC0:return i+2
                i+=n+1
        i=12
        for _ in range(qd):i=skip(i)+4
        ips=[]
        for _ in range(an):
            i=skip(i);rtype,rclass,ttl,rlen=struct.unpack('>HHIH',data[i:i+10]);i+=10
            if rtype==1 and rlen==4:ips.append('.'.join(str(b) for b in data[i:i+4]))
            i+=rlen
        return ips
    @staticmethod
    def router_dns():
        try:
            out=subprocess.run(['nmcli','-t','-g','IP4.DNS','device','show'],capture_output=True,text=True,timeout=8).stdout
            return [x.strip() for line in out.splitlines() for x in line.split('|') if re.fullmatch(r'[0-9.]+',x.strip())]
        except Exception:return []
    @staticmethod
    def repair_dns(host,log,write):
        """System DNS failed. Ask the router's DNS servers directly, then public
        resolvers. On the live USB, point /etc/resolv.conf at what works."""
        try:log('/etc/resolv.conf: '+(Path('/etc/resolv.conf').read_text().strip().replace('\n',' | ') or '(empty)'))
        except OSError as e:log(f'/etc/resolv.conf unreadable: {e}')
        router=Installer.router_dns();log('router DNS from NetworkManager: '+(', '.join(router) or 'none'))
        working=[];ips=[]
        for server in router+['1.1.1.1','8.8.8.8','9.9.9.9']:
            if server in working:continue
            try:got=Installer.dns_query(server,host)
            except (OSError,IndexError,ValueError) as e:log(f'DNS {server}: {e.__class__.__name__}: {e}');continue
            log(f'DNS {server}: {", ".join(got) or "no answer"}')
            if got:working.append(server);ips=ips or got
            if len(working)>=2:break
        if working and write:
            try:
                # Stop NetworkManager replacing the repaired file on this live session.
                Path('/etc/NetworkManager/conf.d').mkdir(parents=True,exist_ok=True)
                Path('/etc/NetworkManager/conf.d/90-opentivo-dns.conf').write_text('[main]\ndns=none\n')
                try:subprocess.run(['nmcli','general','reload','conf'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10)
                except Exception as e:log(f'nmcli reload: {e}')
                p=Path('/etc/resolv.conf')
                if p.is_symlink():p.unlink()
                p.write_text(''.join(f'nameserver {x}\n' for x in working));log('wrote /etc/resolv.conf: '+', '.join(working))
            except Exception as e:log(f'could not update /etc/resolv.conf: {e}')
        return ips
    @staticmethod
    def probe_internet(log=lambda s:None,fix_dns=False,*,deadline=None,cancel=None):
        # Share the bounded, process-isolated probe with native setup. A libc
        # resolver stall must not outlive cancellation or the overall deadline.
        from network_probe import probe_internet
        return probe_internet(log,fix_dns,deadline=deadline,cancel=cancel)
    def fix_clock(self,server_time):
        # The live system has no time sync. A badly wrong clock makes apt
        # reject the Debian release files, so set it from the mirror's clock.
        if server_time is None or self.network_only or os.geteuid()!=0:return
        if abs(time.time()-server_time)>300:
            subprocess.run(['date','-u','-s','@%d'%int(server_time)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5)
    def check_network(self,restart=False):
        # Enter/key repeat must not continually cancel a check that is already
        # running. A newly selected network explicitly starts a fresh one.
        if self.network_checking and not restart:return
        self.net_gen=getattr(self,'net_gen',0)+1;gen=self.net_gen
        self.network=False;self.network_checking=True
        if not self.network_only and self.step==4:self.confirm_pending=True
        self.message='Testing internet connection...';self.canvas.queue_draw()
        def log(line):
            try:
                with open('/tmp/opentivo-network-check.log','a') as f:f.write(f'{datetime.datetime.now():%H:%M:%S} {line}\n')
            except OSError:pass
        def work():
            ok=False;reason='';when=None;deadline=time.monotonic()+40;attempt=0
            # A new connection can take a few seconds to get an address and DNS.
            try:
                while True:
                    attempt+=1;ok,reason,when=self.probe_internet(log,fix_dns=attempt>=2 and not self.network_only and os.geteuid()==0)
                    if ok or time.monotonic()>deadline or gen!=self.net_gen:break
                    def waiting(n=attempt):
                        if gen==self.net_gen:self.message=f'Testing internet connection... (try {n+1})';self.canvas.queue_draw()
                        return False
                    GLib.idle_add(waiting);time.sleep(4)
            except Exception as error:
                log(f'Internet check failed: {type(error).__name__}: {error}');ok=False;reason='check'
            if gen!=self.net_gen:return
            if ok:
                # Clock setup is separate from whether the connection works.
                # Its failure must not strand the page in "Testing...".
                try:self.fix_clock(when)
                except Exception as error:log(f'Clock adjustment failed: {type(error).__name__}: {error}')
                msg='Internet connection successful. Select Done to return to MIPSdvr.' if self.network_only else 'Internet connection successful.'
            else:
                msg={'dns':'Connected, but this device cannot look up deb.debian.org (DNS). Check the router, or try another network.',
                     'timeout':'Connected, but deb.debian.org did not answer. The network may block it or need a sign-in page.',
                     'connect':'Connected, but deb.debian.org refused the connection. The network may block it or need a sign-in page.',
                     'check':'Could not finish checking the internet connection. Select the connection again to retry.'}.get(reason,'Connected, but the download server returned an error ('+reason+'). Try again shortly.')
                try:
                    st=subprocess.run(['nmcli','-t','-g','STATE','general'],capture_output=True,text=True,timeout=5).stdout.strip()
                    if st and not st.startswith('connected'):msg='No network connection yet. Plug in Ethernet or connect to Wi-Fi.'
                except Exception:pass
                msg+=' Details: /tmp/opentivo-network-check.log'
            def done():
                if gen!=self.net_gen:return False
                self.network=ok;self.network_checking=False;self.message=msg
                self.maybe_confirm()
                self.canvas.queue_draw();return False
            GLib.idle_add(done)
        threading.Thread(target=work,daemon=True).start()
    def next(self):
        if self.network_only:
            if self.network:Gtk.main_quit()
            return
        if self.step==2:self.activate()
        elif self.step==3:self.step=4;self.selected=0;self.check_network(restart=True)
        elif self.step==4:
            if not self.selected_disk:self.message='Go back and select an installation drive first.'
            elif self.network:self.open_confirm()
            else:self.check_network()
        self.canvas.queue_draw()
    # ---- Confirmation, live installation view and completion ----
    def hostname(self):
        return re.sub('[^a-z0-9-]','-',self.boxname.lower()).strip('-')[:63] or 'opentivo'
    def open_confirm(self):
        self.confirm_pending=False;self.modal=dict(kind='confirm',focus=0);self.canvas.queue_draw()
    def maybe_confirm(self):
        # Network completion may arrive behind a keyboard/picker. Retain the
        # pending prompt and show it as soon as the network page is visible.
        # Opening consumes it, so choosing Back does not reopen it immediately.
        if (self.confirm_pending and self.network and not self.network_only
                and self.step==4 and self.selected_disk and self.modal is None
                and self.kb is None and self.wifi is None and self.t0 is None):
            self.open_confirm()
    def confirm_items(self):
        d=self.selected_disk;size=d['size']/1e9
        if self.mode=='update':
            name=self.existing.get(d['path'],{}).get('hostname') or 'this device'
            return [('Update',f"MIPSdvr on {d['model']} \u2013 {size:.0f} GB ({d['path']}). Nothing on this drive is erased.",False),
                    ('Kept','Recordings, channels and the TiVo database, your Jellyfin sign-in and settings, Wi-Fi, the device name ('+name+') and time zone.',False),
                    ('Replaced','The MIPSdvr software and hardware adapters, with the build on this USB drive.',False),
                    ('Startup','The bootloader is refreshed. Your device restarts into TiVo when the USB drive is removed.',False)]
        return [('Erase',f"{d['model']} \u2013 {size:.0f} GB ({d['path']}). All partitions and files on this drive will be deleted.",True),
                ('Partitions',f'A 512 MB UEFI system partition and a {max(size-.5,0):.0f} GB MIPSdvr system partition.',False),
                ('Base System','Debian 13 with the Linux kernel, Wi-Fi and audio firmware and the UEFI bootloader, downloaded from deb.debian.org.',False),
                ('MIPSdvr','The MIPSdvr build on this USB drive, set to start automatically with a black boot screen.',False),
                ('Settings',f'Name {self.boxname} ({self.hostname()}), {self.region}, time zone {self.zone}.',False),
                ('Network','Your current network settings are copied so MIPSdvr connects on first start.',False),
                ('Startup','MIPSdvr becomes the first startup option. Your device restarts into TiVo when the USB drive is removed.',False)]
    def modal_buttons(self):
        m=self.modal
        if m['kind']=='confirm':return ['\u2039  Back','Update MIPSdvr' if self.mode=='update' else 'Erase and Install']
        if m['kind']=='mode':return ['\u2039  Back','Erase and Reinstall','Update']
        if m['kind']=='error':return ['\u2039  Back']
        if m['kind']=='done' and not m.get('usb'):return ['Restart Now']
        return []
    def modal_geometry(self):
        k=self.modal['kind']
        if k=='confirm':return 236,180,1200,640
        if k=='mode':return 336,250,1000,440
        return 386,280,900,380
    def draw_modal(self,c):
        m=self.modal;x,y,w,h=self.modal_geometry()
        c.set_source_rgba(0,.01,.03,.72);c.rectangle(0,0,1672,941);c.fill()
        self.rounded(c,x,y,w,h,24,(.01,.12,.19,.98),(.5,.81,.91,1))
        if m['kind']=='confirm':
            self.text(c,'Ready to update MIPSdvr?' if self.mode=='update' else 'Ready to install MIPSdvr?',x+50,y+34,38,bold=True)
            self.text(c,'These changes will be made:',x+52,y+96,24,color=(.73,.85,.92))
            yy=y+148
            for label,body,warn in self.confirm_items():
                col=(1,.86,.5) if warn else (.97,.98,.98)
                self.text(c,label,x+52,yy,22,color=(1,.86,.5) if warn else (.57,.82,.93),bold=True)
                l=self.text(c,body,x+250,yy,22,color=col,width=w-300);yy+=max(l.get_pixel_size()[1],30)+14
        elif m['kind']=='mode':
            name=self.existing.get(self.selected_disk['path'],{}).get('hostname') or 'this device'
            self.text(c,'MIPSdvr is already on this drive',x+50,y+40,38,bold=True)
            self.text(c,f'This drive has MIPSdvr ({name}). Update it to the build on this USB drive, keeping your recordings, channels, Jellyfin sign-in and settings.',x+52,y+112,25,width=w-104)
            self.text(c,'Erase and Reinstall deletes everything on the drive and starts again.',x+52,y+232,22,color=(1,.86,.5),width=w-104)
        elif m['kind']=='done':
            self.text(c,'MIPSdvr is updated' if self.mode=='update' else 'MIPSdvr is installed',x+50,y+40,40,bold=True)
            if m.get('usb'):
                self.text(c,'Unplug the USB drive now.',x+52,y+120,30,color=(1,.93,.7),bold=True)
                self.text(c,'Your device will restart into TiVo automatically as soon as the USB drive is removed.',x+52,y+172,25,width=w-104)
                dots='.'*(1+int(time.monotonic())%3)
                self.text(c,'Waiting for the USB drive to be removed'+dots,x+52,y+290,22,color=(.73,.85,.92))
            else:
                self.text(c,'Unplug the USB drive, then select Restart Now to start TiVo.',x+52,y+130,27,width=w-104)
        else:
            self.text(c,'Update could not finish' if self.mode=='update' else 'Installation could not finish',x+50,y+40,38,bold=True)
            self.text(c,m.get('error',''),x+52,y+110,23,color=(1,.8,.65),width=w-104)
            self.text(c,'The full log is saved at /tmp/opentivo-install.log. Check the internet connection, then select Back to try again.',x+52,y+210,22,color=(.73,.85,.92),width=w-104)
        buttons=self.modal_buttons();bx=x+w-50
        self.modal_hits=[]
        for i,label in reversed(list(enumerate(buttons))):
            bw=270 if len(label)>12 else 200;bx-=bw;focused=m.get('focus',0)==i
            self.rounded(c,bx,y+h-90,bw,56,18,(.91,.95,.96,1) if focused else (.12,.26,.35,.95),(.95,1,1,1) if focused else (.43,.59,.69,1))
            l=PangoCairo.create_layout(c);f=Pango.FontDescription('Helvetica Neue LT Pro');f.set_absolute_size(25*Pango.SCALE);l.set_font_description(f);l.set_text(label,-1);lw,lh=l.get_pixel_size()
            c.set_source_rgb(*((.015,.04,.05) if focused else (.96,.98,1)));c.move_to(bx+(bw-lw)/2,y+h-90+(56-lh)/2);PangoCairo.show_layout(c,l)
            self.modal_hits.append((i,bx,y+h-90,bw,56));bx-=24
    def modal_press(self,i):
        m=self.modal;label=self.modal_buttons()[i]
        if m['kind']=='confirm':
            self.modal=None
            if label in ('Erase and Install','Update MIPSdvr'):self.start_install()
        elif m['kind']=='mode':
            self.modal=None
            if label=='Update':self.mode='update';self.open_confirm()
            elif label=='Erase and Reinstall':self.mode='install';self.step=3;self.selected=0
        elif m['kind']=='error':self.modal=None;self.t0=None;self.failed=False;self.step=2 if self.mode=='update' else 4;self.selected=0
        elif m['kind']=='done':self.reboot()
    def modal_key(self,e):
        n=len(self.modal_buttons())
        if not n:return
        if e.keyval in (Gdk.KEY_Left,Gdk.KEY_Up):self.modal['focus']=max(0,self.modal.get('focus',0)-1)
        elif e.keyval in (Gdk.KEY_Right,Gdk.KEY_Down):self.modal['focus']=min(n-1,self.modal.get('focus',0)+1)
        elif e.keyval in (Gdk.KEY_Return,Gdk.KEY_KP_Enter):self.modal_press(self.modal.get('focus',0))
        elif e.keyval==Gdk.KEY_Escape and self.modal['kind']!='done':self.modal_press(0)
    def modal_click(self,x,y):
        for i,bx,by,bw,bh in getattr(self,'modal_hits',[]):
            if bx<=x<=bx+bw and by<=y<=by+bh:self.modal['focus']=i;self.modal_press(i);return
    def install_status(self):
        p=int(self.pct);up=self.mode=='update'
        if self.complete:return ('Update' if up else 'Installation')+' complete, 100%'
        if self.failed:return ('Update' if up else 'Installation')+f' stopped at {p}%'
        elapsed=time.monotonic()-self.t0;verb='Updating' if up else 'Installing'
        if self.pct<2 or elapsed<20:return f'{verb}... {p}% complete, estimating time remaining...'
        m=math.ceil(elapsed*(100-self.pct)/self.pct/60)
        return f'{verb}... {p}% complete, ~{m} minute{"s" if m!=1 else ""} remaining...'
    def draw_progress_bar(self,c):
        x,y,w,h=900,88,560,22;self.rounded(c,x,y,w,h,11,(.02,.1,.16,.95),(.36,.58,.7,1))
        fw=max(0,min(1,self.pct/100))*(w-6)
        if fw>=16:self.rounded(c,x+3,y+3,fw,h-6,8,(.98,.36,.2,1) if self.failed else (.16,.72,.88,1))
    def draw_logs(self,c):
        lines=list(self.logs);top,bottom,lh=172,930,21;n=(bottom-top)//lh;lines=lines[-n:]
        f=Pango.FontDescription('DejaVu Sans Mono');f.set_absolute_size(16*Pango.SCALE)
        fb=Pango.FontDescription('DejaVu Sans Mono Bold');fb.set_absolute_size(16*Pango.SCALE)
        for i,line in enumerate(lines):
            l=PangoCairo.create_layout(c);stage=line.startswith('==> ');l.set_font_description(fb if stage else f);l.set_text(line[:400],-1)
            l.set_width(int(1550*Pango.SCALE));l.set_ellipsize(Pango.EllipsizeMode.END)
            c.set_source_rgb(*((.57,.86,.98) if stage else (.55,.68,.76) if line.startswith('$ ') else (.86,.9,.92)));c.move_to(62,top+i*lh);PangoCairo.show_layout(c,l)
    def add_log(self,line):
        # Called from the install thread.
        for part in str(line).splitlines():
            self.logs.append(part)
            try:
                with open('/tmp/opentivo-install.log','a') as f:f.write(part+'\n')
            except OSError:pass
        self.schedule_redraw()
    def schedule_redraw(self):
        if not self.redraw_pending:
            self.redraw_pending=True
            def go():self.redraw_pending=False;self.canvas.queue_draw();return False
            GLib.timeout_add(100,go)
    def start_install(self):
        self.installing=True;self.failed=False;self.complete=False;self.pct=0.0;self.t0=time.monotonic();self.logs.clear()
        self.add_log(f"MIPSdvr {'update' if self.mode=='update' else 'installation'} started {datetime.datetime.now():%Y-%m-%d %H:%M:%S}")
        def tick():
            if self.installing:self.canvas.queue_draw()
            return self.installing
        GLib.timeout_add_seconds(1,tick)
        def progress(message,value):
            if value is not None:self.pct=max(self.pct,min(float(value),99.9))
            self.schedule_redraw()
        def work():
            try:
                self.run_install(progress)
                self.pct=100.0;self.complete=True;self.add_log('==> Update complete.' if self.mode=='update' else '==> Installation complete.')
                GLib.idle_add(self.finish_install)
            except Exception as e:
                import traceback
                err=str(e) or e.__class__.__name__;self.add_log('ERROR: '+err)
                try:
                    with open('/tmp/opentivo-install.log','a') as f:f.write(traceback.format_exc())
                except OSError:pass
                def fail():self.installing=False;self.failed=True;self.modal=dict(kind='error',focus=0,error=err);self.canvas.queue_draw();return False
                GLib.idle_add(fail)
        threading.Thread(target=work,daemon=True).start();self.canvas.queue_draw()
    def run_install(self,progress):
        if self.mode=='update':
            update(Path(__file__).parent,self.selected_disk,self.existing[self.selected_disk['path']],progress,self.add_log)
        else:install(Path(__file__).parent,self.selected_disk,self.region,self.zone,self.hostname(),progress,self.add_log,device_name=self.boxname)
    @staticmethod
    def live_usb():
        """Name of the disk holding the live medium (for example sdb), or None."""
        try:
            for line in open('/proc/mounts'):
                dev,mnt=line.split()[:2]
                if mnt=='/run/live/medium' and dev.startswith('/dev/'):
                    name=os.path.basename(os.path.realpath(dev));node=os.path.realpath('/sys/class/block/'+name)
                    return os.path.basename(os.path.dirname(node)) if os.path.exists(node+'/partition') else name
        except OSError:pass
        return None
    @staticmethod
    def usb_present(name):
        try:return int(open(f'/sys/block/{name}/size').read())>0
        except (OSError,ValueError):return False
    def finish_install(self):
        self.installing=False;usb=self.live_usb()
        self.modal=dict(kind='done',focus=0,usb=usb);self.canvas.queue_draw()
        if usb:
            def poll():
                if self.usb_present(usb):self.canvas.queue_draw();return True
                # The USB holds the live system, so reboot straight away:
                # nothing further is drawn or loaded from the removed drive.
                self.reboot();return False
            GLib.timeout_add(700,poll)
        return False
    def reboot(self):
        if self.preview:return False
        os.sync()
        import ctypes
        try:
            libc=ctypes.CDLL(None,use_errno=True)
            if libc.reboot(0x01234567)==0:return False
        except Exception:pass
        try:
            with open('/proc/sysrq-trigger','w') as f:f.write('b')
        except OSError:subprocess.Popen(['systemctl','reboot','--force'])
        return False

if __name__=='__main__':
    Installer();Gtk.main()
