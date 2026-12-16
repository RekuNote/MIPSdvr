"""My Shows bookmarks carry the info-pane artwork and text (Release52)."""
import unittest

from native_download_inventory import bookmark_projection


IMAGES = [{'type': 'image', 'imageUrl': 'http://127.0.0.1/art/1', 'imageType': kind,
           'width': 480, 'height': 360}
          for kind in ('showcaseBanner', 'tvShowSeriesLogo', 'moviePoster')]
RECORD = {'collectionId': 'tivo:cl.743139948', 'contentId': 'tivo:ct.743139948',
          'createDate': '2026-12-02 00:46:29'}


def collection(kind):
    return {'type': 'collection', 'collectionId': RECORD['collectionId'], 'title': 'Coherence',
            'description': 'Four couples gather for dinner.', 'collectionType': kind,
            'hasBroadbandOffers': False, 'image': IMAGES}


class BookmarkProjectionTest(unittest.TestCase):
    def test_movie_bookmark_has_images_and_collection(self):
        movie = {'Name': 'Coherence', 'Type': 'Movie', 'Overview': 'Four couples gather for dinner.',
                 'ProductionYear': 2014}
        row = bookmark_projection(743139948, movie, dict(RECORD), 'tsn:*UNSET*',
                                  collection=collection('movie'))
        self.assertEqual(row['myShowsItemId'], 'tivo:ctl.743139948')
        self.assertEqual(row['contentId'], RECORD['contentId'])
        self.assertEqual(row['image'], IMAGES)
        self.assertEqual(row['collectionForCollectionId']['description'], 'Four couples gather for dinner.')
        self.assertEqual(row['levelOfDetail'], 'medium')
        self.assertEqual(row['attribute'], ['movie'])  # the pane's only film check
        self.assertFalse(row['isFolder'])

    def test_series_bookmark_opens_programme_actions_and_keeps_series_art(self):
        series = {'Name': 'Example', 'Type': 'Series', 'Overview': 'A series.', 'ChildCount': 3}
        row = bookmark_projection(5, series, {'collectionId': 'tivo:cl.5', 'createDate': 'x'}, '-',
                                  collection=collection('series'))
        self.assertFalse(row['isFolder'])
        self.assertEqual(row['myShowsItemId'],'tivo:cl.5')
        self.assertNotIn('contentId',row)
        self.assertEqual(row['count'], 3)
        self.assertEqual(row['image'], IMAGES)
        self.assertEqual(row['collectionForCollectionId']['collectionType'], 'series')

    def test_movie_without_collection_is_unchanged(self):
        movie = {'Name': 'Plain', 'Type': 'Movie'}
        row = bookmark_projection(7, movie, dict(RECORD), '-')
        self.assertNotIn('image', row)
        self.assertNotIn('collectionForCollectionId', row)
        self.assertEqual(row['contentId'], RECORD['contentId'])


if __name__ == '__main__':
    unittest.main()
