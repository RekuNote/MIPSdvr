"""Native Linux evdev input for supported USB IR receivers, never host keyboards."""
import fcntl,hashlib,json,os,re,select,socket,stat,struct,threading,time
from pathlib import Path
from urllib.request import Request,urlopen
from input_bindings import read,learning,root
from flirc_support import Recorder,is_flirc
from tivo_remote import RemoteControl
EVENT=struct.Struct('@llHHi');GRAB=0x40044590
# Raw IR (LIRC mode2) for remotes no kernel decoder recognises, e.g. TiVo
# remotes through an eHome receiver (frames arrive slightly distorted).
LIRC_SET_REC_MODE=0x40046912;LIRC_MODE_MODE2=4
RAW_UNIT=888;RAW_GLITCH=300;RAW_GAP=20000;RAW_SETTLE=.15
# Screens and lamps can add a stray pulse every 8-10 ms. A space this long is
# never inside a button's code (NEC's longest is 4.5 ms), so it ends the code
# even when interference keeps the receiver from ever seeing RAW_GAP of quiet.
RAW_SPLIT=6000
RAW_REPEATS=.4  # seconds in which noisy repeats can belong to one press
MODIFIERS={29,42,54,56,97,100,125,126}
# IR hold handling (seconds): frames closer than RELEASE_GAP are one held button.
RELEASE_GAP=.25;REPEAT_DELAY=.6;REPEAT_INTERVAL=.2
REMOTE_IDLE=1.0  # seconds after the last IR press before the shared remote connection is released
DEFAULTS={103:'UP',108:'DOWN',105:'LEFT',106:'RIGHT',28:'SELECT',352:'SELECT',102:'TIVO',172:'TIVO',139:'TIVO',
          365:'GUIDE',377:'LIVETV',366:'NOWSHOWING',358:'INFO',158:'LEFT',207:'PLAY',164:'PAUSE',119:'PAUSE',
          128:'FPSTOP',166:'FPSTOP',208:'FORWARD',168:'REVERSE',163:'ADVANCE',165:'REPLAY',167:'RECORD',
          402:'CHANNELUP',403:'CHANNELDOWN',398:'RED',399:'GREEN',400:'YELLOW',401:'BLUE',355:'CLEAR'}
DEFAULTS.update({2+n:'NUM'+str(n+1) for n in range(9)});DEFAULTS[11]='NUM0'
DEFAULTS.update({512+n:'NUM'+str(n) for n in range(10)})
DEFAULTS.update({370:'SUBTITLE',388:'TEXT',409:'SLOW'})
DEFAULTS.update({115:'VOLUMEUP',114:'VOLUMEDOWN',113:'MUTE'})

# FLIRC stores remote-to-keyboard pairings in the receiver. Until an owner
# learns receiver-specific TiVo bindings, leave its keyboard interface with
# SDL so the normal shortcuts, text entry and keyboard bindings still work.
FLIRC_IDS={('20a0','0001'),('20a0','0006')}
FLIRC_DEFAULTS={**DEFAULTS,1:'LEFT',14:'LEFT',96:'SELECT',57:'PAUSE',
    20:'TIVO',50:'NOWSHOWING',34:'GUIDE',23:'INFO',38:'LIVETV',18:'ENTER',
    25:'PLAY',19:'RECORD',45:'FPSTOP',33:'FORWARD',47:'REVERSE',31:'REPLAY',49:'ADVANCE',
    22:'THUMBSUP',36:'THUMBSDOWN',30:'ACTION_A',48:'ACTION_B',46:'ACTION_C',32:'ACTION_D',
    104:'CHANNELUP',109:'CHANNELDOWN',59:'RED',60:'GREEN',61:'YELLOW',62:'BLUE',63:'CLEAR',64:'EXIT'}

# Built-in receiver of Mac mini, iMac and MacBook. Linux's hid-appleir turns
# only Apple Remote codes into keys: Menu, the ring (volume, forward, back),
# the centre button and Play/Pause. The receiver itself also reports the NEC
# codes of other remotes, which are read from its hidraw node (apple_nec).
APPLE_IR={('05ac',product) for product in ('8240','8241','8242','8243','1440')}
APPLE_DEFAULTS={139:'TIVO',115:'UP',114:'DOWN',159:'RIGHT',158:'LEFT',28:'SELECT',164:'PAUSE'}

