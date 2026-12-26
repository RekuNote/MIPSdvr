"""Host settings using the firmware's native settings and Wi-Fi list screens."""
import json,secrets,subprocess,threading,time
from pathlib import Path
from debian_config import read_settings,save_settings
from jellyfin_server_menu import ServerMenu
from input_bindings import root as input_root,read as read_bindings,save as save_bindings
from tivo_remote import KEYS

BUTTONS=[('TiVo','TIVO'),('Live TV','LIVETV'),('Guide','GUIDE'),('Info','INFO'),
 ('Up','UP'),('Down','DOWN'),('Left / Back','LEFT'),('Right','RIGHT'),('Select','SELECT'),
 ('My Shows','NOWSHOWING'),('Thumbs Up','THUMBSUP'),('Thumbs Down','THUMBSDOWN'),
 ('Channel Up','CHANNELUP'),('Channel Down','CHANNELDOWN'),('Play','PLAY'),('Pause','PAUSE'),
 ('Volume Up','VOLUMEUP'),('Volume Down','VOLUMEDOWN'),('Mute','MUTE'),
 ('Fast Forward','FORWARD'),('Rewind','REVERSE'),('Replay','REPLAY'),('Advance','ADVANCE'),
 ('Slow Motion','SLOW'),('Zoom','ZOOM'),('Stop','FPSTOP'),('Record','RECORD'),('Clear','CLEAR'),('Enter','ENTER')]
BUTTONS += [('Number '+str(i),'NUM'+str(i)) for i in range(10)]
BUTTONS += [(label,code) for label,code in [('A','ACTION_A'),('B','ACTION_B'),('C','ACTION_C'),('D','ACTION_D'),
 ('Exit','EXIT')]]


def discovery_preferences():
    config=read_settings()
    return tuple(config.getboolean('discovery',key,fallback=True) for key in ('recordings','movies','series'))


