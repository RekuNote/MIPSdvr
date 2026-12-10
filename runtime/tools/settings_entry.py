"""Bounded editable fields on the original TiVo SD keyboard.

Only the local controller/data changes. The existing first-run adapter owns
the entry screen, native field, keyboard, focus and Back/Continue actions.
"""
import json
from pathlib import Path
import threading
import time
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer

_lock=threading.RLock()
_active=None


class SettingsEntry:
    def __init__(self,data,fields,save,finished):
        self.root=Path(data);self.fields=list(fields);self.save=save;self.finished=finished
        self.lock=threading.RLock();self.done=threading.Event();self.left=threading.Event()
        self.created=time.monotonic();self.entered=False;self.arm_deadline=self.created+15
        self.revision=0;self.index=0;self.values={};self.inputs=[]
        self.phase='settings-wait';self.title='Opening Settings';self.value='Please wait...'
        self.editable=False;self.password=False;self.busy=False;self.saved=False;self.cancelled=False
        self.server=None

    def update(self,phase,title,value='',editable=False,password=False):
        with self.lock:
            self.phase,self.title,self.value,self.editable,self.password=phase,title,value,editable,password
            self.inputs.clear();self.revision+=1
            marker={'active':True,'phase':phase,'editable':editable,'password':password,
                    'revision':self.revision,'revision_guard':True}
            pending=self.root/'first-run-input.settings-new'
            pending.write_text(json.dumps(marker));pending.chmod(0o644)
            pending.replace(self.root/'first-run-input.json')

    def field(self):
        key,title,value,limit,*options=self.fields[self.index]
        self.update('local-url' if key=='url' else 'local-name',title,value,True,bool(options and options[0]))

    def submit(self,value,revision=None):
        with self.lock:
            if self.done.is_set() or self.busy:return False
            if revision is not None and revision!=self.revision:return False
            if self.phase=='settings-error':self.field();return True
            if not self.editable:return False
            key,title,initial,limit,*options=self.fields[self.index]
            secret=bool(options and options[0]);optional=bool(len(options)>1 and options[1])
            if not isinstance(value,str) or len(value.encode('utf-8'))>limit or any(c in value for c in '\r\n\t\0'):
                self.update('local-url' if key=='url' else 'local-name','Enter a Shorter Value',value[:limit] if isinstance(value,str) else '',True,secret)
                return False
            if not secret:value=value.strip()
            if not value and not optional:
                self.update('local-url' if key=='url' else 'local-name','Enter a '+('URL' if key=='url' else 'Value'),'',True,secret)
                return False
            self.values[key]=value;self.index+=1
            if self.index<len(self.fields):self.field();return True
            self.busy=True;self.update('settings-saving','Saving Settings','Please wait...')
        def work():
            try:self.save(dict(self.values))
            except (OSError,ValueError,RuntimeError):
                # Neither URLs nor backend exception text belongs in logs/UI.
                with self.lock:
                    if self.cancelled:return
                    self.index=max(0,len(self.fields)-1);self.busy=False
                    self.update('settings-error','Unable to Save','Check the settings and try again.')
            else:
                with self.lock:
                    if not self.cancelled:self.saved=True;self.finish()
        threading.Thread(target=work,daemon=True,name='Save local channel setting').start()
        return True

    def finish(self):
        self.update('done','Returning to Settings','Please wait...')
        self.done.set();(self.root/'first-run-active').unlink(missing_ok=True)

    def back(self):
        with self.lock:
            self.cancelled=True;self.finish()

    def state(self,consume=False):
        with self.lock:
            inputs=self.inputs[:] if consume else []
            if consume:self.inputs.clear()
            return dict(revision=self.revision,phase=self.phase,title=self.title,value=self.value,
                        editable=self.editable,password=self.password,inputs=inputs)

    def serve(self):
        state=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def reply(self,body,kind='application/json',code=200):
                body=body.encode();self.send_response(code);self.send_header('Content-Type',kind)
                self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
            def do_GET(self):
                if self.path not in ('/wire','/state','/status'):
                    self.send_error(404);return
                value=state.state(consume=self.path!='/status')
                if self.path=='/status':
                    self.reply(json.dumps({k:value[k] for k in ('revision','phase','title','editable')}));return
                if self.path=='/wire':
                    clean=lambda s:' '.join(str(s).split())
                    queued=''.join(value['inputs']).replace('\t','').replace('\r','').replace('\n','')
                    self.reply('\t'.join((str(value['revision']),value['phase'],clean(value['title']),
                        clean(value['value']),str(int(value['editable'])),str(int(value['password'])),queued))+'\n','text/plain; charset=utf-8')
                else:self.reply(json.dumps(value))
            def do_POST(self):
                try:
                    length=int(self.headers.get('Content-Length','0'))
                    if not 0<=length<=8192:raise ValueError()
                    text=self.rfile.read(length).decode('utf-8')
                    raw=self.headers.get('X-OpenTiVo-Revision');revision=None if raw is None else int(raw)
                    if self.path=='/entered':
                        with state.lock:
                            if not state.entered:
                                state.entered=True;(state.root/'first-run-rendered').touch();state.field()
                    elif self.path=='/left':
                        state.left.set()
                        if not state.done.is_set():state.back()
                    elif self.path=='/back':state.back()
                    elif self.path=='/submit':state.submit(text,revision)
                    elif self.path=='/text':
                        with state.lock:
                            if (revision is None or revision==state.revision) and not state.done.is_set() and len(state.inputs)<128:
                                if state.editable or text=='\x01':state.inputs.append(text[:4096])
                    else:raise ValueError()
                    self.reply('{}')
                except (ValueError,UnicodeError):self.send_error(400,'Invalid settings input')
        self.server=ThreadingHTTPServer(('127.0.0.1',11417),Handler)
        self.root.mkdir(parents=True,exist_ok=True)
        (self.root/'first-run-rendered').unlink(missing_ok=True)
        (self.root/'first-run-active').touch(mode=0o644)
        self.update(self.phase,self.title,self.value)
        threading.Thread(target=self.server.serve_forever,daemon=True,name='Native settings keyboard').start()
        threading.Thread(target=self.watch,daemon=True,name='Settings keyboard lifecycle').start()

    def watch(self):
        global _active
        while not self.done.wait(.2):
            if not self.entered and time.monotonic()>self.created+30:self.back()
            if time.monotonic()>self.created+1800:self.back()
        # Native timer needs the done response before the server disappears.
        self.left.wait(2);time.sleep(.5)
        self.server.shutdown();self.server.server_close()
        with _lock:
            if _active is self:_active=None
        try:self.finished(self.saved)
        except (OSError,ValueError):pass


def begin(data,fields,save,finished):
    global _active
    with _lock:
        if _active is not None:return False
        entry=SettingsEntry(data,fields,save,finished)
        try:entry.serve()
        except OSError:return False
        _active=entry;return True


def arm_requested():
    with _lock:
        entry=_active
        return bool(entry and not entry.done.is_set() and not entry.entered and time.monotonic()<=entry.arm_deadline)