def text(path):
    try:return path.read_text().strip()
    except OSError:return ''
def raw_fingerprint(durations):
    """Stable id for one raw frame: (pulse, microseconds) runs quantised to
    889 us. Repeats of one press give the same id; toggle-bit protocols give
    two ids per button (learned by pressing each button twice)."""
    merged=[]
    for pulse,us in durations:
        if us<RAW_GLITCH:
            if merged:merged[-1][1]+=us
            continue
        if merged and merged[-1][0]==pulse:merged[-1][1]+=us
        else:merged.append([pulse,us])
    while merged and not merged[0][0]:merged.pop(0)
    while merged and not merged[-1][0]:merged.pop()
    if len(merged)<6:return None
    signature=''.join(('P' if pulse else 'S')+str(max(1,round(us/RAW_UNIT))) for pulse,us in merged)
    return 'raw:'+hashlib.sha1(signature.encode()).hexdigest()[:16]
def lit(durations):
    """[start,end] of every pulse in one frame, in microseconds."""
    spans=[];at=0
    for pulse,us in durations:
        if pulse:spans.append((at,at+us))
        at+=us
    return spans
def without_noise(first,second,known):
    """Readings (fingerprint, rc5) of one button seen in two noisy repeats.

    Interference only adds light, and lands elsewhere in each repeat of a held
    button. So line the repeats up and keep what is lit in both. Unbound RC5
    codes are returned too: the caller accepts a button only when a single
    reading is left, and only an existing binding can act."""
    readings=set();one,two=lit(first),lit(second)
    if not known or not all(4<=len(spans)<=40 for spans in (one,two)):return readings
    # A stray pulse can precede the code, so try the first few starts; equal
    # ends align a code whose first pulse was stretched towards the front.
    shifts={a[0]-b[0] for a in one[:4] for b in two[:4]}|{a[1]-b[1] for a in one[:4] for b in two[:4]}
    for shift in shifts:
        both=[];i=j=0
        while i<len(one) and j<len(two):
            start=max(one[i][0],two[j][0]+shift);end=min(one[i][1],two[j][1]+shift)
            if end-start>=RAW_GLITCH:both.append((start,end))
            if one[i][1]<two[j][1]+shift:i+=1
            else:j+=1
        if len(both)<4:continue
        frame=[]
        for at,(start,end) in enumerate(both):
            if at:frame.append((False,start-both[at-1][1]))
            frame.append((True,end-start))
        fingerprint=raw_fingerprint(frame)
        rc5=rc5_frame([(pulse,max(1,round(us/RAW_UNIT))*889) for pulse,us in frame])
        if rc5 or fingerprint in known:readings.add((fingerprint,rc5))
    return readings
def rc5_frame(durations):
    """Strict 14-bit RC5 frame -> (Linux scancode, toggle), else None.

    A receiver can miss the kernel decode on one toggle variant. Decode only
    complete Manchester frames, using the 889us half-bit clock and the same
    address/command layout as Linux rc-core. Long leaders, gaps, noise and
    RC5x/RC6/NEC frames fail closed. The final space half is part of the gap
    and is therefore absent from a LIRC frame ending at its last pulse.
    Protocol layout: Linux v6.12 drivers/media/rc/ir-rc5-decoder.c.
    """
    if not durations or not durations[0][0] or not durations[-1][0]:return None
    halves=[];previous=None
    for pulse,duration in durations:
        if pulse==previous:return None
        units=round(duration/889)
        if units not in (1,2) or abs(duration-units*889)>889*.25:return None
        halves.extend([bool(pulse)]*units);previous=pulse
        if len(halves)>27:return None
    if len(halves)==26:halves.append(False)
    if len(halves)!=27 or not halves[0]:return None
    data=0
    for at in range(1,27,2):
        first,second=halves[at:at+2]
        if first==second:return None
        data=(data<<1)|int(not first)
    command=(data&63)|(0 if data&4096 else 64)
    return (((data>>6)&31)<<8)|command,(data>>11)&1