class HostMenu(ServerMenu):
    def __init__(self,data,firmware,restart):
        super().__init__(data,firmware,restart);self.learning_kind=None;self.step=0;self.draft={};self.nonce='';self.receiver=None;self.raw_first=None
        self.drives=None;self.problem='';self.jobs=set();self.led_status=None;self.receiver_status=None
        self.native_pages=False;self.page_title='';self.page_rows=[];self.page_back=None
        self.program_flirc=None;self.flirc_erase=False
    def write(self,title,rows):
        if not self.native_pages:return super().write(title,rows)
        self.preview_heading(True,'Settings')
        self.page_title,self.page_rows=title,list(rows)
        self.page_back=next((action for text,action in self.page_rows
                             if text.lower().startswith(('back','cancel'))),None)
        self.native_mode='wifi'
    def act(self,index):
        with self.lock:
            if not 0<=index<len(self.actions):return False
            # The first page remains the original Recording-menu entry.
            # Its existing native action arms the list before opening it;
            # later subpages refresh that same native list in place.
            self.native_pages=True
            return super().act(index)
    def reopen(self,target='atlas_settings:TvSettingsSettingsMenu',allow_current=False,keys=('SELECT',),action='open-settings-submenu'):
        # These pages sit under Remote & Devices, so Settings keeps its focus
        # there. The inherited Select works only with focus on the MIPSdvr
        # entry. Use the explicit event for the first page; later pages use
        # the already-open native list through write/native_action.
        super().reopen(target,allow_current,keys,action)
    def root_for(self,kind):
        {'discovery':self.discovery,'lights':self.lights,'storage':self.storage,'remote':self.remote,'audio':self.audio}[kind]()
    def change_discovery(self,key):
        config=read_settings()
        if not config.has_section('discovery'):config.add_section('discovery')
        config.set('discovery',key,'false' if config.getboolean('discovery',key,fallback=True) else 'true')
        save_settings(config);self.discovery()
        from jellyfin_discovery import notify
        notify({'cacheKey':'settings-'+str(time.time_ns())})
    def discovery(self):
        values=discovery_preferences();labels=('My Shows','On Demand Movies','On Demand TV Shows')
        self.write('Customize Discovery Bar',[(label+': '+('On' if enabled else 'Off'),lambda key=key:self.change_discovery(key))
            for key,label,enabled in zip(('recordings','movies','series'),labels,values)]+[('Back to Settings',self.main)])
    def job(self,key,action):
        if key in self.jobs:return
        self.jobs.add(key)
        def work():
            try:action()
            except (OSError,ValueError) as error:self.problem=str(error)[:100]
            finally:self.jobs.discard(key)
        threading.Thread(target=work,daemon=True,name='Host setting '+key).start()
    def lights(self):
        from host_hardware import system_leds,request
        if not system_leds():
            self.write('Lights on This Device',[('No controllable system light is available.',lambda:None),('Back to Settings',self.main)]);return
        if self.led_status is None:
            self.job('lights',lambda:setattr(self,'led_status',request('leds')))
            self.write('Lights on This Device',[('Check system light status',self.lights),('Back to Settings',self.main)]);return
        state=self.led_status['enabled']
        def change():
            self.led_status=request('leds',enabled=not state);self.lights()
        self.write('Lights on This Device',[('System Lights: '+('On' if state else 'Off'),change),('Back to Settings',self.main)])
    def storage(self):
        if self.drives is None:
            def scan():
                from host_hardware import request
                self.drives=request('storage')
            self.job('storage',scan)
            self.write('External Storage',[('Check connected USB storage',self.storage),('Back to Settings',self.main)]);return
        rows=[]
        for drive in self.drives['drives'][:6]:
            text=drive['label']+' - '+str(round(drive['size']/1e9))+' GB'
            if drive['uuid']==self.drives['selected']:text+=' (in use)'
            rows.append((text,lambda drive=drive:self.confirm_storage(drive)))
        if not rows:rows.append(('No eligible USB storage is connected.',lambda:None))
        if self.problem:rows.append((self.problem,lambda:None))
        rows += [('Use Internal Storage',lambda:self.use_storage(None)),('Refresh USB Storage',self.refresh_storage),('Back to Settings',self.main)]
        self.write('External Storage',rows[:10])
    def refresh_storage(self):self.drives=None;self.storage()
    def confirm_storage(self,drive):
        self.write('Use '+drive['label']+'?',[
          ('Use for New My Shows Downloads',lambda:self.use_storage(drive['uuid'])),
          ('Existing files will be kept.',lambda:None),('Cancel',self.storage)])
    def use_storage(self,identity):
        from host_hardware import request
        request('use-storage',uuid=identity);self.drives=request('storage');self.storage()
    def audio(self):
        import audio_output_policy as policy
        self.problem=''
        try:outputs,current=policy.outputs()
        except (policy.AudioError,OSError,ValueError,subprocess.SubprocessError):outputs,current=[],None
        chosen=policy.preference()
        rows=[('Automatic (TV when connected)'+(' (selected)' if not chosen else ''),lambda:self.use_audio(None))]
        for output in outputs[:7]:
            mark=' (selected)' if chosen and policy.same(chosen,output) else ' (in use)' if not chosen and policy.same(current,output) else ''
            rows.append((output['label'][:48]+mark,lambda output=output:self.use_audio(output)))
        if not outputs:rows.append(('No audio outputs were found.',lambda:None))
        self.write('Audio Output',rows+[('Back to Settings',self.main)])
    def use_audio(self,output):
        import audio_output_policy as policy
        policy.choose(output)
        try:policy.Policy().reconcile()
        except (policy.AudioError,OSError,ValueError,subprocess.SubprocessError):pass  # the watcher retries
        self.audio()
    def remote(self):
        self.write('Remote Control Setup',[('Keyboard Binding Setup',lambda:self.begin('keyboard')),
             ('IR Remote Setup',self.ir_setup),('Multi-Room Access',self.rooms),('Back to Settings',self.main)])
    def rooms(self,page=0):
        """Boxes that asked to browse My Shows here; Select changes the answer."""
        from multiroom import local
        try:guests=local()['guests']
        except (OSError,ValueError,KeyError):
            self.write('Multi-Room Access',[('Not available. Select to check again',self.rooms),('Back',self.remote)]);return
        labels={'allowed':'Allowed','declined':'Not allowed','pending':'Waiting for your answer'}
        rows=[(row['name']+': '+labels[row['status']],lambda row=row:self.room(row)) for row in guests[page*5:page*5+5]]
        if not guests:rows=[('No other box has asked yet',self.rooms)]
        if len(guests)>page*5+5:rows.append(('More',lambda:self.rooms(page+1)))
        self.write('Multi-Room Access',rows+[('Back',self.remote)])
    def room(self,row):
        def decide(status):
            from multiroom import local
            try:local('/decide',{'key':row['key'],'status':status})
            except (OSError,ValueError):pass
            self.rooms()
        self.write(row['name'],[('Allow to see My Shows',lambda:decide('allowed')),("Don't allow",lambda:decide('declined')),
                                # The cursor stays on the third row, so keep that one harmless.
                                ('Back',self.rooms),('Remove from this list',lambda:decide(None))])
    def ir_setup(self):
        if self.receiver_status is None:
            # Listing receivers is immediate; ask for a manual check only if
            # the hardware service does not answer.
            try:
                from host_hardware import request
                self.receiver_status=request('receivers')
            except (OSError,ValueError):pass
        if self.receiver_status is None:
            def scan():
                from host_hardware import request
                self.receiver_status=request('receivers')
            self.job('receivers',scan)
            self.write('IR Remote Setup',[('Check connected IR receivers',self.ir_setup),('Back',self.remote)]);return
        if not self.receiver_status:
            self.write('IR Remote Setup',[('Connect a supported USB IR receiver.',lambda:None),
              ('Check Again',self.rescan_receivers),('Back',self.remote)]);return
        rows=[('Set Up IR Remote',lambda:self.begin('ir'))]
        flirc=next((row for row in self.receiver_status if row.get('flirc')),None)
        if flirc:rows.append(('Set Up FLIRC Remote',lambda:self.flirc_setup(flirc)))
        rows.extend([(self.receiver_status[0]['name'][:64],lambda:None),('Back',self.remote)])
        self.write('IR Remote Setup',rows)
    def rescan_receivers(self):self.receiver_status=None;self.ir_setup()
    def flirc_setup(self,row):
        def prepare():
            from host_hardware import request
            request('flirc-prepare')
            with self.lock:
                if self.page_title=='FLIRC Remote Setup':
                    self.begin('ir')
                    self.program_flirc=row['id']
        self.problem=''
        self.write('FLIRC Remote Setup',[('Preparing FLIRC button recording...',lambda:None),
            ('Check Again',lambda:self.flirc_setup(row)),('Back',self.ir_setup)])
        self.job('flirc-prepare',prepare)

    def begin(self,kind):
        self.program_flirc=None;self.flirc_erase=False
        self.learning_kind=kind;self.step=0;self.draft={};self.receiver=None;self.problem='';self.raw_first=None;self.nonce=secrets.token_hex(16)
        self.native_mode='wifi';self.preview_heading(True,'Button')
    def clear_learning(self):
        (input_root()/'input-learning.json').unlink(missing_ok=True)
    def finish(self,save):
        kind=self.learning_kind;self.clear_learning();self.learning_kind=None
        if save:
            # Keyboard and IR bindings are kept side by side: finishing one
            # setup replaces only that kind (and only that IR receiver). If
            # the saved file exists but cannot be read, do not overwrite it.
            try:current=read_bindings(strict=True)
            except (OSError,ValueError):
                print('OPENTE3_INPUT_BINDINGS_UNREADABLE kind='+str(kind),flush=True)
            else:
                if kind=='keyboard':current['keyboard']=self.draft
                elif self.receiver:
                    if self.program_flirc:current.setdefault('ir',{}).setdefault(self.receiver,{}).update(self.draft)
                    else:current.setdefault('ir',{})[self.receiver]=self.draft
                save_bindings(current)
        self.native_pages=True;self.remote()
    def native_snapshot(self):
        if self.native_mode=='close':return self.native_revision,'close','Remote Control Setup',[]
        if not self.learning_kind:
            if not self.native_pages or self.native_mode!='wifi':return super().native_snapshot()
            rows=[dict(id=str(index),text=text,checked=False,kind='action' if action else 'status',action=action)
                  for index,(text,action) in enumerate(self.page_rows)]
            if self.page_title=='FLIRC Remote Setup' and self.problem:
                rows.insert(1,dict(id='problem',text=self.problem,checked=False,kind='status'))
            signature=('host-pages',self.page_title,tuple(row['text'] for row in rows))
            if signature!=self.native_signature:self.native_revision+=1;self.native_signature=signature
            self.native_rows=rows
            return self.native_revision,'wifi',self.page_title,rows
        label,button=BUTTONS[self.step]
        state=dict(kind=self.learning_kind,nonce=self.nonce,button=button,expires=time.monotonic()+2)
        if self.program_flirc:
            state.update(program_flirc=self.program_flirc,flirc_index=self.step,flirc_erase=self.flirc_erase)
        path=input_root()/'input-learning.json';temporary=path.with_suffix('.new')
        temporary.write_text(json.dumps(state));temporary.chmod(0o600);temporary.replace(path)
        title=('Keyboard' if self.learning_kind=='keyboard' else 'IR Remote')+' Binding '+str(self.step+1)+' of '+str(len(BUTTONS))
        rows=[dict(id='prompt',text='Press '+label+' button',checked=False,kind='status'),
              dict(id='skip',text='Skip this button (F10)',checked=False,kind='skip'),
              dict(id='cancel',text='Cancel setup (F11)',checked=False,kind='cancel')]
        if self.program_flirc:
            from flirc_support import status
            problem=status(state)
            rows.insert(1,dict(id='saved',text='FLIRC saves each recorded button immediately.',checked=False,kind='status'))
            if problem:rows.insert(1,dict(id='flirc-status',text=problem,checked=False,kind='status'))
            rows.append(dict(id='flirc-erase',text='Erase and relearn this FLIRC button',checked=False,kind='flirc-erase'))
        if self.problem:rows.insert(1,dict(id='problem',text=self.problem,checked=False,kind='status'))
        signature=(title,tuple(r['text'] for r in rows))
        if signature!=self.native_signature:self.native_revision+=1;self.native_signature=signature
        self.native_rows=rows
        return self.native_revision,'wifi',title,rows
    def native_action(self,mode,revision,index,action):
        if self.native_mode=='close':return 'stay'
        if self.learning_kind:
            if mode!=2 or revision!=self.native_revision:return 'stay'
            if action=='back':self.finish(False);return 'stay'
            if action=='select' and 0<=index<len(self.native_rows):
                kind=self.native_rows[index]['kind']
                if kind=='cancel':self.finish(False);return 'stay'
                if kind=='skip':self.advance()
                if kind=='flirc-erase' and self.program_flirc:
                    self.flirc_erase=True;self.nonce=secrets.token_hex(16)
            return 'stay'
        if self.native_pages and self.native_mode=='wifi':
            if mode!=2:return 'stay'
            if action=='back':
                if self.page_back:self.page_back()
            elif action=='select' and revision==self.native_revision and 0<=index<len(self.native_rows):
                callback=self.native_rows[index].get('action')
                if callback:callback()
            return 'stay' if self.native_mode=='wifi' else 'back'
        return super().native_action(mode,revision,index,action)
    def advance(self):
        self.flirc_erase=False
        self.raw_first=None
        self.problem='';self.step+=1;self.nonce=secrets.token_hex(16)
        if self.step>=len(BUTTONS):self.finish(True)
    def bind(self,value):
        if not self.learning_kind or value.get('nonce')!=self.nonce or value.get('kind')!=self.learning_kind:return False
        action=value.get('action','bind')
        if action=='cancel':self.finish(False);return True
        if action=='skip':self.advance();return True
        code=str(value.get('code',''))
        if not code or len(code)>120:return False
        if self.learning_kind=='keyboard':
            if not code.lstrip('-').isdigit() or not -2**31<=int(code)<2**31:return False
        else:
            receiver=str(value.get('receiver') or '')
            if not receiver or len(receiver)>100:return False
            if self.receiver and self.receiver!=receiver:self.problem='Use the same receiver for this setup.';return False
            self.receiver=receiver
            if code.startswith('raw:'):
                # Remotes read from raw IR (e.g. TiVo remotes) alternate two
                # patterns per button (toggle bit): learn both, pressing twice.
                if self.raw_first is None:
                    if code in self.draft:self.problem='Already assigned. Press a different button.';return False
                    self.raw_first=code;self.draft[code]=BUTTONS[self.step][1]
                    self.problem='Press the same button once more.';return True
                if code!=self.raw_first:
                    if code in self.draft:self.problem='Press the same button once more.';return False
                    self.draft[code]=BUTTONS[self.step][1]
                self.raw_first=None;self.advance();return True
        if code in self.draft:self.problem='Already assigned. Press a different button.';return False
        self.draft[code]=BUTTONS[self.step][1];self.advance();return True


def open_menu(kind,data,firmware,restart):
    import jellyfin_server_menu
    if kind=='channel-numbers':
        from channel_number_menu import open_menu as channel_numbers
        return channel_numbers(data,firmware,restart)
    if kind=='torrents':
        from torrents_settings import TorrentMenu
        menu=TorrentMenu(data,firmware,restart)
        jellyfin_server_menu._menu=menu
        return True
    else:
        menu=HostMenu(data,firmware,restart);menu.root_for(kind)
    jellyfin_server_menu._menu=menu
    menu.reopen(allow_current=True,action='open-settings-submenu');return True

def bind_input(value):
    from jellyfin_server_menu import _menu
    if not isinstance(_menu,HostMenu):return False
    with _menu.lock:return _menu.bind(value)
