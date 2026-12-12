import threading
import unittest
import uuid
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace

import catchup_catalog as catchup


def series(number,name,**extra):
    return dict(Id=uuid.UUID(int=number).hex,Type='Series',Name=name,ProviderIds={'Tvdb':str(number)},
                RecursiveItemCount=2,CommunityRating=8,**extra)


def episode(number,name,**extra):
    return dict(Id=uuid.UUID(int=number).hex,Type='Episode',Name=name,RunTimeTicks=1000000,
                MediaSources=[{'MediaStreams':[{'Type':'Video'}]}],**extra)


class Demand:
    def __init__(self,rows):
        self.rows=rows;self.queries=[];self.items={};self.titles=SimpleNamespace(add=lambda row:row['Id'])
        def read(offset,count,**query):
            self.queries.append(query)
            values=[row for row in self.rows if row['Type'] in query['kinds']]
            return {'Items':values,'Pending':False}
        self.source=SimpleNamespace(cached_page=read)
    def remember(self,item):
        number=0x20000000+uuid.UUID(item['Id']).int;self.items[number]=item;return number
    def ensure_item(self,number):return self.items[number]
    def mix(self,number,details=False):return {'mixId':f'tivo:mx.{number}','title':self.items[number]['Name']}
    def collection(self,number,offers=False):return {'collectionId':f'tivo:cl.{number}','title':self.items[number]['Name']}
    def availability(self,number):return {'collectionId':f'tivo:cl.{number}'}


class CatchUp(unittest.TestCase):
    def setUp(self):
        self.demand=Demand([]);self.catalogue=catchup.Catalogue(self.demand)
    def view(self,mode):return next(key for key,value in catchup.VIEWS.items() if value[1]==mode)
    def children(self,mode):return self.catalogue.children(self.view(mode))

    def test_trending_uses_real_personalized_priority_instead_of_alphabetic_order(self):
        self.demand.rows=[series(1,'Alphabetic',_browse_priority=2),series(2,'Zulu',_browse_priority=9)]
        rows,pending,groups=self.children('trending')
        self.assertEqual([i['Name'] for i in rows],['Zulu','Alphabetic'])
        self.assertEqual(self.demand.queries[0]['curation'],'featured');self.assertFalse(pending or groups)

    def test_all_excludes_missing_empty_series_movies_and_metadata_suggestions(self):
        good=series(1,'Available');empty=series(2,'Empty');empty['RecursiveItemCount']=0
        self.demand.rows=[good,empty,series(3,'Missing',IsMissing=True),series(4,'Metadata',_metadata_only=True),episode(5,'Episode')]
        self.assertEqual(self.children('all')[0],[good])

    def test_last_seven_days_uses_only_actual_episode_premiere_dates(self):
        now=datetime.now(timezone.utc)
        recent=episode(1,'Recent',PremiereDate=(now-timedelta(days=2)).isoformat())
        self.demand.rows=[recent,episode(2,'Old but added today',PremiereDate='2001-01-01',DateCreated=now.isoformat()),
            episode(3,'Future',PremiereDate=(now+timedelta(days=1)).isoformat()),episode(4,'Unknown'),
            episode(5,'Missing',PremiereDate=now.isoformat(),IsMissing=True)]
        self.assertEqual(self.children('recent')[0],[recent])
        self.assertEqual(self.demand.queries[0]['text'],'')

    def test_continue_requires_true_unfinished_bookmark_not_history_or_boolean(self):
        good=episode(1,'Paused',UserData={'PlaybackPositionTicks':50000,'Played':False})
        self.demand.rows=[good,episode(2,'Played',UserData={'PlaybackPositionTicks':50000,'Played':True}),
            episode(3,'Finished',UserData={'PlaybackPositionTicks':1000000}),
            episode(4,'Not started',UserData={'PlaybackPositionTicks':0}),
            episode(5,'Invalid',UserData={'PlaybackPositionTicks':True})]
        self.assertEqual(self.children('continue')[0],[good])

    def test_network_and_genre_groups_are_real_metadata_with_disjoint_ids(self):
        show=series(1,'Show',Genres=['Drama'],Studios=[{'Name':'Network One'}])
        self.demand.rows=[show]
        networks=self.children('channels')[0];genres=self.children('genres')[0]
        self.assertNotEqual(networks,genres)
        self.assertEqual(self.catalogue.mix(networks[0])['title'],'Network One')
        self.assertEqual(self.catalogue.mix(genres[0])['title'],'Drama')
        self.assertEqual(self.catalogue.children(networks[0])[0],[show])
        self.assertIn('tagged',self.catalogue.mix(networks[0])['description'])

    def test_native_page_mapping_roundtrip_preserves_actual_playback_identity(self):
        show=series(1,'Actual title');self.demand.rows=[show]
        request={'type':'mixMappingSearch','parentMixId':[self.view('all')],'format':'idSequence'}
        sequence=self.catalogue.reply(request)
        request.pop('format');request['objectIdAndType']=sequence['objectIdAndType']
        row=self.catalogue.reply(request)['mixMapping'][0]
        number=self.demand.remember(show)
        self.assertEqual(row['childMixId'],f'tivo:mx.{number}')
        self.assertEqual(row['collectionForCollectionId']['collectionId'],f'tivo:cl.{number}')
        self.assertEqual(self.demand.items[number]['Id'],show['Id'])

    def test_absent_episode_cache_is_truthful_native_empty_without_spinning(self):
        self.demand.source.cached_page=lambda *a,**kw:None
        reply=self.catalogue.reply({'type':'mixMappingSearch','parentMixId':[self.view('recent')]})
        self.assertEqual(reply['mixMapping'],[]);self.assertTrue(reply['isBottom'])

    def test_unowned_catalog_queries_are_not_intercepted(self):
        for request in ({'type':'mixSearch','entryPoint':'browseRoot'},
                        {'type':'mixMappingSearch','parentMixId':['tivo:mx.3']},
                        {'type':'mixSearch','mixId':[self.view('all'),'tivo:mx.3']},
                        {'type':'unifiedItemSearch','keyword':'show'}):
            self.assertFalse(catchup.handles(request))
        for entry,identity in catchup.ENTRY_POINTS.items():
            self.assertTrue(catchup.handles({'type':'mixSearch','entryPoint':entry}))
            self.assertEqual(self.catalogue.reply({'type':'mixSearch','entryPoint':entry})['mix'][0]['mixId'],identity)


if __name__=='__main__':unittest.main()