def rc5_clipped_frame(durations):
    """Recover one observed eHome pulse/space loss, never a general fuzzy decode.

    A short interior pulse followed by a one-half-bit space can lose part of
    that pulse and one space half. Every other edge must still form a complete
    strict RC5 frame. Dispatch additionally requires two matching frames and
    an existing learned scancode; learning never accepts repaired input.
    """
    if rc5_frame(durations) is not None:return None
    clipped=[at for at,(pulse,us) in enumerate(durations)
             if pulse and RAW_GLITCH<=us<889*.75]
    if len(clipped)!=1:return None
    at=clipped[0]
    if at==0 or at+2>=len(durations):return None
    pulse,space=durations[at+1]
    if pulse or abs(space-889)>889*.25:return None
    repaired=list(durations)
    repaired[at]=(True,889);repaired[at+1]=(False,space+889)
    return rc5_frame(repaired)
def same_button(held,fingerprint):
    """Hold identity match; 'scan:S' equals any 'rc5:S:T' (one learned scan)."""
    if held==fingerprint:return True
    pair={held.split(':')[0],fingerprint.split(':')[0]}
    if pair!={'scan','rc5'}:return False
    return held.split(':')[1]==fingerprint.split(':')[1]
def hidraw_node(sysfs):
    """The raw HID node beside an input device of the same receiver."""
    for entry in sorted((Path(sysfs).parent.parent/'hidraw').glob('hidraw*')):return '/dev/'+entry.name
    return None
def apple_nec(report):
    """Binding code of another remote's button, from one receiver report.

    A report is its ID (24-26 hex), two address bytes, the command and the
    inverted command. Apple's own remotes (87 EE, low battery 87 E0) already
    arrive as keys. The inverted byte rejects damaged codes.
    """
    if len(report)!=5 or report[0] not in (0x24,0x25,0x26) or report[1]==0x87 and report[2] in (0xee,0xe0):return None
    if report[3]^report[4]!=0xff:return None
    return 'nec:'+report[1:4].hex()
def lirc_node(sysfs):
    match=re.search(r'(.*/rc/rc\d+)(/|$)',sysfs)
    if not match:return None
    for entry in sorted(Path(match[1]).glob('lirc*')):return '/dev/'+entry.name
    return None
def every_decoder(listing):
    """Enable every IR decoder a receiver offers, e.g. NEC for TiVo remotes.

    Linux 6.12 rejects the bare word "all" with EINVAL, which left only the
    receiver's default (RC-6) decoding during binding. "+name" adds each
    listed protocol; lirc is the raw interface, not a decoder.
    """
    names=[name.strip('[]') for name in listing.split()]
    return ' '.join('+'+name for name in names if name and name!='lirc')
def receivers(base=Path('/sys/class/input')):
    rows=[]
    for event in base.glob('event[0-9]*'):
        device=event/'device';name=text(device/'name');vendor=text(device/'id/vendor');product=text(device/'id/product')
        resolved=str(device.resolve());is_rc=bool(re.search(r'/rc/rc\d+/',resolved))
        # Native HID receivers need not put their brand in the input name.
        # 0766:0204 is Linux hid-topseed's Cyberlink remote; its unrelated
        # RF keyboard/combo devices are deliberately not included here.
        ids=(vendor.lower(),product.lower())
        flirc=is_flirc(name,vendor,product) or ids in FLIRC_IDS
        hid=flirc or ids in {('05a4','9881'),('0766','0204')}|APPLE_IR
        if not is_rc and not hid:continue
        keyboard=False
        if flirc:
            try:
                words=text(device/'capabilities/key').split()
                keys=sum(int(word,16)<<(at*struct.calcsize('@L')*8) for at,word in enumerate(reversed(words))) if words else None
            except ValueError:keys=None
            # The consumer-control interface has media keys, but no KEY_A.
            # A mouse-only interface is not an IR key source.
            mouse_buttons=((1<<16)-1)<<272
            if keys and not keys&~mouse_buttons:continue
            keyboard=bool(keys&(1<<30)) if keys is not None else 'consumer' not in name.casefold()
        legacy=(vendor+':'+product+':'+name).strip(':')[:100]
        identity=vendor+':'+product+':FLIRC' if flirc else legacy
        physical=next((str(parent) for parent in Path(resolved).parents if (parent/'idVendor').is_file()),identity)
        rows.append(dict(id=identity,legacy_id=legacy,name=name or 'USB IR receiver',path='/dev/input/'+event.name,
                         kind='rc' if is_rc else 'hid',sysfs=str(device.resolve()),
                         apple=ids in APPLE_IR,flirc=flirc,flirc_device=physical,keyboard_passthrough=keyboard,
                         defaults=FLIRC_DEFAULTS if flirc else APPLE_DEFAULTS if ids in APPLE_IR else DEFAULTS))
    return rows

