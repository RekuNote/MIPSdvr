"""Local Channels and desktop pairing on original TiVo Settings screens."""
import json
import math
import os
import socket
import threading
import time
from urllib.request import Request,urlopen

from jellyfin_server_menu import ServerMenu,current_top


def desktop_pair(method='GET',action='code',web=False):
    request=Request('http://127.0.0.1:11440/v1/'+('web-pair' if web else 'pair')+'/'+action,
                    data=b'{}' if method=='POST' else None,method=method,
                    headers={'Content-Type':'application/json'})
    with urlopen(request,timeout=2) as response:return json.load(response)


class ApplianceMenu(ServerMenu):
    def __init__(self,data,firmware,restart):
        super().__init__(data,firmware,restart)
        self.page=None;self.status_value=None;self.status_job=False;self.status_checked=0
        self.pair_value=None;self.pair_job=False;self.pair_checked=0;self.pair_problem=False
        self.pair_web=False
        self.entry_generation=0;self.local_problem=''
        self.connection_rows=[];self.connection_busy=False;self.connection_generation=0

    def connection_route(self,stages):
        """Use original Settings parents; cancel if the user changes screens."""
        self.reentry+=1;generation=self.reentry
        self.pending_reentry=True;self.reentry_deadline=time.monotonic()+8
        try:session=json.loads((self.data/'viewer-session.json').read_text())['session_id']
        except (OSError,ValueError,KeyError):session=None
        def current_route():
            if self.reentry!=generation:return False
            if session is not None:
                try:
                    if json.loads((self.data/'viewer-session.json').read_text())['session_id']!=session:return False
                except (OSError,ValueError,KeyError):return False
                import jellyfin_server_menu
                if jellyfin_server_menu._menu is not self:return False
            return True
        allowed={'atlas_settings:TvSetupNetworkConnection','atlas_setup:TvSetupNetworkConnection','atlas_settings:TvSettingsSettingsMenu',
                 'atlas_settings:TvSettingsRecordingMenu','atlas_settings:TvSetupVisibleWirelessNetworks',
                 'atlas_setup:TvSetupVisibleWirelessNetworks','soma_setup:RecordQuality'}
        def navigate():
            try:
                for target,keys in stages:
                    deadline=time.monotonic()+8
                    while time.monotonic()<deadline and current_route():
                        top=current_top(self.data)
                        if top and top[0]==target:
                            time.sleep(.7)
                            if not current_route():return
                            settled=current_top(self.data)
                            if settled!=top:
                                if settled and settled[0] not in allowed:return
                                continue
                            break
                        if top and top[0] not in allowed:return
                        time.sleep(.1)
                    else:return
                    if not current_route():return
                    with socket.create_connection(('127.0.0.1',31340),timeout=1) as remote:
                        remote.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
                        for key in keys:
                            if not current_route() or current_top(self.data)!=top:return
                            remote.sendall(('IRCODE '+key+'\r\n').encode('ascii'));time.sleep(.09)
            except (OSError,ValueError):pass
            finally:
                if self.reentry==generation:self.pending_reentry=False
        threading.Thread(target=navigate,daemon=True,name='Native connection screen navigation').start()

    def network(self):
        self.check_connection()
        # Network Connection cannot dispatch a Recording-menu-local event.
        # Its real Settings parent retains focus on Network Connection.
        def activate():
            self.preview_heading(True,'Connection');self.native_mode='wifi';self.page='connection'
        self.write('Test Internet Connection',[('Opening connection status...',activate)])
        self.connection_route((('atlas_settings:TvSettingsSettingsMenu',('DOWN',)*4+('SELECT',)),
                               ('atlas_settings:TvSettingsRecordingMenu',('SELECT',))))

    def check_connection(self):
        """Probe actual host services without blocking the native UI thread."""
        self.preview_heading(True,'Connection');self.native_mode='wifi';self.page='connection'
        if self.connection_busy:return
        self.connection_busy=True;self.connection_generation+=1;generation=self.connection_generation
        self.connection_rows=[('internet','Internet access: Checking...')]
        def work():
            from network_connection_check import check
            def publish(rows):
                with self.lock:
                    if generation==self.connection_generation:self.connection_rows=rows
            try:check(self.data,publish)
            finally:
                with self.lock:self.connection_busy=False
        threading.Thread(target=work,daemon=True,name='Check actual network connection').start()

    def poll_local(self):
        if self.status_job or time.monotonic()-self.status_checked<1:return
        self.status_job=True
        def work():
            try:
                from local_channels import status
                value=status()
            except (OSError,ValueError,RuntimeError):value={'installed':False,'busy':False,'phase':'unavailable','message':'Local Channels support is not ready.'}
            with self.lock:self.status_value=value;self.status_job=False;self.status_checked=time.monotonic()
        threading.Thread(target=work,daemon=True,name='Local channel status').start()

    def local(self):
        self.preview_heading(True,'Status');self.native_mode='wifi';self.page='local'
        self.status_checked=0;self.poll_local()

    def install(self):
        if self.status_job:return
        self.status_job=True;self.local_problem=''
        def work():
            try:
                from local_channels import request_install
                request_install()
            except (OSError,ValueError,RuntimeError):self.local_problem='Installation could not start. Check the internet connection.'
            finally:
                with self.lock:self.status_job=False;self.status_checked=0;self.poll_local()
        threading.Thread(target=work,daemon=True,name='Install local channel support').start()

    def pairing(self,new=True,web=None):
        if web is not None:self.pair_web=web;self.pair_value=None
        self.preview_heading(True,'Pairing');self.native_mode='wifi';self.page='pairing'
        self.pair_checked=0
        if self.pair_job:return
        self.pair_job=True;self.pair_problem=False
        def work():
            try:value=desktop_pair('POST' if new else 'GET',web=self.pair_web)
            except (OSError,ValueError):value={};self.pair_problem=True
            with self.lock:self.pair_value=value;self.pair_job=False;self.pair_checked=time.monotonic()
        threading.Thread(target=work,daemon=True,name='Desktop pairing display').start()

    def cancel_pair(self):
        def work():
            try:desktop_pair('POST','cancel',web=self.pair_web)
            except (OSError,ValueError):pass
        threading.Thread(target=work,daemon=True,name='Close desktop pairing').start()

    def native_snapshot(self):
        if self.page not in ('local','pairing','connection') or self.native_mode!='wifi':return super().native_snapshot()
        rows=[]
        def row(key,text,action=None):rows.append(dict(id=key,text=text,checked=False,kind='action' if action else 'status',action=action))
        if self.page=='connection':
            title='Test Internet Connection'
            for key,text in self.connection_rows:row(key,text)
            if not self.connection_busy:row('retry','Test Again',self.check_connection)
            row('back','Back to Network Connection',self.connection_back)
        elif self.page=='pairing':
            title='Set up OpenTiVo Web' if self.pair_web else 'Connect MIPSdvr Desktop'
            if not self.pair_job and time.monotonic()-self.pair_checked>=2:self.pairing(False)
            state=self.pair_value or {};code=str(state.get('code') or '')
            if len(code)==(4 if self.pair_web else 6) and code.isdigit():
                row('code','Pairing code: '+(code if self.pair_web else code[:3]+' '+code[3:]))
                if self.pair_web:
                    for index,url in enumerate(state.get('urls',[])[:1]):row('url'+str(index),'Open '+url)
                row('instruction','Enter these four digits in OpenTiVo Web.' if self.pair_web else 'Enter this code in MIPSdvr Desktop.')
                minutes=max(1,math.ceil(int(state.get('expires_in',0))/60))
                row('expiry','Code expires in '+str(minutes)+' minute'+('s' if minutes!=1 else '')+'.')
            elif self.pair_problem:row('problem',('Web' if self.pair_web else 'Desktop')+' connection service is not ready.')
            elif self.pair_value is None:row('loading','Preparing a pairing code...')
            elif state.get('paired'):row('connected','OpenTiVo Web is connected.' if self.pair_web else 'MIPSdvr Desktop is connected.')
            else:row('expired','No active pairing code. Select Get New Code.')
            row('new','Get New Code',lambda:self.pairing(True))
            row('switch','Connect Desktop' if self.pair_web else 'Set up OpenTiVo Web',self.switch_pairing)
            row('back','Back to MIPSdvr',self.main)
        else:
            self.poll_local();state=self.status_value or {}
            title='Local Channels' if state.get('installed') else 'Install Local Channels Support'
            if self.local_problem:row('problem',self.local_problem)
            if not self.status_value:row('checking','Checking Local Channels support...')
            elif state.get('busy'):
                row('installing','Installing Local Channels support...')
                row('phase',state.get('message') or 'Please wait...')
                row('continue','You can leave this screen while installation continues.')
            elif state.get('installed'):
                row('streams','Manage Streams',lambda:self.native_handoff(self.streams,'Manage Streams'))
                row('epg','Manage EPG Data',lambda:self.native_handoff(self.epg,'Manage EPG Data'))
            else:
                if state.get('phase') in ('error','failed','unavailable'):row('status',state.get('message') or 'Support is not installed.')
                row('install','Install support for Local Channels',self.install)
            row('back','Back to MIPSdvr',self.main)
        signature=self.page,title,tuple((r['id'],r['text']) for r in rows)
        if signature!=self.native_signature:self.native_revision+=1;self.native_signature=signature
        self.native_rows=rows
        return self.native_revision,'wifi',title,rows

    def native_action(self,mode,revision,index,action):
        if self.page not in ('local','pairing','connection') or self.native_mode!='wifi':return super().native_action(mode,revision,index,action)
        if mode!=2:return 'stay'
        if action=='back':
            if self.page=='connection':self.connection_back();return 'back'
            if self.page=='pairing':self.cancel_pair()
            self.page=None;self.main();return 'back'
        if action!='select' or revision!=self.native_revision or not 0<=index<len(self.native_rows):return 'stay'
        row=self.native_rows[index]
        if row['id']=='back':
            if self.page=='connection':self.connection_back();return 'back'
            if self.page=='pairing':self.cancel_pair()
            self.page=None;self.main();return 'back'
        if row.get('action'):
            row['action']()
            if self.native_mode!='wifi':return 'back'
        return 'stay'

    def switch_pairing(self):
        if self.pair_job:return
        previous=self.pair_web
        def work():
            try:desktop_pair('POST','cancel',web=previous)
            except (OSError,ValueError):pass
        threading.Thread(target=work,daemon=True,name='Cancel previous pairing').start()
        self.pairing(True,web=not previous)

    def connection_back(self):
        self.page=None;self.native_mode=None;self.main()
        self.connection_route((('atlas_settings:TvSettingsRecordingMenu',('LEFT',)),
                               ('atlas_settings:TvSettingsSettingsMenu',('UP',)*4+('SELECT',))))

    def streams(self,page=0):self.sources('stream',page)
    def epg(self,page=0):self.sources('epg',page)

    def sources(self,kind,page=0):
        self.page=None;self.native_mode=None
        from local_channels import list_streams,list_epg
        try:values=(list_streams if kind=='stream' else list_epg)()
        except (OSError,ValueError,RuntimeError):
            self.write('Manage Streams' if kind=='stream' else 'Manage EPG Data',[
                ('Unable to read sources. Select to retry.',lambda:self.sources(kind,page)),
                ('Back to Local Channels',self.local)]);return
        if isinstance(values,dict):values=values.get('streams' if kind=='stream' else 'epg',values.get('items',[]))
        start=page*5
        rows=[(item['name'],lambda item=item:self.source(kind,item,page)) for item in values[start:start+5]]
        if not rows:rows.append(('No streams added.' if kind=='stream' else 'No EPG sources added.',lambda:None))
        rows.append(('Add Stream' if kind=='stream' else 'Add EPG Data',lambda:self.edit_source(kind,None,page)))
        if page:rows.append(('Previous sources',lambda:self.sources(kind,page-1)))
        if len(values)>start+5:rows.append(('More sources',lambda:self.sources(kind,page+1)))
        rows.append(('Back to Local Channels',self.local))
        self.write('Manage Streams' if kind=='stream' else 'Manage EPG Data',rows)

    def source(self,kind,item,page):
        self.write(item['name'],[('Edit Stream' if kind=='stream' else 'Edit EPG Data',lambda:self.edit_source(kind,item,page)),
            ('Remove Stream' if kind=='stream' else 'Remove EPG Data',lambda:self.confirm_remove_source(kind,item,page)),
            ('Back to Sources',lambda:self.sources(kind,page))])

    def confirm_remove_source(self,kind,item,page):
        self.write('Remove '+item['name']+'?',[('Keep Source',lambda:self.source(kind,item,page)),
            ('Remove Source',lambda:self.remove_source(kind,item,page))])

    def remove_source(self,kind,item,page):
        from local_channels import remove_stream,remove_epg
        try:(remove_stream if kind=='stream' else remove_epg)(item['id'])
        except (OSError,ValueError,RuntimeError):
            self.write('Unable to Remove Source',[('Try Again',lambda:self.remove_source(kind,item,page)),('Back',lambda:self.sources(kind,page))]);return
        self.sources(kind,page)

    def edit_source(self,kind,item,page):
        from settings_entry import begin
        title='Stream' if kind=='stream' else 'EPG Data'
        fields=[('name',title+' Name',(item or {}).get('name',title),160),
                ('url',title+' URL',(item or {}).get('url','https://'),4096)]
        def save(values):
            from local_channels import save_stream,save_epg
            (save_stream if kind=='stream' else save_epg)(values['name'],values['url'],identifier=(item or {}).get('id'))
        self.entry_generation+=1;generation=self.entry_generation
        def finished(saved):
            if generation!=self.entry_generation:return
            with self.lock:self.sources(kind,page)
            # The original keyboard returns to the Recording-menu carrier.
            # Reload it through its known Settings parent, never send keys on
            # playback, Central, a different keyboard or an unrelated screen.
            deadline=time.monotonic()+5
            while time.monotonic()<deadline:
                top=current_top(self.data)
                if top and top[0]=='atlas_settings:TvSettingsRecordingMenu':
                    self.reopen()
                    try:
                        with socket.create_connection(('127.0.0.1',31340),timeout=1) as remote:
                            remote.sendall(b'IRCODE LEFT\r\n')
                    except OSError:pass
                    return
                if top and top[0] not in ('atlas_settings:TvSetupEnterName','atlas_setup:TvSetupEnterName'):return
                time.sleep(.1)
        if begin(self.data,fields,save,finished):self.native_mode='input'
        else:self.write('Unable to Open Keyboard',[('Try Again',lambda:self.edit_source(kind,item,page)),('Back',lambda:self.sources(kind,page))])


