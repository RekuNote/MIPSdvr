"""Data/actions for the original Channel List and Wi-Fi results widgets."""
import json
import threading
from jellyfin_library_cache import LibraryCache


class NativeLists:
    def preview_heading(self,enabled,label='Title'):
        from library_list_resources import preview_heading
        preview_heading(self.data,self.firmware,enabled,label)

    def init_native_lists(self):
        self.native_mode=None;self.native_section=None;self.native_library=None
        self.native_offset=0;self.native_revision=0;self.native_signature=None
        self.native_rows=[]

    def choose(self,section,page=0):
        self.preview_heading(False)
        self.native_section=section;self.native_library=None;self.native_mode='channels'
        choices=self.libraries(section);choices.refresh()
        if choices.read() is not None and section not in self.drafts:
            self.drafts[section]={i['Id'] for i in choices.selected() or []}

    def preview(self,section,library,page=0,offset=0):
        self.preview_heading(True)
        self.native_section=section;self.native_library=library
        self.native_offset=offset;self.native_mode='wifi'
        self.start_native_preview()

    def start_native_preview(self):
        section=self.native_section;library=self.native_library;offset=self.native_offset
        key=section,library['Id'],offset
        if key in self.previews or key in self.preview_jobs:return
        self.preview_jobs.add(key);client=self.libraries(section).client
        def fetch():
            try:
                collection=library.get('CollectionType')
                kinds=('Series' if collection=='tvshows' else 'Movie' if collection=='movies' else
                       'Book' if collection=='books' else 'MusicAlbum' if collection=='music' else
                       'Photo' if collection=='photos' else 'Movie,Series,Video')
                page=client.get('Items',userId=client.user_id,parentId=library['Id'],recursive='true',
                                includeItemTypes=kinds,startIndex=offset,limit=100,sortBy='SortName',
                                fields='Overview,ProviderIds,Genres',enableUserData='false',
                                enableTotalRecordCount='false',_timeout=120)
                self.previews[key]=page.get('Items') or []
            except (OSError,ValueError):self.previews[key]=None
            finally:self.preview_jobs.discard(key)
        threading.Thread(target=fetch,daemon=True,name='Native library preview').start()

    def native_snapshot(self):
        rows=[];title=''
        if self.native_mode=='channels':
            title='Choose Libraries';libraries=self.libraries(self.native_section)
            choices=libraries.read()
            if choices is not None:
                if self.native_section not in self.drafts:
                    self.drafts[self.native_section]={i['Id'] for i in libraries.selected() or []}
                selected=self.drafts[self.native_section]
                rows=[dict(id=i['Id'],text=i['Name']+(' (preview only)' if i.get('CollectionType') in
                           ('music','books','playlists','boxsets','photos') else ''),
                           checked=i['Id'] in selected,kind='library',value=i)
                      for i in choices[:200]]
        elif self.native_mode=='wifi':
            library=self.native_library;section=self.native_section;offset=self.native_offset
            title='Preview: '+library['Name'];key=section,library['Id'],offset
            values=self.previews.get(key,'loading')
            if values=='loading':
                try:
                    cache=LibraryCache(self.libraries(section).client);cache.selection=[library]
                    page=cache.page(offset,100)
                    if page and page['Items']:values=page['Items']
                except (OSError,ValueError):pass
            if isinstance(values,list):
                rows=[dict(id=i['Id'],text=i.get('Name') or 'Untitled',checked=False,kind='item',value=i)
                      for i in values]
                if not rows:rows=[dict(id='empty',text='This library is empty',checked=False,kind='status')]
                if offset:rows.insert(0,dict(id='previous',text='Previous items',checked=False,kind='previous'))
                if len(values)==100:rows.append(dict(id='more',text='More items',checked=False,kind='more'))
            else:
                rows=[dict(id='retry' if values is None else 'loading',
                           text='Preview unavailable. Select to retry.' if values is None else 'Loading preview...',
                           checked=False,kind='retry' if values is None else 'status')]
        signature=self.native_mode,title,tuple((r['id'],r['text'],r['checked']) for r in rows)
        if signature!=self.native_signature:
            self.native_revision+=1;self.native_signature=signature
        self.native_rows=rows
        return self.native_revision,self.native_mode or 'none',title,rows

    def native_wire(self):
        def clean(value):return ' '.join(str(value).split())[:64]
        revision,mode,title,rows=self.native_snapshot()
        return (str(revision)+'\t'+mode+'\t'+clean(title)+'\n'+
                ''.join(str(int(r['checked']))+'\t'+clean(r['text'])+'\n' for r in rows)).encode()

    def native_handoff(self,begin,title):
        def activate():
            self.pending_reentry=False
            begin()
        self.write(title,[('Opening '+title+'...',activate)])
        # LEFT can reach Exit after the navigator already records this parent.
        self.reopen(target='atlas_settings:TvSettingsRecordingMenu',allow_current=True)

    def native_action(self,mode,revision,index,action):
        current=1 if self.native_mode=='channels' else 2 if self.native_mode=='wifi' else 0
        if mode!=current:return 'stay'
        section=self.native_section
        if action=='back':
            if current==1:
                self.drafts.pop(section,None);self.provider(section)
            else:self.native_handoff(lambda:self.choose(section),'Choose Libraries')
            return 'back'
        if action=='save' and current==1:
            self.save(section);return 'back'
        if revision!=self.native_revision or not 0<=index<len(self.native_rows):return 'stay'
        row=self.native_rows[index]
        if current==1:
            library=row['value']
            if action=='toggle' and library.get('CollectionType') not in ('music','books','playlists','boxsets','photos'):
                selected=self.drafts[section]
                if row['id'] in selected:selected.remove(row['id'])
                else:selected.add(row['id'])
            elif action=='preview':
                self.native_handoff(lambda:self.preview(section,library),'Library Preview')
                return 'back'
        elif action=='select':
            if row['kind']=='item':
                self.detail(row['value'],section,self.native_library,0,self.native_offset);return 'back'
            if row['kind']=='more':self.native_offset+=100;self.start_native_preview()
            elif row['kind']=='previous':self.native_offset=max(0,self.native_offset-100);self.start_native_preview()
            elif row['kind']=='retry':
                self.previews.pop((section,self.native_library['Id'],self.native_offset),None)
                self.start_native_preview()
        return 'stay'
