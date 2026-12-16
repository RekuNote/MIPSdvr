"""Titles, not torrent names, for the Torrents screens.

Jackett searches the owner's indexers, Radarr and Sonarr say which film or
series a release is, Transmission downloads it, and Radarr or Sonarr files the
finished result for the local Jellyfin. Nothing is searched or downloaded
unless somebody chose it on the TV.
"""
import base64
import json
import os
import re
import tempfile
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError
from urllib.parse import urlsplit,parse_qs
from urllib.request import HTTPRedirectHandler,ProxyHandler,Request,build_opener

from torrents_setup import KINDS,MAX_ACTIVE,PORTS,RESERVE,TorrentsError,atomic

MOVIES,SHOWS=2000,5000
CACHE_SECONDS=900
EPISODE=re.compile(r'(?i)\bs(\d{1,2})[ ._-]?e(\d{1,3})\b|\b(\d{1,2})x(\d{2,3})\b')
SEASON=re.compile(r'(?i)\bs(\d{1,2})\b|\bseason[ ._-]?(\d{1,2})\b|\bcomplete series\b')
YEAR=re.compile(r'(?<!\d)(19[0-9]{2}|20[0-9]{2})(?!\d)')
NOISE=re.compile(r'(?i)\b(2160p|1080p|1080i|720p|576p|480p|4k|uhd|hdr\d*|web[- .]?(dl|rip)|blu-?ray|b[dr]rip|dvd(rip|\d)?|hdtv|x26[45]|h[ .]?26[45]|hevc|av1|xvid|aac|ac3|dts|remux|proper|repack|extended|unrated|multi)\b')
QUALITY=(('2160p',r'2160p|\b4k\b|\buhd\b'),('1080p',r'1080[pi]'),('720p',r'720p'),('576p',r'576p'),('480p',r'480p|dvd|xvid'))


def words(text):
    text=unicodedata.normalize('NFKD',str(text or '')).encode('ascii','ignore').decode().lower().replace('&',' and ')
    return ' '.join(word for word in re.sub(r"[^a-z0-9]+",' ',text.replace("'",'')).split() if word not in ('the','a','an'))


def parse(name):
    """(title words, year or None, season or None, episode or None) of a release name."""
    clean=re.sub(r'[._]+',' ',str(name or ''));clean=re.sub(r'^\s*(\[[^\]]*\]|www\S+\s*-?)\s*','',clean)
    episode=EPISODE.search(clean);season=SEASON.search(clean);cut=[match.start() for match in (episode,season,NOISE.search(clean)) if match]
    year=next((match for match in reversed(list(YEAR.finditer(clean))) if match.start()>0),None)
    if year:cut.append(year.start())
    title=re.sub(r'[\(\[\{].*$','',clean[:min(cut)] if cut and min(cut)>0 else clean)
    numbers=[int(value) for value in (episode.groups() if episode else ()) if value]
    return (words(title),int(year[1]) if year else None,numbers[0] if numbers else int(next((v for v in season.groups() if v),0)) if season else None,
            numbers[1] if numbers else None)


def quality(name):return next((label for label,pattern in QUALITY if re.search(pattern,str(name),re.I)),'')


def poster(row):
    for image in row.get('images') or []:
        url=image.get('remoteUrl') or ''
        if image.get('coverType')=='poster' and url.startswith('https://'):return url
    return ''


def describe(app,row):
    """The details that the TV shows for a film or series."""
    ratings=row.get('ratings') or {};score=(ratings.get('imdb') or ratings.get('tmdb') or {}).get('value') if app=='radarr' else ratings.get('value')
    return dict(key=f"{app}:{row['tmdbId' if app=='radarr' else 'tvdbId']}",type='Movie' if app=='radarr' else 'Series',title=row['title'],year=row.get('year') or None,
                overview=row.get('overview') or '',poster=poster(row),genres=list(row.get('genres') or [])[:5],minutes=int(row.get('runtime') or 0),
                rating=row.get('certification') or '',score=round(float(score or 0),1),imdb=row.get('imdbId') or '')


