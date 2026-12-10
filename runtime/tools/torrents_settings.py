"""Torrents configuration on the firmware's original Settings widgets."""
import socket
import threading
import time
from jellyfin_server_menu import ServerMenu,current_top
from torrents import request,status,label


class TorrentMenu(ServerMenu):
    def __init__(self,data,firmware,restart):
        super().__init__(data,firmware,restart)
        self.page='root';self.title='Torrents';self.rows=[];self.busy=False;self.problem='';self.generation=0
        self.preview_heading(True,'Settings');self.native_mode='wifi';self.root()

    def show(self,title,rows,page=None):
        self.title,self.rows=title,rows
        if page:self.page=page
        self.native_mode='wifi'

    def native_handoff(self,begin,title):
        # Enter the keyboard only from our visible native carrier. The parent
        # entry may consume ServerMenu.pending_reentry before its key worker.
        def activate():
            self.pending_reentry=False;begin()
        self.write(title,[('Continue',activate)])
        self.reentry+=1;generation=self.reentry
        import json,jellyfin_server_menu
        try:lease=json.loads((self.data/'viewer-session.json').read_text())['session_id']
        except (OSError,ValueError,KeyError):return
        def navigate():
            deadline=time.monotonic()+8
            while time.monotonic()<deadline:
                if self.reentry!=generation or jellyfin_server_menu._menu is not self:return
                try:
                    view=json.loads((self.data/'viewer-session.json').read_text())
                    if not view.get('running') or view.get('session_id')!=lease:return
                    top=current_top(self.data)
                    if top and top[0]=='atlas_settings:TvSettingsRecordingMenu':
                        time.sleep(.8)
                        if self.reentry!=generation or current_top(self.data)!=top or self.native_mode is not None:return
                        with socket.create_connection(('127.0.0.1',31340),timeout=1) as remote:
                            remote.sendall(b'IRCODE SELECT\r\n')
                        return
                except (OSError,ValueError):return
                time.sleep(.1)
        threading.Thread(target=navigate,daemon=True,name='Torrents native keyboard handoff').start()

    def job(self,work,finished=None):
        if self.busy:return
        self.busy=True;self.problem='';self.generation+=1;generation=self.generation
        def run():
            try:
                value=work()
                with self.lock:
                    if generation==self.generation:
                        self.busy=False
                        if finished:finished(value)
            except (OSError,ValueError,RuntimeError):
                with self.lock:self.problem='Unable to finish. Check the connection and settings.'
            finally:
                with self.lock:
                    if generation==self.generation:self.busy=False
        threading.Thread(target=run,daemon=True,name='Torrents settings').start()

    def root(self):
        self.page='root';self.native_mode='wifi'

    def toggle(self,on):self.job(lambda:request('enable',on=on))

    def indexers(self):
        self.show('Indexers',[('Loading indexers...',None),('Back',self.root)],'indexers')
        def done(values):
            self.show('Indexers',[(row['name']+(' (check settings)' if row.get('error') else ''),lambda row=row:self.indexer(row)) for row in values]+
                      [('Add Indexer',self.find_indexer),('Back',self.root)])
        self.job(lambda:request('indexers'),done)

    def indexer(self,row):
        self.show(row['name'],[('Configure',lambda:self.configure(row)),('Remove Indexer',lambda:self.confirm_remove(row)),('Back',self.indexers)])

    def confirm_remove(self,row):
        self.show('Remove '+row['name']+'?', [('Remove',lambda:self.job(lambda:request('remove_indexer',id=row['id']),lambda _:self.indexers())),('Cancel',self.indexers)])

    def find_indexer(self):
        self.matches=None
        self.show('Add Indexer',[('Loading available indexers...',None),('Back',self.indexers)],'available-indexers')
        def done(values):
            self.matches=sorted(values,key=lambda row:row['name'].casefold())
            self.choose_indexer()
        self.job(lambda:request('indexers',configured=False),done)

    def choose_indexer(self,page=0):
        if self.matches is None:self.indexers();return
        found=self.matches;size=100;page=max(0,min(page,(len(found)-1)//size if found else 0));start=page*size
        rows=[(row['name'],lambda row=row:self.configure(row)) for row in found[start:start+size]]
        if not found:rows.append(('No available indexers.',None))
        if page:rows.append(('Previous Indexers',lambda:self.choose_indexer(page-1)))
        if start+size<len(found):rows.append(('More Indexers',lambda:self.choose_indexer(page+1)))
        self.show('Add Indexer',rows+[('Refresh Available Indexers',self.find_indexer),('Back',self.indexers)],'available-indexers')

    def configure(self,row):
        def done(fields):
            inputs=[(f['id'],f.get('name') or f['id'],'',4096,
                     f['type']=='password' or any(w in f['id'].lower() for w in ('password','apikey','token','cookie','passkey')),True) for f in fields]
            def save(values):request('add_indexer',id=row['id'],values={k:v for k,v in values.items() if v!=''})
            if inputs:self.show(row['name'],[('Edit Settings',lambda:self.edit(inputs,save,self.indexers)),('Back',self.indexers)])
            else:self.show(row['name'],[('Add Indexer',lambda:self.job(lambda:request('add_indexer',id=row['id'],values={}),lambda _:self.indexers())),('Back',self.indexers)])
        self.job(lambda:request('indexer_form',id=row['id']),done)

    def profiles(self,kind):
        def done(value):
            key='movie_profile' if kind=='movies' else 'show_profile'
            self.show('Movie Quality' if kind=='movies' else 'TV Quality',[(r['name'],lambda r=r:self.job(lambda:request('set_preferences',**{key:r['id']}),lambda _:self.root())) for r in value[kind]]+[('Back',self.root)])
        self.show('Quality',[('Loading quality profiles...',None),('Back',self.root)],'profiles')
        self.job(lambda:request('profiles'),done)

    def speed(self):
        rows=[('Unlimited' if value==0 else str(value)+' KiB/s',lambda value=value:self.job(lambda:request('set_preferences',download_kib=value),lambda _:self.root()))
              for value in (0,256,512,1024,2048,4096,8192)]
        self.show('Maximum Download Speed',rows+[('Back',self.root)],'speed')

    def rename(self):
        def save(values):
            from debian_config import read_settings,save_settings
            config=read_settings()
            if not config.has_section('torrents'):config.add_section('torrents')
            config.set('torrents','button_name',values['name']);save_settings(config)
        self.edit([('name','Torrents Menu Name',label(),160)],save,self.root)

    def edit(self,fields,save,back):
        def begin():
            from settings_entry import begin as keyboard
            def finished(saved):
                with self.lock:back()
                deadline=time.monotonic()+5
                while time.monotonic()<deadline:
                    top=current_top(self.data)
                    if top and top[0]=='atlas_settings:TvSettingsRecordingMenu':
                        self.native_handoff(back,'Torrents')
                        return
                    if top and top[0] not in ('atlas_settings:TvSetupEnterName','atlas_setup:TvSetupEnterName'):return
                    time.sleep(.1)
            if keyboard(self.data,fields,save,finished):self.native_mode='input'
            else:self.show('Keyboard Is Busy',[('Try Again',lambda:self.edit(fields,save,back)),('Back',back)])
        self.native_handoff(begin,'Torrents')

    def native_snapshot(self):
        if self.native_mode!='wifi':return super().native_snapshot()
        if self.page=='root':
            state=status();enabled=state.get('enabled',False)
            rows=[('Torrents: '+('On' if enabled else 'Off'),lambda:self.toggle(not enabled))]
            if state.get('busy'):rows += [(state.get('message') or 'Preparing Torrents...',None),('You can leave while setup continues.',None)]
            elif state.get('phase')=='error':rows += [(state.get('message') or 'Setup did not finish.',None),('Retry Setup',lambda:self.toggle(True))]
            if state.get('ready') and enabled:
                rows += [('Indexers',self.indexers),('Movie Quality',lambda:self.profiles('movies')),('TV Quality',lambda:self.profiles('shows')),('Maximum Download Speed',self.speed)]
            rows += [('Menu Name: '+label(),self.rename),('Back to OpenTiVo Settings',self.main)]
            title='Torrents'
        else:title,rows=self.title,self.rows[:]
        if self.busy:rows=[('Please wait...',None)]+rows
        if self.problem:rows=[(self.problem,None)]+rows
        items=[dict(id=str(n),text=text,checked=False,kind='action' if action else 'status',action=action) for n,(text,action) in enumerate(rows)]
        signature=title,tuple(r['text'] for r in items)
        if signature!=self.native_signature:self.native_revision+=1;self.native_signature=signature
        self.native_rows=items
        return self.native_revision,'wifi',title,items

    def native_action(self,mode,revision,index,action):
        if self.native_mode!='wifi':return super().native_action(mode,revision,index,action)
        if mode!=2:return 'stay'
        if action=='back':
            if self.page=='root':self.native_mode=None;self.main();return 'back'
            self.root();return 'stay'
        if action!='select' or revision!=self.native_revision or not 0<=index<len(self.native_rows):return 'stay'
        callback=self.native_rows[index].get('action')
        if callback and not self.busy:callback()
        if self.native_mode!='wifi':return 'back'
        return 'stay'

    def main(self):
        self.native_mode=None;super().main()
