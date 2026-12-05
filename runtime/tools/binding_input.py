"""Nonblocking viewer-side binding capture while its native setup is open."""
import json,queue,threading,time
from urllib.request import Request,urlopen
from input_bindings import learning,read,root
class BindingInput:
    def __init__(self):
        self.queue=queue.Queue(maxsize=16);self.last=0;self.mapping={};self.next=0
        threading.Thread(target=self.worker,daemon=True,name='Keyboard binding transport').start()
    def update(self):
        if time.monotonic()>=self.next:
            self.next=time.monotonic()+1
            self.mapping={int(code):button for code,button in read().get('keyboard',{}).items() if str(code).lstrip('-').isdigit()}
    def capture(self,key,repeated):
        state=learning()
        if not state:return False
        if state.get('kind')!='keyboard' and key not in (1073741891,1073741892):return False
        if repeated or time.monotonic()-self.last<.35:return True
        self.last=time.monotonic()
        action='skip' if key==1073741891 else 'cancel' if key==1073741892 else 'bind'
        payload=dict(nonce=state['nonce'],kind=state['kind'],code=str(key),action=action)
        try:self.queue.put_nowait(payload)
        except queue.Full:pass
        return True
    def worker(self):
        while True:
            payload=self.queue.get()
            try:
                request=Request('http://127.0.0.1:11408/control/host/bind-input',data=json.dumps(payload).encode(),method='POST',headers={'Content-Type':'application/json'})
                with urlopen(request,timeout=1) as response:response.read()
            except OSError:pass
