"""Expose private file views of a read-only VHD, with a separate bounded COW.

This transports disk sectors only. The original mfsd parses the actual TiVo
filesystem; this module does not replace MFS or synthesize database objects.
"""
import argparse,errno,json,os,platform,sqlite3,stat,sys,time
from pathlib import Path
from inspect_vhd import VHD
from setup_linux_translation import data_root
from linux_host import runtime_account

PAGE=4096

class CowDisk:
    def __init__(self,source,overlay,max_bytes=1024**3):
        self.source=VHD(source);self.max_pages=max_bytes//PAGE
        self.database=sqlite3.connect(overlay)
        self.database.execute('CREATE TABLE IF NOT EXISTS pages (number INTEGER PRIMARY KEY,data BLOB NOT NULL)')
        self.database.execute('CREATE TABLE IF NOT EXISTS metadata (name TEXT PRIMARY KEY,value TEXT NOT NULL)')
        identity=json.dumps({'source':str(Path(source).resolve()),'size':self.source.size,'file_size':Path(source).stat().st_size})
        previous=self.database.execute("SELECT value FROM metadata WHERE name='source'").fetchone()
        if previous and previous[0]!=identity:raise ValueError('Overlay belongs to a different source VHD')
        self.database.execute("INSERT OR IGNORE INTO metadata VALUES ('source',?)",(identity,));self.database.commit()
        count_started=time.monotonic()
        print('OPENTE3_STORAGE_COUNTING_PAGES',flush=True)
        # Each full 4 KiB overlay block occupies at least one SQLite page
        # when the database page size is <= 4 KiB. Counting rows on a cold
        # DVR otherwise reads the entire recording store before mounting.
        self.page_count_is_bound = False
        size = self.database.execute('PRAGMA page_size').fetchone()[0]
        allocated = self.database.execute('PRAGMA page_count').fetchone()[0]
        if size <= PAGE and 65536 < allocated < self.max_pages:
            self.page_count = allocated
            self.page_count_is_bound = True
        else:
            self.count_pages()
        print('OPENTE3_STORAGE_OVERLAY_READY pages='+str(self.page_count)+
              ' upper_bound='+str(int(self.page_count_is_bound))+
              ' count_seconds='+format(time.monotonic()-count_started,'.3f'),flush=True)
        self.read_bytes=0;self.written_bytes=0
    def count_pages(self):
        self.page_count = self.database.execute('SELECT COUNT(*) FROM pages').fetchone()[0]
        self.page_count_is_bound = False

    def read(self,offset,length):
        if offset<0 or length<0 or offset+length>self.source.size:raise ValueError('Read outside virtual disk')
        if not length:return b''
        result=bytearray(self.source.read(offset,length))
        for number,data in self.database.execute('SELECT number,data FROM pages WHERE number BETWEEN ? AND ?',
                                                (offset//PAGE,(offset+length-1)//PAGE)):
            start=max(offset,number*PAGE);end=min(offset+length,(number+1)*PAGE)
            result[start-offset:end-offset]=data[start-number*PAGE:end-number*PAGE]
        self.read_bytes+=length;return bytes(result)
    def write(self,offset,payload):
        if offset<0 or offset+len(payload)>self.source.size:raise ValueError('Write outside virtual disk')
        if not payload:return 0
        first=offset//PAGE;last=(offset+len(payload)-1)//PAGE
        existing={number:data for number,data in self.database.execute('SELECT number,data FROM pages WHERE number BETWEEN ? AND ?',(first,last))}
        added=last-first+1-len(existing)
        if self.page_count_is_bound and self.page_count + added > self.max_pages:
            self.count_pages()
        if self.page_count+added>self.max_pages:raise OSError(errno.ENOSPC,'Private overlay size limit reached')
        with self.database:
            for number in range(first,last+1):
                start=max(offset,number*PAGE);end=min(offset+len(payload),(number+1)*PAGE)
                page=bytearray(existing[number] if number in existing else self.source.read(number*PAGE,PAGE))
                page[start-number*PAGE:end-number*PAGE]=payload[start-offset:end-offset]
                self.database.execute('INSERT OR REPLACE INTO pages VALUES (?,?)',(number,bytes(page)))
        self.page_count+=added;self.written_bytes+=len(payload);return len(payload)
    def close(self):self.database.close();self.source.f.close()

def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('source',type=Path);cli.add_argument('overlay',type=Path);cli.add_argument('mount',type=Path)
    cli.add_argument('--stats',type=Path,required=True)
    cli.add_argument('--max-gib',type=int,default=1,help='overlay cap; native tuner DVR raises it for recordings')
    args=cli.parse_args();data=data_root()
    sys.path.insert(0,str(data/'toolchain/python'))
    os.environ['FUSE_LIBRARY_PATH']=str(data/'toolchain'/platform.machine()/'libfuse.so.2')
    from fuse import FUSE,FuseOSError,Operations
    account=runtime_account();uid,gid=account.pw_uid,account.pw_gid
    disk=CowDisk(args.source,args.overlay,args.max_gib*1024**3);views={'sda':(0,disk.source.size)}
    views.update({f"sda{p['index']}":(p['start']*512,p['sectors']*512) for p in disk.source.partitions()})
    failures={'count':0}
    def failed(path,offset,size,reason):
        failures['count']+=1
        if failures['count']<=20 or failures['count']%1000==0:
            print(f'OPENTE3_STORAGE_WRITE_FAILED path={path} offset={offset} size={size} reason={reason} count={failures["count"]}',flush=True)
    class DiskFiles(Operations):
        def getattr(self,path,fh=None):
            if path=='/':return dict(st_mode=stat.S_IFDIR|0o755,st_nlink=2,st_ino=1,st_uid=uid,st_gid=gid)
            if path[1:] not in views:raise FuseOSError(errno.ENOENT)
            return dict(st_mode=stat.S_IFREG|0o660,st_nlink=1,st_size=views[path[1:]][1],
                        st_ino=list(views).index(path[1:])+2,st_uid=uid,st_gid=gid,st_blksize=512)
        def readdir(self,path,fh):return ['.','..',*views]
        def open(self,path,flags):
            if flags&(os.O_TRUNC|os.O_APPEND):raise FuseOSError(errno.EPERM)
            if path[1:] not in views:raise FuseOSError(errno.ENOENT)
            return 0
        def read(self,path,size,offset,fh):
            base,length=views[path[1:]]
            if offset<0:raise FuseOSError(errno.EINVAL)
            return disk.read(base+min(offset,length),min(size,max(0,length-offset)))
        def write(self,path,payload,offset,fh):
            base,length=views[path[1:]]
            if offset<0 or offset+len(payload)>length:
                failed(path,offset,len(payload),'EINVAL');raise FuseOSError(errno.EINVAL)
            try:return disk.write(base+offset,payload)
            except OSError as error:
                failed(path,offset,len(payload),errno.errorcode.get(error.errno,error.errno));raise FuseOSError(error.errno)
        def flush(self,path,fh):disk.database.commit();return 0
        def fsync(self,path,datasync,fh):disk.database.commit();return 0
        def release(self,path,fh):return 0
    try:FUSE(DiskFiles(),str(args.mount),foreground=True,nothreads=True,allow_other=True,direct_io=True,fsname='OpenTE3-private-VHD')
    finally:
        args.stats.write_text(json.dumps({'source_read_only':True,'read_bytes':disk.read_bytes,'written_bytes':disk.written_bytes,
                                         'overlay_pages':disk.page_count,'overlay_pages_upper_bound':disk.page_count_is_bound,
                                         'views':views},indent=2))
        disk.close()

if __name__=='__main__':main()
