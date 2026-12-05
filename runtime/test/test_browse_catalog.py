"""Curated Browse uses permitted, playable library rows and stable native IDs."""
import json,sys,tempfile,time,unittest,uuid
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from jellyfin_browse import available,page,details,score
from jellyfin_library_cache import LibraryCache
from jellyfin_titles import Titles

def movie(n,name,**kw):
    return dict(Id=uuid.UUID(int=n).hex,Name=name,Type='Movie',ProviderIds={'Tmdb':str(n)},
        MediaSources=[{'Id':str(n),'MediaStreams':[{'Type':'Video','Codec':'h264'}]}],**kw)

class BrowseCatalog(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.client=SimpleNamespace(url='https://fixture.invalid',user_id='fixture-user',authorization='fixture-no-credential')
        self.cache=LibraryCache(self.client,root=self.temp.name)
        self.source=SimpleNamespace(cached_page=self.cache.page,provider_section='jellyfin')
        self.titles=Titles(self.source);self.addCleanup(self.titles.workers.shutdown)
    def seed(self,rows,library=None):
        for kind in ('Movie','Series'):
            selected=[i for i in rows if i['Type']==kind]
            self.cache.seed_page(selected,[kind],0,len(selected),library_id=library)
    def browse(self,cat='2147482996',offset=0,count=100):
        return page(self.source,self.titles,'tivo:mx.'+cat,offset,count)
    def test_top_rated_is_ranked_across_the_index_instead_of_alphabetical_prefix(self):
        rows=[movie(i,'A film '+str(i),CommunityRating=5) for i in range(1,240)]
        rows.append(movie(400,'Z excellent film',CommunityRating=9.3))
        self.seed(rows)
        self.assertEqual([i['Name'] for i in self.browse('2147482994')['Items']],['Z excellent film'])
    def test_recently_added_uses_actual_added_dates(self):
        self.seed([movie(1,'Alphabetically first',DateCreated='2020-01-01T00:00:00Z'),
                   movie(2,'Zulu new',DateCreated='2026-12-04T12:00:00Z')])
        self.assertEqual([i['Name'] for i in self.browse('2147482995')['Items']],['Zulu new','Alphabetically first'])
    def test_unavailable_metadata_placeholders_and_unsupported_discs_stay_out(self):
        good=movie(1,'Good');rows=[good,movie(2,'Missing',IsMissing=True),movie(3,'No access',CanPlay=False),
            movie(4,'Placeholder',IsPlaceHolder=True),movie(5,'Virtual',IsVirtualItem=True),
            {**movie(6,'No source'),'MediaSources':[]},
            {**movie(7,'DVD'),'MediaSources':[{'VideoType':'Iso','IsoType':'Dvd','MediaStreams':[{'Type':'Video'}]}]},
            {**movie(8,'No metadata'),'ProviderIds':{}},
            {**movie(9,'Audio only'),'MediaSources':[{'MediaStreams':[{'Type':'Audio'}]}]}]
        self.seed(rows)
        self.assertEqual([i['Name'] for i in self.browse()['Items']],['Good'])
        self.assertFalse(available({**good,'_metadata_only':True}))
    def test_empty_series_is_omitted_but_series_with_episodes_is_available(self):
        self.seed([dict(Id=uuid.UUID(int=n).hex,Name='Series '+str(n),Type='Series',
                        ProviderIds={'Tvdb':str(n)},RecursiveItemCount=n-1) for n in (1,2)])
        self.assertEqual([i['Name'] for i in self.browse('2147482997')['Items']],['Series 2'])
    def test_top_level_video_tracks_are_used_when_nested_tracks_are_empty(self):
        row={**movie(1,'Top-level tracks'),'MediaSources':[{'MediaStreams':[]}],
             'MediaStreams':[{'Type':'Video','Codec':'h264'}]}
        self.assertTrue(available(row));self.seed([row])
        self.assertEqual([i['Id'] for i in self.browse()['Items']],[row['Id']])
    def test_known_empty_series_does_not_become_playable_from_a_season_folder(self):
        row={'Id':uuid.UUID(int=1).hex,'Name':'Empty season folder','Type':'Series',
             'ProviderIds':{'Tvdb':'1'},'RecursiveItemCount':0,'ChildCount':1}
        self.assertFalse(available(row));self.seed([row])
        self.assertEqual(self.browse('2147482997')['Items'],[])
    def test_selected_libraries_are_respected_by_new_order(self):
        selected=uuid.UUID(int=101).hex;hidden=uuid.UUID(int=102).hex
        self.seed([movie(1,'Selected',CommunityRating=8)],selected)
        self.seed([movie(2,'Hidden higher rating',CommunityRating=10)],hidden)
        self.cache.selection=[{'Id':selected,'Name':'Chosen','CollectionType':'movies'}]
        self.assertEqual([i['Name'] for i in self.browse()['Items']],['Selected'])
    def test_versions_are_grouped_without_losing_playable_source_identity(self):
        first=movie(1,'Same film',CommunityRating=8);second={**movie(2,'Same film',CommunityRating=9),'ProviderIds':first['ProviderIds']}
        self.seed([first,second]);rows=self.browse()['Items']
        self.assertEqual([i['Id'] for i in rows],[second['Id']])
        self.assertEqual({i['Id'] for i in self.titles.variants(rows[0])},{first['Id'],second['Id']})
    def test_featured_keeps_best_rating_order_across_genres(self):
        self.seed([movie(1,'Best Action',CommunityRating=9,Genres=['Action']),
                   movie(2,'Other Action',CommunityRating=8.8,Genres=['Action']),
                   movie(3,'Comedy',CommunityRating=8,Genres=['Comedy'])])
        self.assertEqual([i['Name'] for i in self.browse()['Items']],['Best Action','Other Action','Comedy'])

    def test_community_rating_is_primary_not_an_additive_critic_bonus(self):
        self.seed([movie(1,'Zulu best',CommunityRating=9.1,CriticRating=20),
                   movie(2,'Alpha lower',CommunityRating=8.9,CriticRating=100)])
        for category in ('2147482996','2147482998','2147482994'):
            self.assertEqual([i['Name'] for i in self.browse(category)['Items']],['Zulu best','Alpha lower'])

    def test_critic_fallback_normalized_and_missing_ratings_last(self):
        self.seed([movie(1,'A unrated'),movie(2,'B critic',CriticRating=92),
                   movie(3,'Z community',CommunityRating=9.3),movie(4,'C zero',CommunityRating=0)])
        self.assertEqual([i['Name'] for i in self.browse()['Items']],['Z community','B critic','C zero','A unrated'])
        self.assertEqual([i['Name'] for i in self.browse('2147482994')['Items']],['Z community','B critic'])

    def test_invalid_ratings_are_not_promoted_or_coerced(self):
        self.assertIsNone(score({'CommunityRating':float('nan'),'CriticRating':float('inf')}))
        self.assertIsNone(score({'CommunityRating':True,'CriticRating':'99'}))
        self.seed([movie(1,'A corrupt',CommunityRating=999,CriticRating=200),
                   movie(2,'B fallback',CommunityRating='9.9',CriticRating=85),
                   movie(3,'C valid',CommunityRating=8.6)])
        self.assertEqual([i['Name'] for i in self.browse()['Items']],['C valid','B fallback','A corrupt'])

    def test_tv_default_uses_ratings_and_recent_remains_explicitly_newest(self):
        self.seed([dict(Id=uuid.UUID(int=n).hex,Name=name,Type='Series',ProviderIds={'Tvdb':str(n)},
                        RecursiveItemCount=1,CommunityRating=rating,DateCreated=date)
                   for n,name,rating,date in [(1,'A new',7,'2026-12-04'),(2,'Z best',9.5,'2020-01-01')]])
        self.assertEqual([i['Name'] for i in self.browse('2147482997')['Items']],['Z best','A new'])
        self.assertEqual([i['Name'] for i in self.browse('2147482995')['Items']],['A new','Z best'])
    def test_pages_are_slices_of_one_stable_order(self):
        self.seed([movie(i,'Film '+str(i),CommunityRating=10-i/10) for i in range(1,25)])
        full=self.browse()['Items']
        self.assertEqual(self.browse(offset=3,count=4)['Items'],full[3:7])
        self.assertEqual(len(full),24)
    def test_blocked_account_never_returns_cached_recommendations(self):
        self.seed([movie(1,'Not allowed')]);self.cache.block()
        self.assertEqual(self.browse()['Items'],[])
        self.assertTrue(self.browse()['Pending'])
    def test_old_catalog_is_retained_but_new_metadata_scan_is_requested_once(self):
        self.seed([movie(1,'Retain')])
        with self.cache.connect() as db:
            db.execute("DELETE FROM meta WHERE name='browse_metadata'")
            db.execute('UPDATE scans SET finished=?',(time.time(),))
        again=LibraryCache(self.client,root=self.temp.name)
        self.assertEqual(again.page(0,10)['Items'][0]['Name'],'Retain')
        with again.connect() as db:self.assertEqual(db.execute('SELECT max(finished) FROM scans').fetchone()[0],0)
        self.assertIsNotNone(again.begin('Movie'))
    def test_unknown_order_is_rejected_without_sql_interpolation(self):
        with self.assertRaises(ValueError):self.cache.page(0,10,curation="recent; DROP TABLE items")
    def test_optional_rating_uses_original_enum_and_unknown_stays_unknown(self):
        self.assertEqual(details({'OfficialRating':'PG-13'}),{'mpaaRating':'pg13'})
        self.assertEqual(details({'OfficialRating':'unknown'}),{})

    def test_preview_has_actual_genres_and_cast_without_inventing_missing_facts(self):
        row=details({'Genres':['Animation','Family','Animation'],
                     'People':[{'Name':'T. J. Miller','Type':'Actor','Role':'Fred'},
                               {'Name':'Don Hall','Type':'Director'},
                               {'Name':'Unknown job','Type':'Unrecognized'}]})
        self.assertEqual([c['label'] for c in row['category']],['Animation','Family'])
        self.assertEqual([c['first'] for c in row['credit']],['T. J. Miller','Don Hall'])
        self.assertEqual(row['credit'][0]['characterName'],'Fred')
        self.assertNotIn('tvRating',row)

if __name__=='__main__':unittest.main(verbosity=2)