def capture_receiver(row,profiles,state):
    if not row.get('flirc'):return True
    if state and state.get('kind')=='keyboard':return False
    if state and state.get('kind')=='ir':return True
    return not row.get('keyboard_passthrough') or bool(profiles.get(row['id']) or profiles.get(row.get('legacy_id')))

class InputLoop(threading.Thread):
    def __init__(self,account):
        super().__init__(name='Native USB IR input',daemon=True);self.account=account;self.devices={};self.remote=RemoteControl(31340,timeout=.2)
        self.last_scan=0;self.last_send=0;self.protocols=set();self.profile={};self.profile_at=0;self.holds={};self.last_press=0
        self.flirc=Recorder(self.send_learning)
        self.apple={};self.lirc={};self.raw_pending=[];self.last_decoded={};self.clipped_frames={};self.raw_whole={};self.raw_noisy={}
    def focused(self):
        marker=root()/'viewer-input-active'
        try:return time.time()-marker.stat().st_mtime<1.5 and marker.read_text().strip()=='1'
        except OSError:return False
    def discard(self,path):
        values=self.devices.pop(path,None)
        if values is None:return
        fd,row=values[:2]
        try:fcntl.ioctl(fd,GRAB,0)
        except OSError:pass
        try:os.close(fd)
        except OSError:pass
        if row.get('kind')=='rc':self.protocols.clear()
        self.clipped_frames.pop(path,None)
        for raw in (self.lirc.pop(path,None),self.apple.pop(path,None)):
            if not raw:continue
            try:os.close(raw[0])
            except OSError:pass
    def open_apple(self,path,row):
        node=hidraw_node(row.get('sysfs',''))
        if not node:return
        try:self.apple[path]=(os.open(node,os.O_RDONLY|os.O_NONBLOCK),row)
        except OSError:pass
    def read_apple(self,values):
        # One read returns one report.
        for _ in range(16):
            try:report=os.read(values[0],64)
            except OSError:return
            if not report:return
            code=apple_nec(report)
            if code:self.key(values[1],set(),None,0,1,code)
    def open_raw(self,path,row):
        node=lirc_node(row.get('sysfs',''))
        if not node:return
        fd=None
        try:
            fd=os.open(node,os.O_RDONLY|os.O_NONBLOCK)
            fcntl.ioctl(fd,LIRC_SET_REC_MODE,struct.pack('I',LIRC_MODE_MODE2))
            self.lirc[path]=[fd,row,[],0.0]
        except OSError:
            if fd is not None:
                try:os.close(fd)
                except OSError:pass
    def read_raw(self,values,now):
        fd,row,frame=values[0],values[1],values[2]
        try:data=os.read(fd,4*512)
        except OSError:return
        # Bindings learned before RAW_SPLIT may span a 6-20 ms internal space.
        whole=self.raw_whole.setdefault(row['path'],[])
        for (value,) in struct.iter_unpack('I',data[:len(data)//4*4]):
            kind,duration=value>>24,value&0xffffff
            if kind==1 or kind==0 and whole and duration<RAW_GAP:
                whole.append((kind==1,duration));del whole[:-400]
            elif kind in (0,3) and whole:
                if any(not pulse and us>=RAW_SPLIT for pulse,us in whole) and not learning():
                    legacy=raw_fingerprint(whole)
                    if legacy in (self.profile.get(row['id']) or {}):
                        self.raw_pending.append((now,values[3],row,legacy,None,None))
                whole.clear()
            if kind==1:
                if not frame:values[3]=now
                frame.append((True,duration))
            elif kind==0 and frame and duration<RAW_SPLIT:frame.append((False,duration))
            elif kind in (0,3) and frame:
                known=self.profile.get(row['id']) or {}
                fingerprint=raw_fingerprint(frame);rc5=rc5_frame(frame)
                clipped=rc5_clipped_frame(frame) if rc5 is None else None
                if (fingerprint and fingerprint not in known and rc5 is None and clipped is None
                        and not learning()):
                    earlier=[old for old in self.raw_noisy.get(row['path'],[]) if now-old[0]<RAW_REPEATS]
                    for _,old in reversed(earlier):
                        readings=without_noise(old,frame,known)
                        if len(readings)==1:fingerprint,rc5=next(iter(readings));break
                    self.raw_noisy[row['path']]=earlier[-3:]+[(now,list(frame))]
                frame.clear()
                if fingerprint:self.raw_pending.append((now,values[3],row,fingerprint,rc5,clipped))
    def flush_raw(self,now):
        keep=[]
        for item in self.raw_pending:
            seen,started,row,fingerprint=item[:4]
            rc5=item[4] if len(item)>4 else None
            if now-seen<RAW_SETTLE:keep.append(item);continue
            # Suppress only a handled decoded event from this frame. A decoder
            # may report an unbound scan (or an old key's release) while the
            # learned raw frame is the only usable input. Later unrelated
            # decoded presses must not swallow a pending raw press either.
            if any(started-.05<=decoded<=seen+.05
                   for decoded in self.last_decoded.get(row['path'],())):
                self.clipped_frames.pop(row['path'],None);continue
            profile=self.profile.get(row['id']) or self.profile.get(row.get('legacy_id')) or {}
            clipped=item[5] if len(item)>5 else None
            if fingerprint not in profile and rc5 is None and clipped and not learning():
                scan,toggle=clipped
                if 'scan:'+str(scan) in profile:
                    identity=(fingerprint,scan,toggle)
                    previous=self.clipped_frames.get(row['path'])
                    count=(previous[2]+1 if previous and previous[0]==identity
                           and .04<=seen-previous[1]<=RELEASE_GAP else 1)
                    self.clipped_frames[row['path']]=(identity,seen,min(count,2))
                    if count>=2:self.key(row,set(),scan,0,1,'rc5:'+str(scan)+':'+str(toggle))
                    continue
            self.clipped_frames.pop(row['path'],None)
            if fingerprint not in profile and rc5 and ('scan:'+str(rc5[0]) in profile or learning()):
                # While learning, save the decoded code (key() stores 'scan:S'),
                # not this one waveform: a button saved only as a raw pattern
                # stopped matching as soon as its signal arrived cleanly.
                # Otherwise reuse only an already learned scancode. Existing raw bindings
                # remain authoritative; no standard remote layout is invented.
                scan,toggle=rc5
                self.key(row,set(),scan,0,1,'rc5:'+str(scan)+':'+str(toggle))
            else:self.key(row,set(),None,0,1,fingerprint)
        self.raw_pending=keep
    def decoded(self,path,now):
        history=self.last_decoded.setdefault(path,[])
        history[:]=[seen for seen in history[-31:] if now-seen<1]
        history.append(now)
    def refresh(self):
        self.profile=read().get('ir',{});self.profile_at=time.monotonic();state=learning()
        active=self.focused()
        current={row['path']:row for row in receivers() if capture_receiver(row,self.profile,state)} if active else {}
        for path,values in list(self.devices.items()):
            fd,row,held,scan=values[:4]
            if path not in current:
                self.discard(path)
        for path,row in current.items():
            if path in self.devices:continue
            fd=None
            try:
                fd=os.open(path,os.O_RDONLY|os.O_NONBLOCK);fcntl.ioctl(fd,GRAB,1)
                self.devices[path]=[fd,row,set(),None,False,False]
                if row['kind']=='rc':self.protocols.clear();self.open_raw(path,row)
                elif row.get('apple'):self.open_apple(path,row)
            except OSError:
                if fd is not None:
                    try:os.close(fd)
                    except OSError:pass
        learned=any(self.profile.get(row['id']) for row in current.values())
        if learned or state and state.get('kind')=='ir':
            for protocol in Path('/sys/class/rc').glob('rc*/protocols'):
                if str(protocol) not in self.protocols:
                    try:protocol.write_text(every_decoder(protocol.read_text()));self.protocols.add(str(protocol))
                    except OSError:pass
    def send_learning(self,state,row,code):
        payload=json.dumps(dict(nonce=state['nonce'],kind='ir',receiver=row['id'],code=code)).encode()
        request=Request('http://127.0.0.1:11408/control/host/bind-input',data=payload,method='POST',headers={'Content-Type':'application/json'})
        try:
            with urlopen(request,timeout=1) as response:response.read()
        except OSError:pass
    def hold_state(self,path,fingerprint,now):
        """'press', 'repeat' or None for one received frame/key event.

        Many remotes resend the whole code every ~40-110 ms while a button is
        down, and the kernel adds autorepeats; counting each one made a short
        tap move several items. A continuous stream of one code (gaps under
        RELEASE_GAP) is one held button: it presses once, then repeats only
        after REPEAT_DELAY, at most every REPEAT_INTERVAL.
        """
        hold=self.holds.get(path)
        if hold and same_button(hold[0],fingerprint) and now-hold[2]<RELEASE_GAP:
            # A kernel-decoded hold (scan:S) can continue as raw RC5 repeats
            # (rc5:S:T, strict or recovered) and vice versa; one physical
            # press must not send twice. Keep the toggle-specific identity so
            # a later opposite-toggle frame is still a new press.
            if fingerprint.startswith('rc5:'):hold[0]=fingerprint
            hold[2]=now
            if now-hold[1]>=REPEAT_DELAY and now-hold[3]>=REPEAT_INTERVAL:
                hold[3]=now;return 'repeat'
            return None
        self.holds[path]=[fingerprint,now,now,now]
        return 'press'
    def key(self,row,held,scan,code,value,fingerprint=None):
        if code in MODIFIERS:
            if value:held.add(code)
            else:held.discard(code)
            return False
        if not value:
            # Unlike raw IR, HID has a real release event. Two quick taps
            # must remain two presses rather than becoming one held button.
            if row.get('flirc'):self.holds.pop(row['path'],None)
            return False
        if fingerprint is None:
            fingerprint='scan:'+str(scan) if row['kind']=='rc' and scan is not None else 'key:'+'+'.join(map(str,sorted(held|{code})))
        state=learning();now=time.monotonic()
        is_learning=state and state.get('kind')=='ir'
        if is_learning and state.get('program_flirc') and state['program_flirc']!=row['id']:
            return False
        profile=self.profile.get(row['id']) or self.profile.get(row.get('legacy_id')) or {}
        button=profile.get(fingerprint)
        if fingerprint.startswith('rc5:') and row['kind']=='rc' and scan is not None:
            button=button or profile.get('scan:'+str(scan))
            if is_learning:fingerprint='scan:'+str(scan)
        button=button or row.get('defaults',DEFAULTS).get(code)
        # Unknown decoder output is not a press and must not replace the hold
        # state of a learned raw button, or suppress its fallback below.
        if not is_learning and not button:return False
        action=self.hold_state(row['path'],fingerprint,now)
        if is_learning:
            if action=='press':self.send_learning(state,row,fingerprint)
            return True
        if action:
            try:self.remote.press(button);self.last_press=time.monotonic()
            except (OSError,ValueError):pass
        return True
    def run(self):
        while True:
            now=time.monotonic()
            # The firmware's network remote (TvPvrTcpRemoteControlActivity)
            # serves one client at a time. Holding it idle refused the Desktop
            # app's Play on TiVo/remote, so release it once presses stop.
            if self.remote.connection and now-self.last_press>REMOTE_IDLE:self.remote.close()
            if now-self.last_scan>1:
                self.last_scan=now
                try:self.refresh()
                except OSError:pass
            self.flirc.update(learning(),[values[1] for values in self.devices.values()])
            by_fd={values[0]:values for values in self.devices.values()}
            raw_fd={values[0]:values for values in self.lirc.values()}
            apple_fd={values[0]:values for values in self.apple.values()}
            if not by_fd:time.sleep(.2);continue
            try:ready,_,_=select.select([*by_fd,*raw_fd,*apple_fd],[],[],.05)
            except OSError:continue
            now=time.monotonic()
            for fd in ready:
                if fd in raw_fd:self.read_raw(raw_fd[fd],now);continue
                if fd in apple_fd:self.read_apple(apple_fd[fd]);continue
                values=by_fd[fd];_,row,held,scan=values[:4]
                try:raw=os.read(fd,EVENT.size*64)
                except OSError:
                    self.discard(row['path']);continue
                if not raw:
                    self.discard(row['path']);continue
                for at in range(0,len(raw)-EVENT.size+1,EVENT.size):
                    _,_,kind,code,value=EVENT.unpack_from(raw,at)
                    if kind==4 and code==4:values[3]=value;values[4]=True;values[5]=False
                    elif kind==1:
                        values[5]=True
                        if self.key(row,held,values[3],code,value):self.decoded(row['path'],now)
                    elif kind==0:
                        if values[4] and not values[5] and self.key(row,held,values[3],0,1):
                            self.decoded(row['path'],now)
                        values[4]=values[5]=False
            self.flush_raw(time.monotonic())
