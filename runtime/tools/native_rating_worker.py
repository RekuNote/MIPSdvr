"""Session-scoped root worker. Accept bounded metadata, never paths/Tcl/commands."""
import argparse,hashlib,json,os,signal,socket,stat,struct,subprocess,sys,threading,time
from pathlib import Path
from native_rating_metadata import NativeRatingMetadata
from native_rating_queue import MAX_MESSAGE,MAX_REPLY,RatingQueue,TicketStore,encode,session
from native_rating_revision import PreferenceRevision


def address(root,lease):
    # Linux abstract socket avoids long data-root paths and writable parent dirs.
    key=hashlib.sha256((str(Path(root).resolve())+'\0'+session(lease)).encode()).hexdigest()
    return '\0opente3-native-ratings-'+key


def peer_uid(connection):
    return struct.unpack('3i',connection.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1]


def receive(connection,limit,deadline=None):
    parts=[];size=0
    while True:
        if deadline is not None:
            remaining=deadline-time.monotonic()
            if remaining<=0:raise socket.timeout('message deadline')
            connection.settimeout(remaining)
        chunk=connection.recv(min(4096,limit+1-size))
        if not chunk:raise ValueError('incomplete message')
        parts.append(chunk);size+=len(chunk)
        if size>limit:raise ValueError('message size')
        if b'\n' in chunk:
            raw=b''.join(parts)
            if not raw.endswith(b'\n') or b'\n' in raw[:-1]:raise ValueError('message framing')
            return json.loads(raw[:-1])


def root_directory(path):
    path=Path(path)
    if path.is_symlink():raise RuntimeError('root worker state symlink')
    path.mkdir(mode=0o700,exist_ok=True)
    info=path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid!=0 or info.st_mode&0o077:raise RuntimeError('root worker state ownership')
    return path


def execute_owned(script,*,timeout,session_id,root):
    # Dedicated process group contains only this fixed runner and its own
    # nsenter/qemu children. An uncertain timeout cannot orphan a live writer.
    child=subprocess.Popen([sys.executable,str(Path(__file__).with_name('native_rating_tcl.py')),
        str(script),str(Path(root).resolve()),session(session_id),str(timeout)],
        stdout=subprocess.PIPE,stderr=subprocess.STDOUT,start_new_session=True)
    def kill_owned():
        try:os.killpg(child.pid,signal.SIGKILL)
        except ProcessLookupError:pass
    try:
        try:output,_=child.communicate(timeout=timeout+2)
        except subprocess.TimeoutExpired:
            kill_owned();child.communicate(timeout=2);raise
        if child.returncode:
            kill_owned()
            raise RuntimeError('Native rating Tcl runner failed')
        if len(output)>1<<20:raise RuntimeError('Native rating Tcl output bound')
        return output.decode('utf-8')
    finally:
        if child.poll() is None:
            kill_owned();child.communicate(timeout=2)


def serve(root,lease,uid,stop):
    lease=session(lease)
    base=root_directory('/run/opente3-native-ratings')
    base=root_directory(base/hashlib.sha256(str(Path(root).resolve()).encode()).hexdigest())
    base=root_directory(base/lease)
    metadata=NativeRatingMetadata(root,state_root=base/'metadata',
        executor=lambda script,**kwargs:execute_owned(script,root=root,**kwargs))
    preferences=PreferenceRevision(Path(root)/'linuxfs/runtime/db')
    work=RatingQueue(lease,metadata.program,metadata.lease,TicketStore(base/'tickets'),revision=preferences.token)
    try:
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as listener:
            listener.bind(address(root,lease));listener.listen(8);listener.settimeout(.2)
            print('OPENTE3_NATIVE_RATINGS_READY session='+lease,flush=True)
            while not stop.is_set():
                metadata.lease(lease)
                if not work.thread.is_alive():raise RuntimeError('metadata writer ended')
                try:connection,_=listener.accept()
                except socket.timeout:continue
                with connection:
                    connection.settimeout(.15)
                    try:
                        if peer_uid(connection)!=uid:continue
                        reply=work.handle(receive(connection,MAX_MESSAGE,time.monotonic()+.15))
                    except (ValueError,TypeError,KeyError,UnicodeError):reply={'session':lease,'state':'refused'}
                    except OSError:continue
                    except RuntimeError:break
                    try:
                        raw=encode(reply)+b'\n'
                        if len(raw)>MAX_REPLY:raise ValueError('reply size')
                        connection.sendall(raw)
                    except (OSError,ValueError):pass
    finally:work.close();preferences.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--after-session',default='');parser.add_argument('--not-before',type=int,required=True)
    args=parser.parse_args()
    if sys.platform!='linux' or os.geteuid()!=0:raise RuntimeError('Native rating worker requires host root')
    from setup_linux_translation import data_root
    from linux_host import runtime_account
    from dvr_lineup import _new_session
    root=data_root();uid=runtime_account().pw_uid;stop=threading.Event()
    def stopping(*unused):stop.set()
    signal.signal(signal.SIGTERM,stopping);signal.signal(signal.SIGINT,stopping)
    while not stop.wait(.2):
        lease=_new_session(root,args.after_session,args.not_before)
        if lease:
            try:serve(root,lease,uid,stop)
            except RuntimeError:pass # a changed lease ends this worker's session
            return


if __name__=='__main__':main()
