"""Manage providers/libraries with the firmware's original Settings list."""
import json
import threading
import textwrap
import socket
import re
import time
from pathlib import Path
from jellyfin_catalog import Jellyfin
from jellyfin_libraries import Libraries
from jellyfin_native_lists import NativeLists


# Starting the firmware's Tcl shell takes about four seconds on a slow machine.
REENTRY_SECONDS=20

def current_top(data):
    try:
        session=json.loads((Path(data)/'viewer-session.json').read_text())['session_id']
        log=Path(data)/'linuxfs/sessions'/session/'firmware.log'
        with log.open('rb') as stream:
            stream.seek(max(0,log.stat().st_size-65536));tail=stream.read().decode(errors='replace')
        stacks=tail.split('HuxleyNavStack {')
        top=re.search(r'"([^"\n]+)", id=(\d+)',stacks[-1]) if len(stacks)>1 else None
        return top.groups() if top else None
    except (OSError,ValueError,KeyError):return None


class ServerMenu(NativeLists):
    def __init__(self,data,firmware,restart):
        self.data,self.firmware=Path(data),Path(firmware)
        self.restart=restart;self.actions=[];self.lock=threading.RLock()
        self.drafts={};self.previews={};self.preview_jobs=set()
        self.pending_reentry=False;self.reentry=0
        self.reentry_deadline=0
        self.init_native_lists()

    def reopen(self,target='atlas_settings:TvSettingsSettingsMenu',allow_current=False,keys=('SELECT',),action=None):
        """Re-enter only after the native navigator has finished going back.

        Two immediate FSM dispatches lose the second event during transition.
        The Settings parent retains focus on MIPSdvr. Wait for that exact
        native screen, then activate its focused entry through the normal
        remote socket. Host settings use a fixed brokered submenu event.
        """
        if action not in (None,'open-settings-submenu') or (action and target!='atlas_settings:TvSettingsSettingsMenu'):
            raise ValueError('Unsupported menu re-entry action')
        try:
            view=json.loads((self.data/'viewer-session.json').read_text())
            lease=view['session_id'] if view.get('running') else None
        except (OSError,ValueError,KeyError):lease=None
        self.pending_reentry=True;self.reentry+=1;revision=self.reentry
        self.reentry_deadline=time.monotonic()+REENTRY_SECONDS
        def current_top():
            view=json.loads((self.data/'viewer-session.json').read_text())
            if not lease or not view.get('running') or view.get('session_id')!=lease:return None
            log=self.data/'linuxfs/sessions'/lease/'firmware.log'
            with log.open('rb') as f:
                f.seek(max(0,log.stat().st_size-65536));tail=f.read().decode(errors='replace')
            stacks=tail.split('HuxleyNavStack {')
            top=re.search(r'"([^"\n]+)", id=(\d+)',stacks[-1]) if len(stacks)>1 else None
            return top.groups() if top else None
        try:baseline=current_top()
        except (OSError,ValueError,KeyError):baseline=None
        def navigate():
            deadline=time.monotonic()+REENTRY_SECONDS
            while time.monotonic()<deadline and self.pending_reentry and revision==self.reentry:
                try:
                    top=current_top()
                    if top and top[0]==target and (top!=baseline or allow_current):
                        # The navigator writes its stack before the SD screen
                        # accepts remote keys. Let that transition settle.
                        time.sleep(.7)
                        if revision!=self.reentry or not self.pending_reentry:return
                        if current_top()!=top:return
                        if action:
                            from host_hardware import request
                            try:request(action,session_id=lease,parent_id=top[1])
                            except (OSError,ValueError):
                                if revision==self.reentry:self.pending_reentry=False
                                print('OPENTE3_MENU_REENTRY cancelled',flush=True)
                                return
                            print('OPENTE3_MENU_REENTRY event-sent',flush=True)
                            return
                        with socket.create_connection(('127.0.0.1',31340),timeout=1) as remote:
                            remote.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
                            for key in keys:
                                if current_top()!=top:return
                                remote.sendall(('IRCODE '+key+'\r\n').encode('ascii'));time.sleep(.07)
                            time.sleep(.2)
                        print('OPENTE3_MENU_REENTRY sent',flush=True)
                        return
                except (OSError,ValueError,KeyError):pass
                time.sleep(.1)
            if revision==self.reentry:
                self.pending_reentry=False
                print('OPENTE3_MENU_REENTRY cancelled',flush=True)
        threading.Thread(target=navigate,daemon=True,name='Native settings navigation').start()

    def settings(self):
        from debian_config import read_settings,managed_jellyfin_servers
        c=read_settings();return c,managed_jellyfin_servers(c)

    def server(self,section):
        _,servers=self.settings()
        return next(s for s in servers if s['section']==section)

    def libraries(self,section):
        server=self.server(section)
        return Libraries(Jellyfin(server['url'],server['token'],server['user_id'],server_type=server.get('type','jellyfin')),section)

    def write(self,title,rows):
        self.preview_heading(False)
        self.native_mode=None
        import opente3_menu
        from settings_autoboot import write_in_place
        self.actions=[action for _,action in rows]
        items=[('TvSettings:OpenTE3Menu'+str(i),label) for i,(label,_) in enumerate(rows)]
        write_in_place(opente3_menu._session_copy(self.data),
                       opente3_menu.build((self.firmware/opente3_menu.MENU).read_bytes(),items,title))

    def act(self,index):
        with self.lock:
            if not 0<=index<len(self.actions):return False
            self.actions[index]();return True

    def root(self,page=0):
        self.preview_heading(False)
        self.native_mode=None
        from opente3_menu import EVENTS
        from settings_autoboot import write_in_place
        import opente3_menu
        from debian_config import other_servers_enabled
        config,servers=self.settings();experimental=other_servers_enabled(config);start=page*4
        rows=[('- "'+s['name']+'"',lambda section=s['section']:self.provider(section)) for s in servers[start:start+4]]
        if page:rows.append(('Previous providers',lambda:self.root(page-1)))
        if len(servers)>start+4:rows.append(('More providers',lambda:self.root(page+1)))
        if experimental:rows.append(('Add Media Server',self.provider_picker))
        rows.append(('Other Media Servers (EXPERIMENTAL): '+('On' if experimental else 'Off'),lambda:self.toggle_other_servers(page)))
        rows.append(('Back to MIPSdvr',self.main))
        self.actions=[action for _,action in rows]
        items=[('TvSettings:OpenTE3Menu'+str(i),label) for i,(label,_) in enumerate(rows)]
        extra=[] if experimental else [(EVENTS['add'],'Add Jellyfin Server')]
        extra.append((EVENTS['names'],'Name Media Providers' if experimental else 'Name Jellyfin Providers'))
        items[-1:-1]=extra
        # Generic action indexes retain their original positions; the two
        # existing setup events keep their keyboard/navigation implementation.
        write_in_place(opente3_menu._session_copy(self.data),
                       opente3_menu.build((self.firmware/opente3_menu.MENU).read_bytes(),items,
                                          'Manage Media Servers' if experimental else 'Manage Jellyfin Servers'))

    def toggle_other_servers(self,page=0):
        from debian_config import other_servers_enabled,save_settings
        config,_=self.settings()
        enabled=not other_servers_enabled(config)
        if not config.has_section('media'):config.add_section('media')
        config.set('media','other_servers_experimental','true' if enabled else 'false')
        save_settings(config);self.root(page)
        # The original running catalog retains its provider/account objects.
        # Restart through the existing Settings callback so turning this off
        # also drops those providers, while retaining their saved settings.
        self.restart()

    def provider_picker(self):
        from debian_config import other_servers_enabled
        config,_=self.settings()
        if not other_servers_enabled(config):self.root();return
        self.write('Add Media Server',[(name,lambda kind=kind:self.begin_provider(kind)) for kind,name in
                   (('jellyfin','Jellyfin'),('emby','Emby'),('plex','Plex'))]+[('Back to Media Servers',self.root)])

    def begin_provider(self,kind):
        from debian_config import other_servers_enabled
        config,_=self.settings()
        if not other_servers_enabled(config) or kind not in ('jellyfin','emby','plex'):self.root();return
        from jellyfin_media import start_add_server
        def closed(saved):
            if _menu is self and self.native_mode=='input':
                self.native_mode=None
                if not saved:self.provider_picker()
        if start_add_server(self.data,self.restart,server_type=kind,arm=True,on_finished=closed):
            # The already-installed generic Settings action asks /input-arm
            # and enters the original keyboard before any list re-entry.
            self.native_mode='input'
        else:self.write('Unable to Open Sign In',[('Try Again',lambda:self.begin_provider(kind)),('Back',self.provider_picker)])

    def main(self):
        self.preview_heading(False)
        import opente3_menu
        opente3_menu.show(self.data,self.firmware)

    def provider(self,section):
        server=self.server(section)
        from debian_config import other_servers_enabled
        config,_=self.settings()
        rows=[('Choose Libraries',lambda:self.choose(section)),
              ('Refresh Library List',lambda:self.refresh(section)),
              ('Back to Media Servers' if other_servers_enabled(config) else 'Back to Jellyfin Servers',self.root)]
        if section!='jellyfin':rows.insert(2,('Remove Provider',lambda:self.confirm_remove(section)))
        self.write(server['name'],rows)

    def refresh(self,section):
        self.libraries(section).refresh(force=True);self.drafts.pop(section,None)
        self.choose(section)

    def choose_legacy(self,section,page=0):
        libraries=self.libraries(section);libraries.refresh()
        choices=libraries.read()
        if choices is None:
            self.write('Choose Libraries',[
                ('Loading libraries... select to check',lambda:self.choose(section)),
                ('Back',lambda:self.provider(section))]);return
        if section not in self.drafts:
            self.drafts[section]={i['Id'] for i in libraries.selected() or []}
        selected=self.drafts[section];start=page*5
        rows=[(('On: ' if i['Id'] in selected else 'Off: ')+i['Name'],
               lambda library=i:self.library(section,library,page)) for i in choices[start:start+5]]
        if page:rows.append(('Previous libraries',lambda:self.choose(section,page-1)))
        if len(choices)>start+5:rows.append(('More libraries',lambda:self.choose(section,page+1)))
        rows.extend([('Save Library Selection',lambda:self.save(section)),
                     ('Cancel Changes',lambda:self.cancel(section))])
        self.write('Choose Libraries',rows)

    def cancel(self,section):
        self.drafts.pop(section,None);self.provider(section)

    def library(self,section,library,page):
        supported=library.get('CollectionType') not in ('music','books','playlists','boxsets','photos')
        selected=library['Id'] in self.drafts[section]
        rows=[]
        if supported:
            rows.append(('Include Library: '+('Yes' if selected else 'No'),
                         lambda:self.toggle(section,library,page)))
        else:rows.append(('Not a Movies or TV Shows library',lambda:self.library(section,library,page)))
        rows.extend([('Preview Library Content',lambda:self.preview(section,library,page)),
                     ('Back to Libraries',lambda:self.choose(section,page))])
        self.write(library['Name'],rows)

    def toggle(self,section,library,page):
        chosen=self.drafts[section]
        if library['Id'] in chosen:chosen.remove(library['Id'])
        else:chosen.add(library['Id'])
        self.library(section,library,page)

    def preview_legacy(self,section,library,page,offset=0):
        key=section,library['Id'],offset
        if key not in self.previews and key not in self.preview_jobs:
            self.preview_jobs.add(key)
            client=self.libraries(section).client
            def fetch():
                try:
                    result=client.get('Items',userId=client.user_id,parentId=library['Id'],
                                      recursive='true',limit=6,startIndex=offset,sortBy='SortName',
                                      includeItemTypes=('Series' if library.get('CollectionType')=='tvshows' else
                                                        'Movie' if library.get('CollectionType')=='movies' else
                                                        'Movie,Series,Video,MusicAlbum,Book,Photo'),
                                      fields='Overview',enableUserData='false',
                                      enableTotalRecordCount='false',_timeout=60)
                    self.previews[key]=result.get('Items') or []
                except (OSError,ValueError):self.previews[key]=None
                finally:self.preview_jobs.discard(key)
            threading.Thread(target=fetch,daemon=True,name='Library preview').start()
        values=self.previews.get(key,'loading')
        if values=='loading':
            rows=[('Loading preview... select to check',lambda:self.preview(section,library,page,offset))]
        elif values is None:
            rows=[('Preview unavailable; select to retry',lambda:self.retry_preview(section,library,page,offset))]
        else:
            rows=[(i.get('Name') or 'Untitled',lambda item=i:self.detail(item,section,library,page,offset)) for i in values]
            if not rows:rows=[('This library is empty',lambda:self.preview(section,library,page,offset))]
            if offset:rows.append(('Previous items',lambda:self.preview(section,library,page,max(0,offset-6))))
            if len(values)==6:rows.append(('More items',lambda:self.preview(section,library,page,offset+6)))
        rows.append(('Back to Library',lambda:self.library(section,library,page)))
        self.write('Preview: '+library['Name'],rows)

    def retry_preview(self,section,library,page,offset):
        self.previews.pop((section,library['Id'],offset),None)
        self.preview(section,library,page,offset)

    def detail(self,item,section,library,page,offset):
        back=lambda:self.preview(section,library,page,offset)
        labels=[item.get('Name') or 'Untitled',
                ' / '.join(str(i) for i in (item.get('Type'),item.get('ProductionYear')) if i)]
        overview=' '.join((item.get('Overview') or 'No description is available.').split())
        labels+=textwrap.wrap(overview,52)[:6]
        self.write('Content Preview',[(label,back) for label in labels if label]+[('Back to Preview',back)])

    def save(self,section):
        from debian_config import save_settings
        config,_=self.settings()
        allowed={i['Id'] for i in self.libraries(section).read() or []
                 if i.get('CollectionType') not in ('music','books','playlists','boxsets','photos')}
        chosen=sorted(self.drafts[section]&allowed)
        config.set(section,'library_ids',json.dumps(chosen,separators=(',',':')))
        save_settings(config)
        self.write('Library Selection Saved',[('Refreshing the catalog...',lambda:None)])
        self.restart()

    def confirm_remove(self,section):
        self.write('Remove '+self.server(section)['name']+'?',[
            ('Keep Provider',lambda:self.provider(section)),
            ('Remove Provider',lambda:self.remove(section))])

    def remove(self,section):
        from debian_config import save_settings
        if section=='jellyfin':return
        config,_=self.settings();config.remove_section(section)
        if config.get('livetv','servers',fallback='all')==section:config.set('livetv','servers','all')
        save_settings(config);self.restart()


_menu=None


def control(path,data,firmware,restart):
    global _menu
    if path=='/control/opente3/manage-servers':
        _menu=ServerMenu(data,firmware,restart);_menu.root();_menu.reopen();return True
    if _menu is None:return False
    done=_menu.act(int(path.rsplit('/',1)[1]))
    if done and not _menu.native_mode:_menu.reopen()
    return done


def entering():
    if _menu is not None and _menu.pending_reentry:
        _menu.pending_reentry=False
        return time.monotonic()<=_menu.reentry_deadline
    return False


def native_request(path,body=None):
    if _menu is None:return b'none\n'
    with _menu.lock:
        if path.endswith('/list-mode'):return ((_menu.native_mode or 'none')+'\n').encode()
        if path.endswith('/list-wire'):return _menu.native_wire()
        mode,revision,index,action=body.decode().split('\t')
        return (_menu.native_action(int(mode),int(revision),int(index),action)+'\n').encode()
