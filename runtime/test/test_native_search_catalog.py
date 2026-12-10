"""Native title search keeps selected-library rows without provider metadata."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from jellyfin_library_cache import LibraryCache
from jellyfin_source import ApiSource,MultiSource
from jellyfin_titles import Titles


def identity(n):return uuid.UUID(int=n).hex


def series(n,name,**kw):
    return dict(Id=identity(n),Name=name,Type='Series',RecursiveItemCount=8,
                ProviderIds={},**kw)


class Client:
    url='https://search-fixture.invalid'
    user_id='fixture'
    authorization='fixture-no-credential'
    def __init__(self,rows):self.rows=rows;self.failed=set();self.calls=[]
    def get(self,path,**params):
        if path=='LiveTv/Recordings':return dict(Items=[],TotalRecordCount=0)
        parent=params.get('parentId');self.calls.append((parent,params.get('startIndex',0)))
        if parent in self.failed:raise TimeoutError('fixture library unavailable')
        rows=self.rows.get(parent,[])
        if params.get('searchTerm'):
            rows=[r for r in rows if params['searchTerm'].casefold() in r['Name'].casefold()]
        start=params.get('startIndex',0);limit=params.get('limit',100)
        return dict(Items=rows[start:start+limit],TotalRecordCount=len(rows),StartIndex=start)
    def post(self,*args,**kwargs):return []


class NativeSearchCatalog(unittest.TestCase):
    def source(self,rows,libraries=None):
        source=ApiSource(Client(rows));self.addCleanup(source.close_catalog)
        if libraries is not None:
            source.libraries=SimpleNamespace(selected=lambda:libraries)
        return source
    def combined(self,*sources):
        merged=MultiSource([(section,source) for section,source in sources])
        self.addCleanup(merged.close_catalog)
        return merged
    def titles(self,source):
        titles=Titles(source);self.addCleanup(titles.workers.shutdown)
        return titles
    def test_api_search_does_not_drop_rows_without_provider_ids_or_change_raw_totals(self):
        rows=[series(n,'Psych '+str(n)) for n in range(1,29)]
        source=self.source({None:rows})
        first=source.search_page('Psych',0,25);second=source.search_page('Psych',25,25)
        self.assertEqual(first['Items']+second['Items'],rows)
        self.assertEqual(first['TotalRecordCount'],28)
        self.assertEqual(source.client.calls,[(None,0),(None,25)])
    def test_cached_search_includes_no_id_titles_and_respects_selected_libraries(self):
        with tempfile.TemporaryDirectory() as root:
            chosen,hidden=identity(100),identity(200)
            cache=LibraryCache(Client({}),root=root)
            cache.seed_page([series(1,'Psych')],['Series'],0,1,library_id=chosen)
            cache.seed_page([series(2,'Psych hidden')],['Series'],0,1,library_id=hidden)
            cache.seed_page([],['Movie'],0,0,library_id=chosen)
            cache.selection=[dict(Id=chosen,CollectionType='tvshows')]
            page=cache.page(0,25,text='Psych')
            self.assertEqual([r['Id'] for r in page['Items']],[identity(1)])
            self.assertFalse(page['Pending'])
            self.assertEqual(cache.page(0,25)['Items'],[])  # Browse's identification rule stays.
    def test_failing_selected_library_does_not_hide_later_library(self):
        failed,good=identity(100),identity(200)
        source=self.source({failed:[],good:[series(1,'Psych')]},[
            dict(Id=failed,CollectionType='tvshows'),dict(Id=good,CollectionType='tvshows')])
        source.client.failed.add(failed)
        page=source.search_page('Psych',0,25,_timeout=1)
        self.assertEqual([r['Name'] for r in page['Items']],['Psych'])
        self.assertTrue(page['Pending'])
        self.assertGreater(page['TotalRecordCount'],len(page['Items']))
    def test_federated_search_returns_us_library_title_without_provider_ids(self):
        primary=self.source({None:[]});us=self.source({None:[series(1,'Psych')]})
        merged=self.combined(('jellyfin',primary),('jellyfin.2',us))
        page=self.titles(merged).page('search',0,25,query='Psych')
        self.assertEqual([r['Name'] for r in page['Items']],['Psych'])
        self.assertEqual(page['Items'][0]['_server'],'jellyfin.2')
        self.assertIs(merged.client_for(identity(1)),us.client)
        self.assertFalse(page['Pending'])
    def test_recovered_library_refreshes_prefix_instead_of_skipping_new_rows(self):
        failed,good=identity(100),identity(200)
        source=self.source({failed:[series(2,'Psych A')],good:[series(1,'Psych B')]},[
            dict(Id=failed,CollectionType='tvshows'),dict(Id=good,CollectionType='tvshows')])
        source.client.failed.add(failed);merged=self.combined(('us',source))
        first=merged.search_page('Psych',0,25)
        self.assertEqual([r['Name'] for r in first['Items']],['Psych B'])
        self.assertTrue(first['Pending'])
        source.client.failed.clear()
        state=next(iter(merged._catalog_queries.values()));state['retry']=0
        ready=merged.search_page('Psych',0,25)
        self.assertEqual([r['Name'] for r in ready['Items']],['Psych A','Psych B'])
        self.assertFalse(ready['Pending'])


if __name__=='__main__':unittest.main(verbosity=2)
