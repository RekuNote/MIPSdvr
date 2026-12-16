"""Keep the selected live HLS rendition and its audio, without probing unused tracks."""
import re,time
from urllib.parse import urljoin
from urllib.request import Request,urlopen
from urllib.error import HTTPError,URLError
ATTR=re.compile(r'([A-Z0-9-]+)=("[^"\r\n]*"|[^,]*)')

def selected_manifest(url,headers,best=False,*,on_media=None):
    deadline=time.monotonic()+5
    for attempt in range(2):
        try:
            with urlopen(Request(url,headers=headers),timeout=max(.01,deadline-time.monotonic())) as response:
                data=response.read(512*1024+1);base=response.geturl()
            break
        except (OSError,URLError) as error:
            if (attempt or time.monotonic()>=deadline or
                isinstance(error,HTTPError) and error.code not in (500,502,503,504)):raise
    if len(data)>512*1024:raise ValueError('HLS playlist exceeds its bounded size')
    text=data.decode('utf-8-sig');lines=text.splitlines()
    if not text.lstrip().startswith('#EXTM3U'):raise ValueError('Not an HLS playlist')
    variants=[]
    for at,line in enumerate(lines):
        if not line.startswith('#EXT-X-STREAM-INF:'):continue
        attrs=dict(ATTR.findall(line.partition(':')[2]))
        target=next((l.strip() for l in lines[at+1:] if l.strip() and not l.startswith('#')),None)
        if target:variants.append((attrs,urljoin(base,target)))
    if not variants:
        # Keep the successful redirect and leaf document. Resolving the entry
        # URL again can select another backend or fail after this fetch worked.
        if on_media is not None:on_media(data,base)
        return None
    # Keep the first video stream, matching the existing map 0:v:0 selection.
    video=[v for v in variants if 'RESOLUTION' in v[0] or re.search(r'(avc|hvc|hev|vp0?[89]|av01|mp4v)',v[0].get('CODECS',''),re.I)]
    candidates=video or variants
    if best:
        # Native DVR recordings: highest BANDWIDTH rendition (source quality;
        # also keeps SCT index entries per 128 KB TiVo clip record low).
        def bandwidth(item):
            try:return int(item[0].get('BANDWIDTH','0'))
            except ValueError:return 0
        candidates=sorted(candidates,key=bandwidth,reverse=True)
    attrs,target=candidates[0];attrs=dict(attrs);result=['#EXTM3U','#EXT-X-VERSION:3']
    audio=attrs.get('AUDIO')
    if audio:
        tracks=[]
        for line in lines:
            if not line.startswith('#EXT-X-MEDIA:'):continue
            values=dict(ATTR.findall(line.partition(':')[2]))
            if values.get('TYPE')=='AUDIO' and values.get('GROUP-ID')==audio:tracks.append(values)
        chosen=next((v for v in tracks if v.get('DEFAULT')=='YES'),tracks[0] if tracks else None)
        if chosen:
            chosen=dict(chosen)
            if 'URI' in chosen:chosen['URI']='"'+urljoin(base,chosen['URI'].strip('"'))+'"'
            result.append('#EXT-X-MEDIA:'+','.join(k+'='+v for k,v in chosen.items()))
        else:attrs.pop('AUDIO',None)
    attrs.pop('SUBTITLES',None);attrs.pop('CLOSED-CAPTIONS',None)
    result+=['#EXT-X-STREAM-INF:'+','.join(k+'='+v for k,v in attrs.items()),target]
    return ('\n'.join(result)+'\n').encode()

class SelectionServer:
    """Private, in-memory manifest; credentials and signed URLs stay off disk."""
    def __init__(self,manifest):
        import secrets,threading
        from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
        self.path='/'+secrets.token_hex(16)+'.m3u8';owner=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_GET(self):
                if self.path!=owner.path:self.send_error(404);return
                self.send_response(200);self.send_header('Content-Type','application/vnd.apple.mpegurl')
                self.send_header('Content-Length',str(len(manifest)));self.send_header('Cache-Control','no-store')
                self.end_headers();self.wfile.write(manifest)
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.url=f'http://127.0.0.1:{self.server.server_port}'+self.path
    def close(self):self.server.shutdown();self.server.server_close()
