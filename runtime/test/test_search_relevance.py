import concurrent.futures,threading,unittest,uuid
from types import SimpleNamespace
from unittest.mock import patch
from jellyfin_titles import Titles,search_order
from jellyfin_ondemand import OnDemand

def item(n,name,**kw):return dict(Id=uuid.UUID(int=n).hex,Name=name,Type='Series',ProductionYear=2020,**kw)
class SearchRelevance(unittest.TestCase):
 def titles(self,source):
  value=Titles(source);self.addCleanup(value.workers.shutdown);return value
 def test_article_prefix_then_account_interest_and_rating_not_alphabetical(self):
  rows=[item(1,'Wolf',CommunityRating=5),item(2,'White Collar',CommunityRating=8.2),item(3,'The Walking Dead',CommunityRating=8.1,UserData={'PlayCount':4})]
  self.assertEqual([i['Name'] for i in sorted(rows,key=lambda i:search_order(i,'w'))],['The Walking Dead','White Collar','Wolf'])
  self.assertEqual(sorted(rows,key=lambda i:search_order(i,'wolf'))[0]['Name'],'Wolf')
 def test_metadata_exact_match_stays_above_playable_prefix(self):
  exact=item(1,'The Wire',_metadata_only=True);prefix=item(2,'Wire in the Blood',CommunityRating=9.4)
  self.assertEqual(sorted([prefix,exact],key=lambda i:search_order(i,'wire')),[exact,prefix])
 def test_bad_rating_and_punctuation_remain_deterministic(self):
  rows=[item(1,'Spider-Man',CommunityRating='NaN',UserData=[]),item(2,'Spider Manor',CommunityRating=8)]
  self.assertEqual(sorted(rows,key=lambda i:search_order(i,'spider man'))[0]['Name'],'Spider-Man')
 def test_initial_pending_provider_completes_without_query_retyping(self):
  calls=[];row=item(1,'Psych')
  def search(query,offset,count):
   calls.append(query)
   return dict(Items=[] if len(calls)==1 else [row],TotalRecordCount=1,Pending=len(calls)==1)
  titles=self.titles(SimpleNamespace(search_page=search))
  page=titles.page('search',0,10,query='Psych')
  self.assertEqual([i['Name'] for i in page['Items']],['Psych']);self.assertFalse(page['Pending']);self.assertEqual(calls,['Psych','Psych'])
 def test_ranked_cache_results_do_not_wait_for_unavailable_provider(self):
  calls=[]
  def search(query,offset,count):
   calls.append(query);self.assertEqual(len(calls),1,'Known ranked rows must return without polling the offline provider')
   return dict(Items=[item(1,'Psych')],TotalRecordCount=2,Pending=True,Cached=True)
  page=self.titles(SimpleNamespace(search_page=search)).page('search',0,10,query='Psych')
  self.assertEqual(page['Items'][0]['Name'],'Psych');self.assertTrue(page['Pending'])
 def test_native_alpha_choice_is_threaded_through_source_paging(self):
  calls=[]
  def search(query,offset,count,**kw):
   calls.append(kw);return dict(Items=[item(1,'Zulu'),item(2,'Alpha')],TotalRecordCount=2)
  page=self.titles(SimpleNamespace(search_page=search)).page('search',0,10,query='a',search_sort='title')
  self.assertEqual([i['Name'] for i in page['Items']],['Alpha','Zulu']);self.assertEqual(calls,[{'search_sort':'title'}])
  self.assertEqual(OnDemand.search_sort({'orderBy':['strippedTitle']}),'title')
  self.assertEqual(OnDemand.search_sort({'orderBy':['relevance','strippedTitle']}),'relevance')
 def test_newer_query_interrupts_pending_old_prefix(self):
  entered=threading.Event();release=threading.Event();calls=[]
  def search(query,offset,count):
   calls.append(query)
   if query=='old':entered.set();release.wait(1);return dict(Items=[],TotalRecordCount=1,Pending=True)
   return dict(Items=[item(2,'new')],TotalRecordCount=1,Pending=False)
  titles=self.titles(SimpleNamespace(search_page=search));result=[]
  worker=threading.Thread(target=lambda:result.append(titles.page('search',0,10,query='old')));worker.start();self.assertTrue(entered.wait(1))
  ready=titles.page('search',0,10,query='new');release.set();worker.join(1)
  self.assertFalse(worker.is_alive());self.assertEqual(calls.count('old'),1);self.assertEqual(ready['Items'][0]['Name'],'new')
 def test_native_search_never_marks_pending_rows_as_final(self):
  demand=OnDemand.__new__(OnDemand);demand.lock=threading.RLock();demand.titles=SimpleNamespace(active_search=None)
  demand.handles=lambda request:True;demand.title_page=lambda *a,**k:dict(Items=[item(1,'Psych')],TotalRecordCount=1,Pending=True)
  demand.remember=lambda row:1;demand.collection=lambda n,**kw:dict(type='collection',title='Psych')
  reply=demand.reply(dict(type='unifiedItemSearch',keyword='Psych*',count=10))
  self.assertFalse(reply['isBottom']);self.assertEqual(reply['unifiedItem'][0]['title'],'Psych')
 def test_catch_up_search_advances_past_movie_only_page(self):
  calls=[]
  def search(query,offset,count):
   calls.append(offset)
   row=item(1,'Psych')
   if offset==0:row=dict(row,Type='Movie')
   return dict(Items=[row],TotalRecordCount=2,Pending=False)
  titles=self.titles(SimpleNamespace(search_page=search))
  page=titles.page('search',0,10,query='Psych',kinds=['Series','Episode'])
  self.assertEqual(calls,[0,1]);self.assertEqual([row['Type'] for row in page['Items']],['Series'])
if __name__=='__main__':unittest.main()
