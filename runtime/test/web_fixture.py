"""Developer-only browser fixture. No real device, media, accounts or installs."""
import base64,json,sys,tempfile,threading,time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit
from http.server import ThreadingHTTPServer

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from desktop_api import Service

PNG=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jv4sAAAAASUVORK5CYII=')
ID='a'*32;FOLDER='b'*32;APK='c'*32;JOB='d'*32
movie=dict(id=ID,title='Big Buck Bunny',description='A browser test fixture.',type='Movie',art_url='/v1/media/'+ID+'/art',stream_url='/v1/media/'+ID+'/stream',actions_url='/v1/media/'+ID+'/actions',duration_seconds=600)
episodes=[dict(movie,id=f'{n:032x}',title='Example series',episode='Episode '+str(n),type='Episode',season=1 if n<3 else 2,episode_number=n if n<3 else 1,actions_url='/v1/media/'+f'{n:032x}'+'/actions') for n in (1,2,3)]
calls=[];visible=True

class Media:
    def now_playing(self,**kwargs):return dict(item=movie,kind='vod')
    def catalog(self,offset,limit,kind,text,series):return dict(items=episodes if series else [movie],total=3 if series else 1)
    def art(self,identity):return PNG,'image/png'
    def guide(self,start,end):return dict(channels=[dict(id=ID,number='1',name='Example Channel',art_url='/v1/media/'+ID+'/art',programs=[dict(movie,start=start,end=end)])])
    def device_action(self,identity,command='inspect'):
        if command!='inspect':calls.append(dict(action=command,id=identity))
        return dict(play_on_tivo=True,download_to_tivo=True,watchlist_supported=True,in_watchlist=False,wishlist_supported=True)


def inventory(data):return dict(items=[dict(id='youtube',name='YouTube',platform='builtin',visible=visible),dict(id='android:org.example.tv',name='Example TV',package='org.example.tv',platform='android-tv')])
def app_action(data,row):
    global visible
    calls.append(dict(row))
    if row['action']=='visibility':visible=row['visible']
    return dict(ok=True)
def apk_review(data,identity,target):return dict(id=APK,target_id=target,sha256='f'*64,name='Example App',package='org.example.app',developer='org.example.app',version='1.2.3',bytes=64,can_install=True,message='Compatible with this test DVR.')
def start_job(row):calls.append(dict(action='install',**row));return dict(id=JOB,phase='queued',message='Queued')


with tempfile.TemporaryDirectory() as temporary:
    root=Path(temporary)
    activity=SimpleNamespace(status=lambda:dict(schema=1,watching=dict(active=True,available=True,title='Big Buck Bunny',kind='VOD_STREAM',position_seconds=655),recordings=[]))
    service=Service(root/'state',root/'data',media=Media(),activity=activity,version=lambda:dict(version='fixture',release_sequence=1))
    service.info=lambda:dict(schema=1,name='Example OpenTiVo',id='fixture',version='test');service.web.info=service.info;service.ui_theme=lambda:'wine_red';service.busy=lambda:False
    service.web.pairing.arm();service.web.pairing.code='1234'
    service.myshows=SimpleNamespace(page=lambda offset,limit,parent:dict(items=episodes if parent else [dict(id=FOLDER,title='Example series',type='Folder',children_url='/v1/myshows?parent='+FOLDER)],total=3 if parent else 1,pending=False))
    service.torrents=SimpleNamespace(get=lambda action,**kwargs:dict(items=episodes if action=='files' else [dict(key='sonarr:1',title='Example series',type='Series')]) if action in ('finished','files','search') else dict(items=[]),post=lambda action,row:dict(ok=True))
    service.android_jobs=lambda:SimpleNamespace(start=start_job,get=lambda identity:dict(id=JOB,phase='installed',installed=True,message='Installed.'),recent=lambda:dict(items=[]))
    class Handler(service.handler()):
        def upload_android_apk(self):
            self.rfile.read(int(self.headers['Content-Length']));return self.reply(202,dict(id=APK))
        def do_GET(self):
            if self.path=='/test/state':return self.reply(200,dict(calls=calls))
            if self.path=='/test/stop':
                self.reply(200,dict(ok=True));threading.Thread(target=self.server.shutdown,daemon=True).start();return
            return super().do_GET()
    service.display=SimpleNamespace(serve=lambda handler,head:(handler.send_response(200),handler.send_header('Content-Type','image/png'),handler.send_header('Content-Length',str(len(PNG))),handler.end_headers(),None if head else handler.wfile.write(PNG)))
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    Path(sys.argv[1]).write_text(json.dumps(dict(port=server.server_port)))
    with patch('desktop_apps.inventory',inventory),patch('desktop_apps.action',app_action),patch('desktop_apps.details',lambda data,identity:dict(id=identity,name='Example TV',package='org.example.tv',version='1.2.3',permissions=[])),patch('desktop_apps.apk_review',apk_review),patch('tivo_remote.send',lambda keys,**kwargs:calls.append(dict(action='remote',keys=keys))):
        try:server.serve_forever()
        finally:server.server_close();service.pool.shutdown(wait=True)
