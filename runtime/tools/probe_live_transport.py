"""Measure a selected Jellyfin live remux without logging its URL or credentials."""
import argparse, json, os, shutil, sys, time
from pathlib import Path
from urllib.request import urlopen
from jellyfin_source import configured_source
from jellyfin_media import LiveStream


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--channel',default='63')
    cli.add_argument('--name',help='Exact channel name, when guest numbering differs')
    cli.add_argument('--identity',help='Exact Jellyfin channel UUID; names and numbers can be duplicated')
    cli.add_argument('--seconds',type=float,default=45)
    cli.add_argument('--gateway',action='store_true',help='Measure the running transport gateway instead of a separate remux')
    cli.add_argument('--output',type=Path,required=True)
    args=cli.parse_args()
    if sys.platform=='linux':
        from linux_jellyfin import environment
        os.environ.update(environment())
    source=configured_source('api')
    channel=None
    for offset in range(0,10000,200):
        page=source.channels(offset,200)
        channel=next((i for i in page['Items'] if
                      (i['Id']==args.identity if args.identity else
                       i.get('Name')==args.name if args.name else i.get('ChannelNumber')==args.channel)),None)
        if channel or offset+len(page['Items'])>=page['TotalRecordCount']:break
    if not channel:raise ValueError('Requested channel is unavailable')
    stream=(urlopen('http://127.0.0.1:11408/live/'+channel['Id']+'.ts',timeout=30)
            if args.gateway else LiveStream(source.client,channel['Id'],shutil.which('ffmpeg')))
    start=time.monotonic();count=0;rows=[]
    try:
        while time.monotonic()-start<args.seconds:
            data=stream.read(32768) if args.gateway else stream.read()
            if not data:break
            count+=len(data)
            if not rows or time.monotonic()-start-rows[-1]['seconds']>=1:
                rows.append({'seconds':round(time.monotonic()-start,3),'bytes':count})
        report={'channel_id':channel['Id'],'elapsed_seconds':round(time.monotonic()-start,3),'bytes':count,
                'samples':rows,'gateway':args.gateway}
        if not args.gateway:
            report.update(exit_code=stream.process.poll(),progress=dict(stream.progress),
                          warning_counts=dict(stream.warning_counts))
        args.output.write_text(json.dumps(report,indent=2))
        print(json.dumps({k:v for k,v in report.items() if k!='samples'}))
    finally:stream.close()


if __name__=='__main__':main()
