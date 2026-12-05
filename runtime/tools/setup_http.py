"""Private, bounded JSON HTTP for setup; credentials travel over stdin only."""
import base64,io,json,math,os,signal,subprocess,sys,time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request,urlopen

MAX_RESPONSE=8*1024*1024
MAX_REQUEST=1024*1024

class Cancelled(OSError):pass

class AnyCancel:
    def __init__(self,*events):self.events=tuple(event for event in events if event is not None)
    def is_set(self):return any(event.is_set() for event in self.events)
    def wait(self,timeout):
        end=time.monotonic()+max(0,timeout)
        while not self.is_set():
            left=end-time.monotonic()
            if left<=0:return False
            if self.events:self.events[0].wait(min(.05,left))
            else:time.sleep(min(.05,left))
        return True

def _stop(process):
    if process.poll() is None:
        try:
            if os.name=='posix':os.killpg(process.pid,signal.SIGKILL)
            else:process.kill()
        except ProcessLookupError:pass
    try:process.communicate(timeout=1)
    except subprocess.TimeoutExpired:
        process.kill();process.wait(timeout=1)

def _worker_command():return [sys.executable,str(Path(__file__).resolve()),'--worker']

def request_json(url,method='GET',body=None,headers=None,*,timeout=12,deadline=None,cancel=None,limit=MAX_RESPONSE):
    if type(limit) is not int or not 1<=limit<=MAX_RESPONSE:raise ValueError('Invalid response limit')
    if not isinstance(timeout,(int,float)) or not math.isfinite(timeout) or timeout<=0:raise TimeoutError('Setup HTTP deadline reached')
    end=time.monotonic()+timeout
    if deadline is not None:end=min(end,deadline)
    if cancel is not None and cancel.is_set():raise Cancelled('Setup request cancelled')
    left=end-time.monotonic()
    if left<=0:raise TimeoutError('Setup HTTP deadline reached')
    data=json.dumps(body).encode('utf-8') if body is not None else None
    if data is not None and len(data)>MAX_REQUEST:raise ValueError('Setup HTTP body too large')
    request=dict(url=url,method=method,headers=dict(headers or {}),data=base64.b64encode(data).decode('ascii') if data is not None else None,budget=left,limit=limit)
    encoded=json.dumps(request,ensure_ascii=False)
    if len(encoded.encode('utf-8'))>2*MAX_REQUEST:raise ValueError('Setup HTTP request too large')
    process=subprocess.Popen(_worker_command(),stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                             text=True,encoding='utf-8',start_new_session=os.name=='posix')
    first=True
    try:
        while True:
            if cancel is not None and cancel.is_set():raise Cancelled('Setup request cancelled')
            left=end-time.monotonic()
            if left<=0:raise TimeoutError('Setup HTTP deadline reached')
            try:
                output,_=process.communicate(input=encoded if first else None,timeout=min(.05,left));break
            except subprocess.TimeoutExpired:first=False
        if cancel is not None and cancel.is_set():raise Cancelled('Setup request cancelled')
        if process.returncode or len(output)>limit*2+16384:raise OSError('Setup HTTP helper failed')
        try:result=json.loads(output)
        except (ValueError,TypeError):raise OSError('Invalid setup HTTP helper response') from None
        if not isinstance(result,dict):raise OSError('Invalid setup HTTP helper response')
        kind=result.get('kind')
        if kind=='json':return result.get('value')
        if kind=='http':
            try:
                code=int(result['code']);raw=base64.b64decode(result.get('body',''),validate=True)
                if not 100<=code<=599 or len(raw)>limit:raise ValueError()
            except (ValueError,TypeError,KeyError):raise OSError('Invalid setup HTTP error') from None
            raise HTTPError(url,code,'Setup HTTP response',{},io.BytesIO(raw))
        if kind=='value':raise ValueError('Invalid or oversized setup JSON response')
        raise OSError('Setup HTTP request failed')
    finally:_stop(process)

def _perform(request):
    limit=request['limit'];parts=urlsplit(request['url'])
    if parts.scheme not in ('http','https') or not parts.hostname or parts.username is not None or parts.password is not None:raise ValueError()
    data=base64.b64decode(request['data'],validate=True) if request.get('data') is not None else None
    if data is not None and len(data)>MAX_REQUEST:raise ValueError()
    command=Request(request['url'],method=request['method'],data=data,headers=request['headers'])
    try:
        with urlopen(command,timeout=max(.01,float(request['budget']))) as response:
            body=response.read(limit+1)
        if len(body)>limit:raise ValueError()
        return dict(kind='json',value=json.loads(body))
    except HTTPError as error:
        with error:
            body=error.read(limit+1)
        if len(body)>limit:raise ValueError()
        return dict(kind='http',code=error.code,body=base64.b64encode(body).decode('ascii'))

def main():
    if sys.argv[1:]!=['--worker']:raise SystemExit('Internal setup HTTP helper')
    try:
        raw=sys.stdin.buffer.read(2*MAX_REQUEST+1)
        if len(raw)>2*MAX_REQUEST:raise ValueError()
        request=json.loads(raw)
        if not isinstance(request,dict) or type(request.get('limit')) is not int or not 1<=request['limit']<=MAX_RESPONSE:raise ValueError()
        result=_perform(request)
    except (ValueError,TypeError,KeyError):result=dict(kind='value')
    except Exception:result=dict(kind='os')
    sys.stdout.buffer.write(json.dumps(result,ensure_ascii=False,separators=(',',':')).encode('utf-8')+b'\n')
    sys.stdout.buffer.flush()

if __name__=='__main__':main()
