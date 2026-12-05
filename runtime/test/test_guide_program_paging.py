"""Complete native-guide pages through real merge/import code; no providers."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import sys,tempfile,unittest,uuid
from types import SimpleNamespace
from unittest.mock import patch

TOOLS=Path(__file__).resolve().parents[1]/'tools'
sys.path.insert(0,str(TOOLS))
from jellyfin_source import MultiSource
import prepare_native_epg as importer


class Provider:
    def __init__(self,rows):self.rows=rows;self.calls=[]
    def programs(self,ids,start,end,offset=0,limit=200):
        self.calls.append((offset,limit))
        return {'Items':self.rows[offset:offset+limit],'TotalRecordCount':len(self.rows)}


def rows(count,channel,base=10000,second=0,step=2):
    origin=datetime(2026,12,4,12,tzinfo=timezone.utc)
    return [{'Id':uuid.UUID(int=base+n).hex,'ChannelId':channel,'Name':'Episode '+str(n),
             'StartDate':(origin+timedelta(seconds=second+n*step)).isoformat(),
             'EndDate':(origin+timedelta(seconds=second+n*step+600)).isoformat()}
            for n in range(count)]


class Paging(unittest.TestCase):
    def merged(self,providers):
        merged=MultiSource([(str(n),provider) for n,(_,provider) in enumerate(providers)])
        self.addCleanup(merged.close_catalog)
        merged.owner={channel:provider for channel,provider in providers}
        return merged

    def page(self,source,channels,offset=0,limit=200):
        start=datetime(2026,12,4,12,tzinfo=timezone.utc)
        return source.programs(channels,start,start+timedelta(hours=8),offset,limit)

    def test_first_page_preserves_provider_total(self):
        channel=uuid.UUID(int=1).hex;provider=Provider(rows(450,channel))
        page=self.page(self.merged([(channel,provider)]),[channel])
        self.assertEqual((len(page['Items']),page['TotalRecordCount']),(200,450))
        self.assertEqual(provider.calls,[(0,200)])

    def test_single_provider_later_page_is_forwarded_without_double_slice(self):
        channel=uuid.UUID(int=1).hex;provider=Provider(rows(450,channel))
        page=self.page(self.merged([(channel,provider)]),[channel],200)
        self.assertEqual(page['Items'],provider.rows[200:400])
        self.assertEqual((page['TotalRecordCount'],page['StartIndex']),(450,200))
        self.assertEqual(provider.calls,[(200,200)])

    def test_multiple_providers_merge_requested_page_and_real_totals(self):
        a,b=[uuid.UUID(int=n).hex for n in (1,2)]
        first,second=Provider(rows(320,a)),Provider(rows(320,b,20000,1))
        page=self.page(self.merged([(a,first),(b,second)]),[a,b],200)
        expected=sorted(first.rows+second.rows,key=lambda item:item['StartDate'])
        self.assertEqual(page['Items'],expected[200:400])
        self.assertEqual(page['TotalRecordCount'],640)
        self.assertTrue(all(size<=200 for _,size in first.calls+second.calls))

    def test_incomplete_or_changing_provider_cannot_publish_partial_false_total(self):
        a,b=[uuid.UUID(int=n).hex for n in (1,2)]
        for kind in ('empty','changed','repeated'):
            with self.subTest(kind=kind):
                first,second=Provider(rows(450,a)),Provider(rows(30,b,20000,1))
                original=first.programs
                def unstable(ids,start,end,offset=0,limit=200):
                    page=original(ids,start,end,offset,limit)
                    if offset:
                        if kind=='empty':page['Items']=[]
                        if kind=='changed':page['TotalRecordCount']+=1
                        if kind=='repeated':page['Items']=[first.rows[0]]*limit
                    return page
                first.programs=unstable
                page=self.page(self.merged([(a,first),(b,second)]),[a,b],200)
                self.assertEqual((page['TotalRecordCount'],page['Items']),(30,[]))
                self.assertTrue(page['Incomplete'])

    def test_large_or_negative_window_is_rejected_before_any_provider_call(self):
        channel=uuid.UUID(int=1).hex;provider=Provider(rows(450,channel))
        source=self.merged([(channel,provider)])
        for offset in (-1,2000):
            with self.assertRaises(ValueError):self.page(source,[channel],offset)
        self.assertEqual(provider.calls,[])

    def test_actual_native_import_reaches_channels_beyond_first_two_hundred_rows(self):
        channels=[uuid.UUID(int=n).hex for n in range(1,21)]
        now=datetime.now(timezone.utc)
        programmes=[]
        for n in range(450):
            programmes.append({'Id':uuid.UUID(int=10000+n).hex,'ChannelId':channels[n%20],
                'Name':'Programme '+str(n),'IsMovie':False,
                'StartDate':(now+timedelta(minutes=n//20-1)).isoformat(),
                'EndDate':(now+timedelta(minutes=n//20+9)).isoformat()})
        provider=Provider(programmes)
        merged=self.merged([(channel,provider) for channel in channels])
        inventory=[{'Id':channel,'Name':'Channel '+str(n)} for n,channel in enumerate(channels,1)]
        merged.channels=lambda offset=0,limit=100:{'Items':inventory[offset:offset+limit],'TotalRecordCount':len(inventory)}
        entries=[{'id':channel,'name':'Channel '+str(n),'number':(n,0)} for n,channel in enumerate(channels,1)]
        quality=SimpleNamespace(read=lambda:{},HD=4096)
        with tempfile.TemporaryDirectory() as folder,patch.object(importer,'allocate_numbers',return_value=entries),patch.dict(sys.modules,{'video_quality':quality}):
            output=Path(folder)/'owned-import.tcl'
            report=importer.prepare(merged,output,hours=8)
            self.assertEqual((report['channels'],report['programmes']),(20,450))
            self.assertEqual(output.read_text().count('lappend programmes [list '),450)
        self.assertEqual(provider.calls,[(0,200),(200,200),(400,200)])


if __name__=='__main__':unittest.main(verbosity=2)
