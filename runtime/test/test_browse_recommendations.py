"""Real private-index ranking, account isolation and bounded history regression."""
import json
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from jellyfin_browse import page
from jellyfin_library_cache import LibraryCache
from jellyfin_recommendations import HISTORY_LIMIT, profile, refresh
from jellyfin_titles import Titles


def movie(number,name,rating=None,**extra):
    row={'Id':uuid.UUID(int=number).hex,'Name':name,'Type':'Movie',
         'ProviderIds':{'Tmdb':str(number)},'MediaSources':[{'MediaStreams':[{'Type':'Video'}]}]}
    if rating is not None:row['CommunityRating']=rating
    return {**row,**extra}


class Client:
    url='https://fixture.invalid'
    authorization='fixture-secret-never-persisted'
    def __init__(self,user,history=()):self.user_id=user;self.history=list(history);self.calls=[];self.failure=None
    def get(self,path,**params):
        self.calls.append((path,params))
        if self.failure:raise self.failure
        return {'Items':self.history}


class Recommendations(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.client=Client('one')
        self.cache=LibraryCache(self.client,root=self.temp.name)
        self.source=SimpleNamespace(client=self.client,cached_page=self.cache.page,provider_section='one')
        self.titles=Titles(self.source);self.addCleanup(self.titles.workers.shutdown)
        self.stop=threading.Event()
    def seed(self,rows,library=None,cache=None):
        cache=cache or self.cache
        for kind in ('Movie','Series'):
            selected=[row for row in rows if row['Type']==kind]
            cache.seed_page(selected,[kind],0,len(selected),library_id=library)
    def names(self,category='2147482996',source=None,titles=None):
        return [row['Name'] for row in page(source or self.source,titles or self.titles,
                'tivo:mx.'+category,0,200)['Items']]
    def test_preference_scans_full_index_and_excludes_watched_and_unavailable(self):
        seen=movie(1,'Actual watched science fiction',8,Genres=['Science Fiction'],UserData={'Played':True})
        self.client.history=[seen]
        self.seed([seen,*[movie(i,'A unrelated '+str(i),9,Genres=['Drama']) for i in range(2,403)],
                   movie(900,'Zulu personal pick',8.5,Genres=['Science Fiction']),
                   movie(901,'Unavailable personal pick',10,Genres=['Science Fiction'],IsMissing=True)])
        self.assertTrue(refresh(self.source,self.cache,self.stop))
        self.assertEqual(self.names()[0],'Zulu personal pick')
        self.assertNotIn(seen['Name'],self.names())
        self.assertNotIn('Unavailable personal pick',self.names())
        self.assertLessEqual(len(self.names()),200)
        self.assertEqual(self.client.calls[0][1]['userId'],'one')
        self.assertEqual(self.client.calls[0][1]['isPlayed'],'true')
        self.assertEqual(self.client.calls[0][1]['limit'],HISTORY_LIMIT)
        self.assertEqual(self.client.calls[0][1]['_timeout'],5)
    def test_no_history_falls_back_to_real_rating_and_critic_ties_not_name(self):
        self.seed([movie(1,'Alpha rating tie',9,CriticRating=20),
                   movie(2,'Zulu better critic tie',9,CriticRating=95),
                   movie(3,'Unrated'),movie(4,'Zero score',0)])
        refresh(self.source,self.cache,self.stop)
        self.assertEqual(self.names(),['Zulu better critic tie','Alpha rating tie','Zero score','Unrated'])
        self.assertEqual(self.names('2147482994'),['Zulu better critic tie','Alpha rating tie'])
    def test_perfect_rating_tie_is_not_cut_to_alphabetical_first_page(self):
        self.seed([*[movie(i,'A tie '+str(i),10,CriticRating=20) for i in range(1,301)],
                   movie(900,'Zulu stronger critic',10,CriticRating=100)])
        refresh(self.source,self.cache,self.stop)
        for category in ('2147482996','2147482994'):
            self.assertEqual(self.names(category)[0],'Zulu stronger critic')
    def test_director_history_is_normalized_and_refresh_is_not_repeated_by_ui(self):
        self.client.history=[movie(1,'Actually played',7,UserData={'Played':True},
                                   People=[{'Name':'Director É','Type':'Director'}])]
        self.seed([movie(2,'Unrelated higher rating',9),movie(3,'Matching director',8,
                   People=[{'Name':'DIRECTOR E\u0301','Type':'Director'}])])
        self.assertTrue(refresh(self.source,self.cache,self.stop))
        self.assertFalse(refresh(self.source,self.cache,self.stop))
        self.assertEqual(self.names()[0],'Matching director')
        self.assertEqual(len(self.client.calls),1)
    def test_helper_without_history_client_uses_available_rating_fallback(self):
        self.seed([movie(1,'Alpha lower',7.5),movie(2,'Zulu best',9.2)])
        helper=SimpleNamespace(cached_page=self.cache.page)
        self.assertFalse(refresh(helper,self.cache,self.stop))
        self.assertEqual(self.names(source=helper),['Zulu best','Alpha lower'])
    def test_top_rated_remains_numeric_across_providers(self):
        second=Client('other');other=LibraryCache(second,root=self.temp.name)
        self.seed([movie(1,'Alpha lower',8.8,CriticRating=100)])
        self.seed([movie(2,'Zulu highest',9.3),movie(3,'Critic fallback',CriticRating=91)],cache=other)
        owner=SimpleNamespace(cached_page=other.page,provider_section='two')
        combined=SimpleNamespace(sources=[('one',self.source),('two',owner)])
        self.assertEqual(self.names('2147482994',combined),['Zulu highest','Critic fallback','Alpha lower'])
    def test_watched_preference_and_snapshot_are_isolated_between_users(self):
        watched_a=movie(1,'Watched A',8,Genres=['Animation'],UserData={'Played':True})
        watched_b=movie(2,'Watched B',8,Genres=['Drama'],UserData={'Played':True})
        candidates=[movie(10,'Animation candidate',8,Genres=['Animation']),movie(11,'Drama candidate',8,Genres=['Drama'])]
        self.client.history=[watched_a];self.seed(candidates+[watched_a])
        second=Client('two',[watched_b]);cache=LibraryCache(second,root=self.temp.name)
        self.seed(candidates+[watched_b],cache=cache)
        owner=SimpleNamespace(client=second,cached_page=cache.page)
        titles=Titles(owner);self.addCleanup(titles.workers.shutdown)
        refresh(self.source,self.cache,self.stop);refresh(owner,cache,self.stop)
        self.assertNotEqual(self.cache.folder,cache.folder)
        self.assertEqual(self.names()[0],'Animation candidate')
        self.assertEqual(self.names(source=owner,titles=titles)[0],'Drama candidate')
        stored=json.dumps(self.cache.browse_snapshot())
        self.assertNotIn(self.client.authorization,stored)
        self.assertNotIn('Watched A',stored)
    def test_hidden_library_history_cannot_influence_or_supply_picks(self):
        selected=uuid.UUID(int=1001).hex;hidden=uuid.UUID(int=1002).hex
        self.seed([movie(1,'Selected drama',8,Genres=['Drama']),movie(2,'Selected animation',8,Genres=['Animation'])],selected)
        watched=movie(3,'Hidden watched',10,Genres=['Animation'],UserData={'Played':True})
        self.seed([watched,movie(4,'Hidden candidate',10,Genres=['Animation'])],hidden)
        self.cache.selection=[{'Id':selected,'Name':'Chosen','CollectionType':'movies'}]
        self.client.history=[watched]
        refresh(self.source,self.cache,self.stop)
        self.assertEqual(self.cache.browse_snapshot()['profile']['samples'],0)
        self.assertEqual(set(self.names()),{'Selected drama','Selected animation'})
    def test_movie_tv_categories_keep_watched_titles_accessible(self):
        seen=movie(1,'Watched still in Movies',9,UserData={'Played':True})
        self.seed([seen]);refresh(self.source,self.cache,self.stop)
        self.assertEqual(self.names(),[])
        self.assertEqual(self.names('2147482998'),[seen['Name']])
    def test_failed_history_refresh_preserves_last_good_snapshot_and_ui_never_fetches(self):
        self.seed([movie(1,'Available',8)])
        refresh(self.source,self.cache,self.stop);before=self.cache.browse_snapshot()
        self.client.failure=TimeoutError('fixture timeout')
        with self.assertRaises(TimeoutError):refresh(self.source,self.cache,self.stop,force=True)
        self.assertEqual(self.cache.browse_snapshot(),before)
        calls=len(self.client.calls)
        self.assertEqual(self.names(),['Available'])
        self.assertEqual(len(self.client.calls),calls)
    def test_episode_binge_counts_once_and_genre_names_are_unicode_normalized(self):
        history=[{'Id':uuid.UUID(int=i).hex,'SeriesId':uuid.UUID(int=99).hex,
                  'Genres':['Come\u0301die'],'UserData':{'Played':True}} for i in range(1,21)]
        taste=profile(history)
        self.assertEqual(taste['samples'],1)
        self.assertIn('comédie',taste['genres'])
    def test_personal_picks_include_diversity_when_equally_relevant(self):
        self.client.history=[movie(1,'Watched action',8,Genres=['Action'],UserData={'Played':True}),
                             movie(2,'Watched comedy',8,Genres=['Comedy'],UserData={'Played':True})]
        self.seed([movie(i,'Action '+str(i),9,Genres=['Action']) for i in range(10,17)]+
                  [movie(50,'Comedy option',9,Genres=['Comedy'])])
        refresh(self.source,self.cache,self.stop)
        self.assertIn('Comedy option',self.names()[:3])
    def test_changed_library_scope_does_not_reuse_previous_history_ranking(self):
        first=uuid.UUID(int=1001).hex;second=uuid.UUID(int=1002).hex
        self.seed([movie(1,'First',10)],first);self.seed([movie(2,'Second',8)],second)
        self.cache.selection=[{'Id':first,'CollectionType':'movies'}]
        refresh(self.source,self.cache,self.stop)
        self.cache.selection=[{'Id':second,'CollectionType':'movies'}]
        self.assertEqual(self.names(),['Second'])

if __name__=='__main__':unittest.main(verbosity=2)