class KeepMagnet(HTTPRedirectHandler):
    def redirect_request(self,request,fp,code,message,headers,url):
        if url.startswith('magnet:'):raise HTTPError(url,code,'magnet',headers,fp)
        return super().redirect_request(request,fp,code,message,headers,url)


class Catalog:
    def __init__(self,manager,clock=time.time,start=True):
        self.manager=manager;self.clock=clock;self.lock=threading.RLock();self.titles={};self.found={};self.path=manager.state/'jobs.json';self.share_pending=False
        try:self.jobs=json.loads(self.path.read_text())
        except (OSError,ValueError):self.jobs={}
        self.share_pending=any(job.get('done') for job in self.jobs.values())
        self.search_cache={};self.metadata_cache={}
        if start:threading.Thread(target=self.follow,name='Torrents progress',daemon=True).start()

    def save(self):atomic(self.path,json.dumps(self.jobs))
    def service(self,name):return self.manager.service(name)

    # ---- searching --------------------------------------------------------
    def releases_for(self,query,category=None,timeout=90):
        rows=self.service('jackett').call('indexers/all/results',timeout=timeout,Query=query,**{'Category[]':[category] if category else [MOVIES,SHOWS]}).get('Results') or []
        result=[]
        for row in rows:
            # The file includes piece hashes and web seeds. A magnet alone
            # cannot bootstrap a web-seed-only torrent without a metadata peer.
            link=row.get('Link') or row.get('MagnetUri')
            if not link or not row.get('Title'):continue
            seeders=max(0,int(row.get('Seeders') or 0));peers=row.get('Peers');leechers=row.get('Leechers')
            if leechers is None and peers is not None:leechers=max(0,int(peers)-seeders)
            result.append(dict(name=str(row['Title'])[:300],link=link,magnet=row.get('MagnetUri'),size=int(row.get('Size') or 0),seeders=seeders,leechers=leechers,
                               tmdb=str(row.get('TMDb') or ''),tvdb=str(row.get('TVDBId') or ''),imdb=str(row.get('Imdb') or ''),
                               indexer=str(row.get('Tracker') or '')[:60],show=any(SHOWS<=int(value)<SHOWS+1000 for value in row.get('Category') or []),
                               movie=any(MOVIES<=int(value)<MOVIES+1000 for value in row.get('Category') or [])))
        return result

    def lookup(self,app,term):
        key=app,term.casefold()
        with self.lock:cached=self.metadata_cache.get(key)
        if cached and self.clock()-cached[0]<CACHE_SECONDS:return cached[1]
        try:rows=self.service(app).call(('movie' if app=='radarr' else 'series')+'/lookup',term=term,timeout=8)
        except TorrentsError:return cached[1] if cached else []
        if rows:
            with self.lock:
                if len(self.metadata_cache)>500:self.metadata_cache.clear()
                self.metadata_cache[key]=(self.clock(),rows)
        return rows

    def search(self,query):
        query=' '.join(str(query).split())[:120]
        if len(query)<2:return []
        with self.lock:cached=self.search_cache.get(query.casefold())
        if cached and self.clock()-cached[0]<(90 if cached[1] else 10):return cached[1]
        if not self.manager.indexers():raise TorrentsError('Add an indexer in Settings, Torrents first.')
        answers={};jobs=[threading.Thread(target=lambda name=name,work=work:answers.__setitem__(name,work())) for name,work in (
            ('releases',lambda:self.releases_for(query)),('radarr',lambda:self.lookup('radarr',query)),('sonarr',lambda:self.lookup('sonarr',query)))]
        for job in jobs:job.start()
        for job in jobs:job.join()
        if 'releases' not in answers:
            if cached and self.clock()-cached[0]<CACHE_SECONDS:return cached[1]
            raise TorrentsError('The indexers are not answering.')
        known=[];result=[]
        for app in KINDS:
            for row in answers.get(app) or []:
                names={words(row.get('title')),words(row.get('originalTitle'))}|{words(other.get('title')) for other in row.get('alternateTitles') or []}
                known.append((app,row,names-{''}))
        # Encore searches unfinished words on every key. Some indexers only
        # match whole words. Verify at most two matching metadata suggestions
        # against those indexers; never list metadata without a real release.
        wanted=words(query)
        if len(wanted)>=3 and not any(self.match(r,known) for r in answers['releases']):
            candidates=[];seen_titles=set()
            for app,row,names in known:
                identity=app,row.get('tmdbId' if app=='radarr' else 'tvdbId')
                if identity in seen_titles or not any(wanted in name for name in names):continue
                seen_titles.add(identity);candidates.append((app,row['title']))
                if len(candidates)==2:break
            def verify(task):
                app,title=task
                try:return self.releases_for(title,MOVIES if app=='radarr' else SHOWS,timeout=12)
                except TorrentsError:return []
            if candidates:
                with ThreadPoolExecutor(max_workers=2) as pool:
                    for releases in pool.map(verify,candidates):answers['releases'].extend(releases)
                answers['releases']=list({(r['name'],r['size'],r['indexer']):r for r in answers['releases']}.values())
        # A short keyboard prefix returns different metadata suggestions from
        # the titles an indexer found. Resolve the actual release identities,
        # rather than discarding every title absent from those suggestions.
        unresolved=[];seen=set()
        for release in sorted(answers['releases'],key=lambda r:-r['seeders']):
            if self.match(release,known):continue
            name,year,season,_=parse(release['name'])
            app=self.release_app(release,season)
            direct=release.get('tvdb' if app=='sonarr' else 'tmdb')
            term=('tvdb:' if app=='sonarr' else 'tmdb:')+direct if direct and direct.isdigit() else name
            identity=app,term
            if identity in seen or not name or len(name.split())>14:continue
            seen.add(identity);unresolved.append(identity)
            if len(unresolved)>=4:break
        if unresolved:
            with ThreadPoolExecutor(max_workers=4) as pool:
                for (app,_),found in zip(unresolved,pool.map(lambda task:self.lookup(*task),unresolved)):
                    for row in found:
                        names={words(row.get('title')),words(row.get('originalTitle'))}|{words(v.get('title')) for v in row.get('alternateTitles') or []}
                        known.append((app,row,names-{''}))
        groups={}
        for release in answers['releases']:
            match=self.match(release,known)
            if match:groups.setdefault(match,[]).append(release)
        with self.lock:
            self.found={key:value for key,value in self.found.items() if self.clock()-value[0]<CACHE_SECONDS}
            for app,row,names in known:
                detail=describe(app,row)
                if detail['key'] not in groups:continue
                if wanted and not any(wanted in name for name in names):continue
                releases=sorted(groups[detail['key']],key=lambda item:-item['seeders']);self.titles[detail['key']]=row;self.found[detail['key']]=(self.clock(),releases)
                result.append(dict(detail,releases=len(releases),seeders=releases[0]['seeders']))
        # The closest name first, then what most people share.
        wanted=words(query);result=sorted({r['key']:r for r in result}.values(),key=lambda row:(words(row['title'])!=wanted,-row['seeders']))
        with self.lock:
            if not result and cached and self.clock()-cached[0]<CACHE_SECONDS:return cached[1]
            if len(self.search_cache)>100:self.search_cache.clear()
            self.search_cache[query.casefold()]=(self.clock(),result)
        return result

    @staticmethod
    def release_app(release,season):
        # Some general video indexers return BOTH Movie and TV categories.
        # A TV category alone is useful; a mixed category is not proof of TV.
        return 'sonarr' if season is not None or release.get('tvdb') or release.get('show') and not release.get('movie') else 'radarr'

    @staticmethod
    def match(release,known):
        """The film or series a release belongs to, or None when unsure."""
        title,year,season,_=parse(release['name']);app=Catalog.release_app(release,season)
        direct=release.get('tvdb' if app=='sonarr' else 'tmdb')
        if direct:
            exact=next((row for kind,row,_ in known if kind==app and str(row.get('tvdbId' if app=='sonarr' else 'tmdbId'))==direct),None)
            if exact:return describe(app,exact)['key']
        options=[(row,names) for kind,row,names in known if kind==app and title in names]
        if not options:return None
        if year:
            near=[pair for pair in options if abs(int(pair[0].get('year') or 0)-year)<=1]
            if near:options=near
            elif app=='radarr':return None
        # Two films of one name without a year: do not guess.
        elif app=='radarr' and len(options)>1:return None
        return describe(app,options[0][0])['key']

    def title(self,key):
        app,_,number=str(key).partition(':')
        if app not in KINDS or not number.isdigit():raise TorrentsError('Choose a title from the list.')
        with self.lock:row=self.titles.get(key)
        if row is None:
            found=self.lookup(app,('tmdb:' if app=='radarr' else 'tvdb:')+number)
            if not found:raise TorrentsError('That title is not available now.')
            row=found[0]
            with self.lock:self.titles[key]=row
        return app,row

    def releases(self,key):
        app,row=self.title(key)
        with self.lock:cached=self.found.get(key)
        if not cached or self.clock()-cached[0]>=CACHE_SECONDS:
            names={words(row['title']),words(row.get('originalTitle'))}|{words(other.get('title')) for other in row.get('alternateTitles') or []}
            rows=[item for item in self.releases_for(f"{row['title']} {row.get('year') or ''}".strip() if app=='radarr' else row['title'],MOVIES if app=='radarr' else SHOWS)
                  if self.match(item,[(app,row,names-{''})])==key]
            cached=(self.clock(),sorted(rows,key=lambda item:-item['seeders']))
            with self.lock:self.found[key]=cached
        result=[]
        for number,item in enumerate(cached[1][:60]):
            _,_,season,episode=parse(item['name'])
            result.append(dict(id=number,name=item['name'],quality=quality(item['name']),size=item['size'],seeders=item['seeders'],leechers=item.get('leechers'),indexer=item['indexer'],season=season,episode=episode))
        return dict(describe(app,row),versions=result)

    # ---- downloading ------------------------------------------------------
    def active(self):return [job for job in self.jobs.values() if not job.get('done')]

    def add_title(self,app,row):
        """The title's entry in Radarr or Sonarr, without any automatic search."""
        api=self.service(app);kind='movie' if app=='radarr' else 'series';number='tmdbId' if app=='radarr' else 'tvdbId'
        have=next((item for item in api.call(kind,**{number:row[number]}) if item.get(number)==row[number]),None)
        profiles=api.call('qualityprofile');wanted=self.manager.values.get('movie_profile' if app=='radarr' else 'show_profile')
        profile=next((item['id'] for item in profiles if item['id']==wanted),profiles[0]['id'] if profiles else None)
        if profile is None:raise TorrentsError('Choose a quality profile in Settings first.')
        if have:
            if have.get('qualityProfileId')!=profile:
                api.call(kind+'/'+str(have['id']),'PUT',dict(have,qualityProfileId=profile))
            return have['id']
        body=dict(row,qualityProfileId=profile,rootFolderPath=str(self.manager.state/'media'/KINDS[app]),monitored=False)
        body.pop('id',None)
        body.update(dict(minimumAvailability='announced',addOptions=dict(monitor='none',searchForMovie=False)) if app=='radarr' else
                    dict(seasonFolder=True,addOptions=dict(monitor='none',searchForMissingEpisodes=False,searchForCutoffUnmetEpisodes=False)))
        return api.call(kind,'POST',body)['id']

    def torrent(self,link,magnet=None):
        """Arguments for Transmission from a magnet link or Jackett's own file link."""
        def fallback():
            # This alternate belongs to the same selected indexer result;
            # never resolve an arbitrary URL supplied by a Desktop client.
            if isinstance(magnet,str) and len(magnet)<=16384 and not any(c in magnet for c in '\r\n'):
                parsed=urlsplit(magnet)
                if parsed.scheme=='magnet' and not parsed.netloc and any(
                        re.fullmatch(r'urn:btih:(?:[0-9a-fA-F]{40}|[A-Za-z2-7]{32})',xt)
                        for xt in parse_qs(parsed.query).get('xt',[])):
                    return dict(filename=magnet)
            raise TorrentsError('The indexer did not provide that torrent. Refresh and choose another version.') from None
        if link.startswith('magnet:?'):return dict(filename=link)
        place=urlsplit(link)
        if place.scheme!='http' or place.hostname not in ('127.0.0.1','localhost') or place.port!=PORTS['jackett']:return fallback()
        try:
            with build_opener(ProxyHandler({}),KeepMagnet()).open(Request(link),timeout=60) as response:data=response.read((10<<20)+1)
        except HTTPError as error:
            if str(error.url).startswith('magnet:'):return dict(filename=error.url)
            return fallback()
        except OSError:return fallback()
        if not data.startswith(b'd') or len(data)>10<<20:return fallback()
        return dict(metainfo=base64.b64encode(data).decode())

    def download(self,key,id,expected=None):
        app,row=self.title(key);self.releases(key)
        with self.lock:
            rows=self.found[key][1]
            if type(id) is not int or not 0<=id<len(rows):raise TorrentsError('Choose a version from the list.')
            if len(self.active())>=MAX_ACTIVE:raise TorrentsError(f'{MAX_ACTIVE} torrents are already downloading. Wait for one to finish.')
            release=rows[id]
            if expected is not None:
                from desktop_torrents import Torrents
                if expected!=Torrents.selection(release):raise TorrentsError('The release list changed. Refresh and choose a version again.')
            if os.statvfs(self.manager.state).f_bavail*os.statvfs(self.manager.state).f_frsize<release['size']+RESERVE:raise TorrentsError('There is not enough free space for that version.')
            arguments=self.torrent(release['link'],release.get('magnet'));entry=self.add_title(app,row)
            answer=self.service('transmission').rpc('torrent-add',**arguments,**{'download-dir':str(self.manager.state/'downloads'/KINDS[app])})
            added=answer.get('torrent-added') or answer.get('torrent-duplicate')
            if not added:raise TorrentsError('The torrent client refused that release.')
            self.jobs[added['hashString']]=dict(key=key,app=app,entry=entry,download_id=added['hashString'],name=release['name'],size=release['size'],indexer=release['indexer'],added=self.clock(),
                                                detail=describe(app,row),done=False);self.save()
        print('OPENTIVO_TORRENT_STARTED',flush=True);return dict(ok=True,title=row['title'])

    def progress(self):
        with self.lock:jobs={key:dict(job) for key,job in self.jobs.items() if not job.get('done')}
        if not jobs:return []
        live={row['hashString']:row for row in self.service('transmission').rpc('torrent-get',ids=list(jobs),
              fields=['hashString','percentDone','rateDownload','eta','status','errorString','peersConnected','totalSize','metadataPercentComplete'])['torrents']}
        result=[]
        for key,job in jobs.items():
            row=live.get(key) or {};part=row.get('percentDone')
            state=('problem' if job.get('problem') or row.get('errorString') else 'unknown' if not row else 'paused' if job.get('paused') or row.get('status')==0 else 'filing' if part is not None and part>=1 else 'unknown' if part is None else 'starting' if not row.get('peersConnected') and not part else 'downloading')
            _,_,season,episode=parse(job['name'])
            result.append(dict(job['detail'],id=key,name=job['name'],indexer=job['indexer'],percent=int(part*100) if part is not None else None,rate=row.get('rateDownload'),eta=row.get('eta') if (row.get('eta') or 0)>=0 else None,
                               size=row.get('totalSize') or job['size'],peers=row.get('peersConnected'),state=state,message=job.get('problem') or ('The torrent client reported a problem with this download.' if row.get('errorString') else ''),
                               season=season,episode=episode,added=job['added']))
        return sorted(result,key=lambda row:row['added'])

    def pause(self,id):
        return self.set_paused(id,True)

    def resume(self,id):
        return self.set_paused(id,False)

    def set_paused(self,id,paused):
        with self.lock:
            if id not in self.jobs or self.jobs[id].get('done'):raise TorrentsError('Choose a current download.')
            self.service('transmission').rpc('torrent-stop' if paused else 'torrent-start',ids=[id])
            self.jobs[id]['paused']=paused;self.save();return dict(ok=True)

    def cancel(self,id):
        with self.lock:
            if id not in self.jobs or self.jobs[id].get('done'):raise TorrentsError('That download has already finished.')
            self.service('transmission').rpc('torrent-remove',ids=[id],**{'delete-local-data':True});self.jobs.pop(id);self.save();return dict(ok=True)

    def finished(self):
        """What is on the disk, newest first, with its real details."""
        result=[]
        for row in self.service('radarr').call('movie'):
            if row.get('hasFile'):
                file=row.get('movieFile') or {};result.append(dict(describe('radarr',row),entry=row['id'],path=file.get('path') or row['path'],size=row.get('sizeOnDisk') or 0,added=file.get('dateAdded') or ''))
        for row in self.service('sonarr').call('series'):
            count=(row.get('statistics') or {}).get('episodeFileCount') or 0
            if count:result.append(dict(describe('sonarr',row),entry=row['id'],path=row['path'],episodes=count,size=row['statistics'].get('sizeOnDisk') or 0,added=row.get('added') or ''))
        names={}
        for job in self.jobs.values():names.setdefault(job['key'],[]).append(job['name'])
        return sorted((dict(row,names=names.get(row['key'],[])) for row in result),key=lambda row:row['added'],reverse=True)

    def remove(self,key):
        """Delete a finished title and its files."""
        app,row=self.title(key);number='tmdbId' if app=='radarr' else 'tvdbId';kind='movie' if app=='radarr' else 'series';api=self.service(app)
        for item in api.call(kind,**{number:row[number]}):
            if item.get(number)==row[number]:api.call(f"{kind}/{item['id']}",'DELETE',deleteFiles='true')
        with self.lock:
            for name in [name for name,job in self.jobs.items() if job['key']==key and job.get('done')]:
                self.service('transmission').rpc('torrent-remove',ids=[name],**{'delete-local-data':True});self.jobs.pop(name)
            self.save()
        self.share();return dict(ok=True)

    # ---- filing -----------------------------------------------------------
    def follow(self):
        while True:
            try:
                if self.manager.ready() and self.manager.values.get('enabled'):
                    if self.jobs:self.step()
                    if self.share_pending:self.share()
            except TorrentsError:pass
            except Exception as error:print('OPENTIVO_TORRENTS_FOLLOW '+type(error).__name__,flush=True)
            time.sleep(15)

    def step(self):
        rows=self.service('transmission').rpc('torrent-get',ids=list(self.jobs),fields=['hashString','percentDone','downloadDir','name','isFinished','leftUntilDone','metadataPercentComplete'])['torrents']
        for row in rows:
            job=self.jobs.get(row['hashString'])
            if job is None:continue
            if job.get('done'):
                # Shared back as much as was received: the filed copy remains.
                if row.get('isFinished'):self.service('transmission').rpc('torrent-remove',ids=[row['hashString']],**{'delete-local-data':True})
            elif row['percentDone']>=1 and not row['leftUntilDone'] and row['metadataPercentComplete']>=1 and not job.get('problem'):
                job['download_id']=row['hashString']
                problem=self.file(job,os.path.join(row['downloadDir'],row['name']))
                with self.lock:
                    job.update(dict(problem=problem) if problem else dict(done=True,finished=self.clock()));self.save()
                print('OPENTIVO_TORRENT_'+('NOT_FILED' if problem else 'FILED'),flush=True)
                if not problem:self.share()

    def file(self,job,folder):
        """Let Radarr or Sonarr name and place the video files; '' when done."""
        if job['app']=='radarr':
            from pathlib import Path
            # Downloaded files sometimes have a plain name with no year.
            # Give Arr a temporary hardlink named from the chosen metadata;
            # preserve the original torrent files for verification/seeding.
            source=Path(folder).resolve();root=(self.manager.state/'downloads').resolve()
            if not source.is_relative_to(root):return 'The downloaded files are outside the download folder.'
            candidates=[p for p in ([source] if source.is_file() else source.rglob('*'))
                        if p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(root)
                        and p.suffix.lower() in ('.mp4','.mkv','.avi','.mov','.m4v','.mpg','.mpeg','.ts','.m2ts','.webm')
                        and not re.search(r'(?i)\b(sample|trailer|extras?)\b',p.stem)]
            if not candidates:return 'No playable video was found in this torrent.'
            source=max(candidates,key=lambda p:p.stat().st_size)
            movie=self.service('radarr').call('movie/'+str(job['entry']))
            name=re.sub(r'[/\\\x00-\x1f]',' ',movie['title']).strip()[:180]
            if movie.get('year'):name+=' ('+str(movie['year'])+')'
            with tempfile.TemporaryDirectory(prefix='import-',dir=root) as stage:
                stat=source.stat();os.chown(stage,stat.st_uid,stat.st_gid)
                os.link(source,os.path.join(stage,name+source.suffix.lower()))
                return self._file(job,stage)
        return self._file(job,folder)

    def _file(self,job,folder):
        app=job['app'];api=self.service(app);owner='movieId' if app=='radarr' else 'seriesId';chosen=[]
        # Owner without downloadId scans the destination library. A torrent
        # manually added to Transmission may not be tracked by Arr at all.
        rows=api.call('manualimport',folder=folder,filterExistingFiles='false',timeout=180)
        rows=[row for row in rows if not re.search(r'(?i)\b(sample|trailer|extras?)\b',os.path.basename(row['path']))]
        if app=='radarr':
            # A film torrent can carry the same film in several encodings.
            rows=sorted(rows,key=lambda row:-(row.get('size') or 0))[:1]
        for row in rows:
            if not row.get('quality'):continue
            body=dict(path=row['path'],quality=row['quality'],languages=row.get('languages') or [],releaseGroup='',downloadId='',**{owner:job['entry']})
            if app=='sonarr':
                episodes=[item['id'] for item in row.get('episodes') or []]
                if not episodes:continue
                body.update(episodeIds=episodes)
            chosen.append(body)
        if not chosen:return 'No playable video was found in this torrent.'
        command=api.call('command','POST',dict(name='ManualImport',files=chosen,importMode='copy'));deadline=time.monotonic()+1800
        while command.get('status') not in ('completed','failed','aborted'):
            if time.monotonic()>deadline:return 'The finished files could not be filed.'
            time.sleep(2);command=api.call(f"command/{command['id']}")
        entry=api.call(('movie/' if app=='radarr' else 'series/')+str(job['entry']))
        filed=entry.get('hasFile') if app=='radarr' else (entry.get('statistics') or {}).get('episodeFileCount')
        return '' if filed else 'The finished files could not be filed.'

    def share(self):
        """Ask the local Jellyfin to look at the two folders again."""
        try:
            from local_channels import share_media
            self.share_pending=not bool((share_media() or {}).get('shared'))
        except Exception as error:
            self.share_pending=True
            print('OPENTIVO_TORRENTS_SHARE '+type(error).__name__,flush=True)
