"""Transport physical keyboard text into the original firmware SiTextField."""
import json,os,queue,threading
from pathlib import Path
from urllib.request import Request,urlopen
from setup_linux_translation import data_root

class Input:
    def __init__(self):
        self.path=data_root()/'first-run-active';self.queue=queue.Queue(maxsize=256)
        threading.Thread(target=self.worker,daemon=True).start()
    def active(self):return self.path.is_file()
    def status(self):
        try:state=json.loads(self.path.with_name('first-run-input.json').read_text())
        except (OSError,ValueError):return None
        return state if isinstance(state,dict) and state.get('active') is True else None
    def native_selection(self):
        # Live setup uses the original on-screen keyboard. SELECT must act on
        # its highlighted character or Continue button, never submit a field
        # merely because it is editable. Installed setup keeps its old route.
        state=self.status()
        return os.environ.get('OPENTIVO_LIVE_INSTALLER')=='1' or bool(state and state.get('native_list'))
    def keypress(self,key,remote,repeated=False):
        if key in (13,1073741912):
            if self.native_selection():remote.put('SELECT',repeated=repeated)
            else:self.send('text','\x01')
        elif key==8:self.send('text','\b')
        elif key==27:self.send('back')
        elif key in (1073741906,1073741905,1073741904,1073741903):
            remote.put({1073741906:'UP',1073741905:'DOWN',1073741904:'LEFT',1073741903:'RIGHT'}[key],repeated=repeated)
    def send(self,path,text=''):
        revision=None
        state=self.status()
        if os.environ.get('OPENTIVO_LIVE_INSTALLER')=='1' or (state and state.get('revision_guard')):
            value=state.get('revision') if state else None
            if type(value) is int and value>=0:revision=value
            elif path!='back':return False
        # Snapshot the page at the physical event, never after queueing/HTTP
        # delay. A later editable field must not consume old text or Enter.
        try:self.queue.put_nowait((path,text,revision))
        except queue.Full:return False
        return True
    def worker(self):
        while True:
            path,text,revision=self.queue.get()
            try:
                headers={'Content-Type':'text/plain; charset=utf-8'}
                if revision is not None:headers['X-OpenTiVo-Revision']=str(revision)
                r=Request('http://127.0.0.1:11417/'+path,data=text.encode('utf-8'),method='POST',headers=headers)
                with urlopen(r,timeout=1) as response:response.read()
            except OSError:pass
