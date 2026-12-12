"""Best Match must rank all local matches before selecting a provider page."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from jellyfin_library_cache import LibraryCache
from jellyfin_source import ApiSource,MultiSource
from jellyfin_titles import Titles,search_order

def item(n,name,**fields):
    return dict(Id=uuid.UUID(int=n).hex,Name=name,SortName=name,Type='Series',
                ProviderIds={'Tvdb':str(n)},ProductionYear=2020,**fields)

class SearchRankPaging(unittest.TestCase):
    def cache(self,rows,number=1):
        root=tempfile.TemporaryDirectory();self.addCleanup(root.cleanup)
        client=SimpleNamespace(url='https://search-rank-'+str(number)+'.invalid',
            user_id='fixture',authorization='fixture-private-header')
        cache=LibraryCache(client,root=root.name)
        cache.seed_page(rows,['Series'],0,len(rows))
        cache.seed_page([],['Movie'],0,0)
        return cache,client

    def rows(self,base=1):
        rows=[item(base+n,'A Woman Story '+str(n).zfill(3),CommunityRating=5) for n in range(120)]
        rows.extend([item(base+200,'The Walking Dead',CommunityRating=9.2,UserData={'Played':True}),
                     item(base+201,'W',CommunityRating=1),
                     item(base+202,'World',CommunityRating=10)])
        return rows

    def test_late_alphabetic_exact_and_interested_titles_reach_first_page(self):
        rows=self.rows();cache,_=self.cache(rows)
        alpha=cache.page(0,25,text='W',search_sort='title')
        self.assertNotIn('The Walking Dead',[row['Name'] for row in alpha['Items']])
        ranked=cache.page(0,25,text='W')
        expected=sorted(rows,key=lambda row:search_order(row,'W'))
        self.assertEqual(ranked['Items'],expected[:25])
        self.assertEqual([row['Name'] for row in ranked['Items'][:3]],['W','The Walking Dead','World'])
        self.assertEqual(ranked['TotalRecordCount'],123);self.assertFalse(ranked['Pending'])

    def test_ranked_offsets_are_disjoint_and_alpha_option_remains_separate(self):
        rows=self.rows();cache,_=self.cache(rows)
        pages=[cache.page(offset,25,text='W')['Items'] for offset in (0,25,50)]
        self.assertEqual(sum(pages,[]),sorted(rows,key=lambda row:search_order(row,'W'))[:75])
        self.assertEqual(len({row['Id'] for page in pages for row in page}),75)
        self.assertEqual(cache.page(0,25,text='W',search_sort='title')['Items'],
                         sorted(rows,key=lambda row:(row['SortName'].casefold(),row['Id']))[:25])

    def test_partial_scan_and_permission_filter_keep_original_semantics(self):
        rows=self.rows();cache,_=self.cache(rows)
        cache.selection=False;self.assertIsNone(cache.page(0,25,text='W'))
        cache.selection=[];self.assertEqual(cache.page(0,25,text='W')['Items'],[])
        cache.selection=None
        with cache.connect() as db:db.execute("UPDATE scans SET complete=0 WHERE scope='Series'")
        page=cache.page(0,25,text='W')
        self.assertTrue(page['Pending']);self.assertEqual(page['TotalRecordCount'],123)
        self.assertIn('The Walking Dead',[row['Name'] for row in page['Items']])

    def test_literal_wildcards_and_unicode_query_are_not_sql_patterns(self):
        rows=[item(1,'100% Watch'),item(2,'1000 Watch'),item(3,'Été Watch')]
        cache,_=self.cache(rows)
        self.assertEqual([row['Id'] for row in cache.page(0,25,text='%')['Items']],[rows[0]['Id']])
        self.assertEqual([row['Id'] for row in cache.page(0,25,text='ÉTÉ')['Items']],[rows[2]['Id']])

    def test_federated_ranked_prefix_merge_does_not_restore_alphabetic_bias(self):
        sources=[];all_rows=[]
        for number in (1,2):
            rows=self.rows(number*1000);all_rows.extend(rows)
            cache,client=self.cache(rows,number)
            client.get=lambda *args,**kwargs:(_ for _ in ()).throw(AssertionError('No network scan'))
            client.post=lambda *args,**kwargs:[]
            source=ApiSource(client);source.library_cache=cache
            sources.append(('jellyfin.'+str(number),source))
        source=MultiSource(sources);self.addCleanup(source.close_catalog)
        page=source.search_page('W',0,25)
        self.assertEqual(page['Items'],sorted(page['Items'],key=lambda row:search_order(row,'W')))
        self.assertEqual([row['Name'] for row in page['Items'][:6]],
                         ['W','W','The Walking Dead','The Walking Dead','World','World'])
        expected=sorted(all_rows,key=lambda row:search_order(row,'W'))
        pages=[source.search_page('W',offset,25)['Items'] for offset in (0,25,50)]
        self.assertEqual([row['Id'] for page in pages for row in page],
                         [row['Id'] for row in expected[:75]])
        self.assertEqual(len({row['Id'] for page in pages for row in page}),75)
        alpha=source.search_page('W',0,25,search_sort='title')
        self.assertTrue(all(row['Name'].startswith('A Woman') for row in alpha['Items']))
        titles=Titles(source);self.addCleanup(titles.workers.shutdown)
        first=titles.page('search',0,25,query='W')
        self.assertIn('The Walking Dead',[row['Name'] for row in first['Items']])
        self.assertEqual(first['TotalRecordCount'],246) # These fixtures have different provider identities.

    def test_selected_library_prefixes_keep_the_requested_merge_order(self):
        chosen=[dict(Id=uuid.UUID(int=n).hex,CollectionType='tvshows') for n in (900,901)]
        rows={chosen[0]['Id']:[item(1,'A Woman Story',CommunityRating=10)],
              chosen[1]['Id']:[item(2,'W'),item(3,'The Walking Dead',UserData={'Played':True})]}
        source=ApiSource(SimpleNamespace())
        source.libraries=SimpleNamespace(selected=lambda:chosen)
        def page(text,offset,limit,*,_timeout,_library_id,search_sort):
            values=rows[_library_id]
            key=(lambda row:search_order(row,text)) if search_sort=='relevance' else (
                 lambda row:(row['SortName'].casefold(),row['Id']))
            values=sorted(values,key=key)
            return dict(Items=values[offset:offset+limit],TotalRecordCount=len(values),Pending=False)
        source.search_page=page
        ranked=source._scoped_page('search',0,25,text='W')
        self.assertEqual([row['Name'] for row in ranked['Items']],['W','The Walking Dead','A Woman Story'])
        alpha=source._scoped_page('search',0,25,text='W',search_sort='title')
        self.assertEqual([row['Name'] for row in alpha['Items']],['A Woman Story','The Walking Dead','W'])

if __name__=='__main__':unittest.main()