class AppearanceMenu(ServerMenu):
    """Appearance choices stay inside the original native list widget."""
    def __init__(self,data,firmware,restart):
        super().__init__(data,firmware,restart)
        from appearance import resolve
        values=resolve()
        self.applied={key:os.environ.get('OPENTE3_UI_'+key.upper(),value) for key,value in values.items()}
        self.page='appearance';self.problem='';self.appearance_rows=[];self.restart_requested=False
        self.appearance()

    def show_appearance_page(self,title,rows,back):
        self.preview_heading(True,'Settings')
        self.native_mode='wifi';self.appearance_title=title
        self.appearance_rows=rows;self.appearance_back=back

    def appearance(self):
        from appearance import resolve,THEMES,LAYOUTS
        from uhd import enabled
        from art_crop_ocr import enabled as text_crops_enabled
        from host_performance import profile,PROFILES
        values=resolve();self.page='appearance'
        rows=[('Themes: '+dict(THEMES)[values['theme']],self.themes),
              ('Layout: '+dict(LAYOUTS)[values['layout']],self.layouts),
              ('4K Support (Experimental): '+('On' if enabled() else 'Off'),self.toggle_uhd),
              ('Text-aware thumbnail cropping: '+('On' if text_crops_enabled() else 'Off'),self.toggle_text_crops),
              ('Performance: '+dict(PROFILES)[profile()],self.performance),
              ('Android TV Apps',self.android_apps)]
        if self.problem:rows.append((self.problem,None))
        if values!=self.applied:
            rows.append(('Apply and Restart',self.apply_appearance))
            rows.append(('Theme and layout changes apply after restarting.',None))
        rows.append(('Back to OpenTiVo',self.close_appearance))
        self.show_appearance_page('Appearance',rows,self.close_appearance)

    def appearance_choices(self,key,title,choices):
        from appearance import resolve
        current=resolve()[key];self.page=key
        rows=[(label+(' (selected)' if value==current else ''),
               lambda value=value:self.choose_appearance(key,value)) for value,label in choices]
        if self.problem:rows.append((self.problem,None))
        rows.append(('Back to Appearance',self.appearance))
        self.show_appearance_page(title,rows,self.appearance)

    def themes(self):
        from appearance import THEMES
        self.appearance_choices('theme','Themes',THEMES)

    def android_apps(self):
        from android_settings import open_menu
        return open_menu(self.data,self.firmware,self.restart)

    def performance(self):
        from host_performance import describe,PROFILES
        state=describe();self.page='performance'
        rows=[(label+(' (selected)' if value==state['profile'] else ''),
               lambda value=value:self.choose_performance(value)) for value,label in PROFILES]
        effective=dict(PROFILES)[state['effective_profile']]
        rows.append(('Auto selects '+('Low power' if state['auto_reasons'] else 'Full quality')+'. Current: '+effective+'.',None))
        rows.append(('Low power reduces artwork processing and high-rate video work. Scheduling changes apply after restart.',None))
        rows.append(('Apply and Restart',self.apply_appearance))
        if self.problem:rows.append((self.problem,None))
        rows.append(('Back to Appearance',self.appearance))
        self.show_appearance_page('Performance',rows,self.appearance)

    def choose_performance(self,value):
        from host_performance import set_profile
        try:set_profile(value);self.problem=''
        except (OSError,ValueError):self.problem='Unable to save performance. Please try again.'
        self.performance()

    def layouts(self):
        from appearance import LAYOUTS
        self.appearance_choices('layout','Layout',LAYOUTS)

    def choose_appearance(self,key,value):
        from appearance import set_choice
        from debian_config import read_settings,save_settings
        try:
            config=read_settings();set_choice(config,key,value);save_settings(config)
            self.problem=''
        except (OSError,ValueError):self.problem='Unable to save appearance. Please try again.'
        (self.themes if key=='theme' else self.layouts)()

    def toggle_uhd(self):
        from uhd import enabled,set_enabled
        try:set_enabled(not enabled());self.problem=''
        except (OSError,ValueError):self.problem='Unable to save 4K support. Please try again.'
        self.appearance()

    def toggle_text_crops(self):
        from art_crop_ocr import enabled,set_enabled
        try:set_enabled(not enabled());self.problem=''
        except (OSError,ValueError):self.problem='Unable to save thumbnail cropping. Please try again.'
        self.appearance()

    def apply_appearance(self):
        if self.restart_requested:return
        self.restart_requested=True
        try:self.restart()
        except (OSError,ValueError,RuntimeError):
            self.restart_requested=False;self.problem='Unable to restart. Please try again.'
            self.appearance();return
        self.show_appearance_page('Appearance',[('Restarting OpenTiVo...',None)],lambda:None)

    def close_appearance(self):
        self.preview_heading(False);self.native_mode=None;self.main()

    def native_snapshot(self):
        if self.native_mode!='wifi':return super().native_snapshot()
        rows=[dict(id=str(index),text=text,checked=False,kind='action' if callback else 'status',action=callback)
              for index,(text,callback) in enumerate(self.appearance_rows)]
        signature=('appearance',self.page,self.appearance_title,tuple(row['text'] for row in rows))
        if signature!=self.native_signature:self.native_revision+=1;self.native_signature=signature
        self.native_rows=rows
        return self.native_revision,'wifi',self.appearance_title,rows

    def native_action(self,mode,revision,index,action):
        if self.native_mode!='wifi':return super().native_action(mode,revision,index,action)
        if mode!=2:return 'stay'
        if action=='back':self.appearance_back()
        elif action=='select' and revision==self.native_revision and 0<=index<len(self.native_rows):
            callback=self.native_rows[index].get('action')
            if callback:callback()
        return 'stay' if self.native_mode=='wifi' else 'back'


def open_menu(kind,data,firmware,restart):
    import jellyfin_server_menu
    if kind=='appearance':
        jellyfin_server_menu._menu=AppearanceMenu(data,firmware,restart)
        return True
    menu=ApplianceMenu(data,firmware,restart);jellyfin_server_menu._menu=menu
    if kind=='desktop-pairing':menu.pairing()
    elif kind=='check-connection':menu.network()
    else:menu.local()
    return True
