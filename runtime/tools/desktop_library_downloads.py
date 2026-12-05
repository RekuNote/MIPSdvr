"""PC copies through the existing durable local Downloads implementation."""
from pathlib import Path
from urllib.request import urlopen
from jellyfin_downloads import Downloads
from desktop_library_playback import Client
from desktop_libraries import native_item, identity


class Source:
    def __init__(self,key,bridge=None):
        self.client=Client(key,bridge,native_transport=False);pc,item=self.client.current()
        self.provider_section='pc:'+pc;self.identity=identity(key)
    def item(self,key):
        if identity(key)!=self.identity:raise PermissionError('The PC download identity changed')
        pc,item=self.client.current();return native_item(pc,item)


class PCDownloads(Downloads):
    def __init__(self,key,root=None,bridge=None,external_enabled=None):
        super().__init__(Source(key,bridge),root=root)
        if external_enabled is not None:self.external_enabled=external_enabled
    def queue(self,item):
        if item.get('_server') not in (None,self.source.provider_section):raise PermissionError('The download belongs to another PC')
        return super().queue(self.source.item(item['Id']))
    def sidecars(self,row,client,media):
        # The copy retains embedded tracks. PC indexing exposes no external
        # subtitle path, so no arbitrary sidecar URL is accepted or invented.
        try:
            with urlopen(client.bridge.media_url(row['source_id'],'art'),timeout=8) as response:
                data=response.read(4*1024*1024+1)
                if not response.headers.get_content_type().startswith('image/') or len(data)>4*1024*1024:return
            target=self.folder(row['id'])/'cover.jpg';target.write_bytes(data);target.chmod(0o600)
        except OSError:pass
    def transfer(self,row,client):
        # Client's fixed compatibility URL is served by the paired companion;
        # Downloads retains its full-file/resume/space/cancellation checks.
        super().transfer(row,client)
        latest=self.read(row['id'])
        if latest and latest.get('state')=='failed':
            latest['error']='The PC could not complete the download. Check its connection and retry.';self.save(latest)
