"""Privileged Android controls stay in this narrow local presenter service."""
import collections,json,os,signal,socket,struct,time
from pathlib import Path
from android_apps import Registry,data_root,DESTINATIONS
from android_access import prepare,publish,catalogue
from android_surface import ActiveSurface
from youtube_app import FRAME,process_start

def main():
    data=Path(data_root());user,base=prepare(data);surface=ActiveSurface(data,report=lambda v:print(v,flush=True))
    surface.transition=base/'control/native-transition'
    catalogue(data,Registry(data).read())
    sockets=[];peer=None;stopping=False;last_state=None;last_report=None;pending=collections.deque(maxlen=16)
    def stop(*_):
        nonlocal stopping
        stopping=True
    signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
    try:
        for name,kind in (('frames.sock',socket.SOCK_STREAM),('requests.sock',socket.SOCK_DGRAM)):
            path=base/name
            if path.is_symlink():raise ValueError('Invalid Android presentation endpoint')
            path.unlink(missing_ok=True)
            node=socket.socket(socket.AF_UNIX,kind);node.bind(str(path));node.setblocking(False)
            os.chown(path,0,user.pw_gid);path.chmod(0o660);sockets.append(node)
        listener,requests=sockets;listener.listen(1)
        publish(base/'control/ready.json',json.dumps({'protocol':1,'pid':os.getpid(),'start':process_start(os.getpid())}).encode())
        def send(magic,raw,w=0,h=0):peer.sendall(FRAME.pack(magic,w,h,len(raw))+raw)
        while not stopping and Registry(data).enabled:
            new_peer=False
            try:
                client,_=listener.accept()
                _,uid,_=struct.unpack('3i',client.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
                if uid not in (0,user.pw_uid):client.close()
                else:
                    if peer:peer.close()
                    peer=client;peer.settimeout(.25);last_state=None;new_peer=True
            except BlockingIOError:pass
            while True:
                try:raw=requests.recv(4097)
                except BlockingIOError:break
                if len(raw)>4096:continue
                try:
                    value=json.loads(raw)
                    if not isinstance(value,dict):continue
                    if value.get('action')=='launch':
                        package=value.get('package');setup=value.get('setup') is True
                        from android_apps import PACKAGE
                        if setup or isinstance(package,str) and PACKAGE.fullmatch(package) and package in Registry(data).read()['apps']:
                            payload={'setup':True} if setup else {'package':package}
                            payload['not_before']=time.time_ns()+650_000_000
                            temporary=surface.launch.with_suffix('.new');temporary.write_text(json.dumps(payload));temporary.chmod(0o600);temporary.replace(surface.launch)
                    elif value.get('action')=='button' and isinstance(value.get('key'),str) and len(value['key'])<=32:
                        surface.button(value['key'])
                    elif value.get('action')=='text' and isinstance(value.get('text'),str) and len(value['text'])<=256:
                        surface.text(value['text'])
                except (ValueError,OSError):continue
            changed=surface.update();pending.extend(surface.native_buttons())
            state=(surface.active,surface.generation)
            report=(*state,surface.received>0)
            if report!=last_report:
                publish(base/'status.json',json.dumps({'active':state[0],'generation':state[1],
                    'received_frames':surface.received,'consumed_frames':surface.consumed}).encode());last_report=report
            active=base/'control/active'
            if surface.active:
                if not active.exists():publish(active,str(os.getpid()).encode())
            else:active.unlink(missing_ok=True)
            if peer:
                try:
                    if state!=last_state:
                        send(b'OTAS',json.dumps({'active':state[0],'generation':state[1]}).encode());last_state=state
                    while pending:send(b'OTAN',pending[0].encode('ascii'));pending.popleft()
                    if (changed or new_peer) and surface.active and surface.pixels:send(b'OTAD',surface.pixels,1280,720)
                except (OSError,TimeoutError):peer.close();peer=None;last_state=None
            time.sleep(.005 if surface.active else .03)
    finally:
        surface.close()
        if peer:peer.close()
        for node in sockets:node.close()
        for path in (base/'frames.sock',base/'requests.sock',base/'control/ready.json',base/'control/active'):path.unlink(missing_ok=True)

if __name__=='__main__':main()
