"""A OnePass from an On Demand series targets the matching guide series (Release54)."""
from pathlib import Path
import sqlite3,sys,tempfile,unittest
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import jellyfin_mind
from jellyfin_mind import JellyfinMind,guide_series_id


def guide(folder):
    path=Path(folder)/'PgDb_1.sqlite'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE series (title,indexedTitle,seriesId,episodic,shortTitle,nThumbs,serverId,objectVersion)')
        db.executemany('INSERT INTO series (title,seriesId,episodic) VALUES (?,?,?)',
                       [('Adventure Time: Side Quests',7273252,1),('Adventure Time',7305289,1),('Adventure Time',90,0)])
    return path


REQUEST={'type':'subscribe','idSetSource':{'type':'seasonPassSource','collectionId':'tivo:cl.722541095','consumptionSource':'all'},'maxRecordings':10}


class OnDemandOnePassTest(unittest.TestCase):
    def mind(self):
        value=object.__new__(JellyfinMind)
        value.on_demand=SimpleNamespace(knows=lambda v,p:v=='tivo:cl.722541095',items={722541095:{'Name':'Adventure Time','Type':'Series'}})
        return value

    def test_exact_episodic_title(self):
        with tempfile.TemporaryDirectory() as d:
            db=guide(d)
            self.assertEqual(guide_series_id('adventure  time',db),7305289)
            self.assertIsNone(guide_series_id('Adventure',db))

    def test_ondemand_onepass_is_rewritten_to_the_guide_series(self):
        with tempfile.TemporaryDirectory() as d:
            db=guide(d)
            with patch.object(jellyfin_mind,'guide_series_id',lambda title:guide_series_id(title,db)):
                changed=self.mind().adapt_request('subscribe',REQUEST)
        self.assertEqual(changed['idSetSource']['collectionId'],'tivo:cl.7305289')
        self.assertEqual(changed['idSetSource']['consumptionSource'],'all')
        self.assertEqual(REQUEST['idSetSource']['collectionId'],'tivo:cl.722541095','original request unchanged')

    def test_other_requests_and_unknown_titles_pass_through(self):
        value=self.mind()
        with patch.object(jellyfin_mind,'guide_series_id',lambda title:None):
            self.assertIsNone(value.adapt_request('subscribe',REQUEST))
        self.assertIsNone(value.adapt_request('collectionSearch',REQUEST))
        native={**REQUEST,'idSetSource':{**REQUEST['idSetSource'],'collectionId':'tivo:cl.7305289'}}
        self.assertIsNone(value.adapt_request('subscribe',native))


if __name__=='__main__':unittest.main()
