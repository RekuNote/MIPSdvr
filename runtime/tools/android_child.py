"""Stream only our owned Wayland output to the existing firmware presenter."""
import collections,json,os,queue,re,signal,socket,subprocess,sys,threading,time
import android_runtime as runtime
from android_apps import Controller,PACKAGE,key_command
from youtube_app import FRAME

def capture_report(reason,*,node,elapsed,received,frames,partial,returncode,stopping,stop_reason,stderr):
    """Bounded operational evidence; never include controls or APK content."""
    tail=[]
    for line in list(stderr)[-6:]:
        tail.append('[private diagnostic line omitted]' if re.search(
            r'token|password|authorization|cookie|https?://',line,re.I) else line[:384])
    return dict(event='ANDROID_CAPTURE',reason=reason,node=str(node),elapsed=round(elapsed,3),
        captured_bytes=received,completed_frames=frames,partial_frame_bytes=partial,
        returncode=returncode,stop_requested=bool(stopping),stop_reason=stop_reason,stderr_tail=tail)

def input_command(value):
    """Allow bounded app input argv; native destination keys map to no argv."""
    if not isinstance(value,dict):return None
    if value.get('action')=='button':return key_command(value.get('key'))
    if value.get('action')=='text':
        text=value.get('text')
        # Waydroid's lxc helper extends lxc-attach argv directly, with no shell
        # expansion. Printable ASCII punctuation remains a literal argument.
        # Unicode composition remains available through Android's own IME.
        if isinstance(text,str) and 0<len(text)<=256 and all(32<=ord(c)<127 for c in text):
            return ['waydroid','shell','--','input','text',text.replace(' ','%s')]
    return None

def input_sequence(value):
    command=input_command(value)
    if command is None:return []
    if value.get('action')!='text' or '%s' not in value['text']:return [command]
    # Android's input text treats %s as a space. Preserve a literal password
    # sequence by sending '%' and 's' in separate argv calls, not escaping it
    # through a shell or silently changing the user's input.
    result=[]
    for part in re.split('(%s)',value['text']):
        chunks=('%','s') if part=='%s' else (part,)
        for chunk in chunks:
            if chunk:result.append(['waydroid','shell','--','input','text',chunk.replace(' ','%s')])
    return result

def main(package):
    setup=package=='--setup'
    if not setup and (not isinstance(package,str) or not PACKAGE.fullmatch(package)):raise ValueError('Invalid Android application')
    target=socket.socket(fileno=int(os.environ['OPENTIVO_ANDROID_FRAME_FD']))
    stopping=threading.Event();requests=queue.Queue(maxsize=64)
    capture=None;launched=False;resumed=False;owned_session=None
    stop_reason=None
    def quit(signum,*_):
        nonlocal stop_reason
        stop_reason='signal-'+str(signum);stopping.set()
    signal.signal(signal.SIGTERM,quit);signal.signal(signal.SIGINT,quit)
    try:
        runtime.start_session();state=runtime.session_state()
        if state is None:raise RuntimeError('Android session is not ready')
        owned_session=(state['pid'],state['start'])
        if stopping.is_set():return
        controller=Controller(runner=runtime.run,probe=runtime.capabilities)
        with controller.registry.locked():
            resumed=runtime.unfreeze_session(expected_session=owned_session)
            if not resumed:raise RuntimeError('Android session changed before launch')
            if stopping.is_set():return
            # Track the attempt too: Waydroid can launch and report a later error.
            if setup:runtime.open_setup(expected_session=owned_session)
            else:launched=True;controller.launch(package,presentation_ready=True,expected_session=owned_session)
        if stopping.is_set():return
        def controls():
            nonlocal stop_reason
            while not stopping.is_set():
                line=sys.stdin.buffer.readline(8193)
                if not line or len(line)>8192:
                    stop_reason='input-eof' if not line else 'input-limit';stopping.set();break
                try:
                    value=json.loads(line)
                    if isinstance(value,dict) and value.get('action')=='quit':
                        stop_reason='requested-quit';stopping.set();break
                    if input_command(value):requests.put_nowait(value)
                except (ValueError,queue.Full):continue
        def inputs():
            while not stopping.is_set():
                try:value=requests.get(timeout=.2)
                except queue.Empty:continue
                try:
                    for argv in input_sequence(value):
                        if stopping.is_set():break
                        runtime.run(argv,timeout=3)
                except (OSError,RuntimeError,subprocess.TimeoutExpired):pass
        threading.Thread(target=controls,daemon=True).start();threading.Thread(target=inputs,daemon=True).start()
        command=runtime.user_command(['gst-launch-1.0','-q','pipewiresrc','target-object='+state['node'],
            'always-copy=true','do-timestamp=true','!','queue','max-size-buffers=1','leaky=downstream',
            '!','videoconvert','!','video/x-raw,format=BGRA,width=1280,height=720',
            '!','fdsink','fd=1','sync=false'])
        capture=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        began=time.monotonic();received=completed=0;stderr=collections.deque(maxlen=6)
        def diagnostics(reason,partial=0):
            print(json.dumps(capture_report(reason,node=state['node'],elapsed=time.monotonic()-began,
                received=received,frames=completed,partial=partial,returncode=capture.poll(),
                stopping=stopping.is_set(),stop_reason=stop_reason,stderr=stderr)),file=sys.stderr,flush=True)
        def drain_stderr():
            try:
                for line in iter(lambda:capture.stderr.readline(1024),b''):
                    stderr.append(line.decode('utf-8',errors='replace').strip())
            except (OSError,ValueError):pass
        stderr_reader=threading.Thread(target=drain_stderr,daemon=True);stderr_reader.start()
        diagnostics('started')
        def stop_capture():
            stopping.wait()
            if capture.poll() is None:capture.terminate()
            try:target.shutdown(socket.SHUT_RDWR)
            except OSError:pass
        threading.Thread(target=stop_capture,daemon=True).start()
        size=1280*720*4
        while not stopping.is_set():
            frame=bytearray()
            while len(frame)<size and not stopping.is_set():
                block=capture.stdout.read(size-len(frame))
                if not block:
                    try:capture.wait(timeout=.3)
                    except subprocess.TimeoutExpired:pass
                    stderr_reader.join(timeout=.1);diagnostics('stdout-eof',len(frame))
                    if stopping.is_set():break
                    raise EOFError('Android frame capture stopped')
                received+=len(block)
                frame.extend(block)
            if len(frame)==size:
                target.sendall(FRAME.pack(b'OTAD',1280,720,size));target.sendall(frame)
                completed+=1
                if completed==1:diagnostics('first-frame')
    finally:
        stopping.set();target.close()
        if capture:
            if capture.poll() is None:capture.terminate()
            try:capture.wait(timeout=3)
            except subprocess.TimeoutExpired:capture.kill();capture.wait()
            if capture.stdout:capture.stdout.close()
            stderr_reader.join(timeout=.2);diagnostics('closed')
            if capture.stderr:capture.stderr.close()
        if launched:
            try:
                with controller.registry.locked():runtime.stop_package(package,expected_session=owned_session)
            except (OSError,RuntimeError,subprocess.TimeoutExpired):pass
        elif resumed:
            try:
                with controller.registry.locked():runtime.freeze_session(expected_session=owned_session)
            except (OSError,RuntimeError,subprocess.TimeoutExpired):pass

if __name__=='__main__':main(sys.argv[1])
