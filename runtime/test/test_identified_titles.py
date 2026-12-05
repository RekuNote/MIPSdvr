import json
import sqlite3
import unittest

from jellyfin_source import identified

IDENTIFIED_SQL = ("SELECT json_extract(body,'$.Name') FROM items WHERE EXISTS (SELECT 1 FROM json_each(body,'$.ProviderIds') "
                  "WHERE trim(CAST(value AS TEXT))<>'') ORDER BY 1")


class IdentifiedTitlesTest(unittest.TestCase):
    ROWS = [{'Name': 'Arrival', 'ProviderIds': {'Tmdb': '329865', 'Imdb': 'tt2543164'}},
            {'Name': '#729', 'ProviderIds': {'Imdb': 'tt1'}},
            {'Name': '(YTP) stray upload', 'ProviderIds': {}},
            {'Name': 'blank ids', 'ProviderIds': {'Tmdb': '', 'Imdb': ' '}},
            {'Name': 'no field'}]

    def test_python_rule(self):
        self.assertEqual([r['Name'] for r in self.ROWS if identified(r)], ['Arrival', '#729'])

    def test_library_index_rule_matches(self):
        db = sqlite3.connect(':memory:')
        db.execute('CREATE TABLE items (body TEXT)')
        db.executemany('INSERT INTO items VALUES (?)', [(json.dumps(r),) for r in self.ROWS])
        self.assertEqual([r[0] for r in db.execute(IDENTIFIED_SQL)], ['#729', 'Arrival'])


if __name__ == '__main__':
    unittest.main()
