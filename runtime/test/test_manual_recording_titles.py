import unittest
from native_recording_metadata import NativeRecordingMetadata,recording_titles

class ManualTitles(unittest.TestCase):
 def test_all_native_display_titles_change_without_mutating_recording_data(self):
  row={'type':'recording','recordingId':'tivo:rc.42','title':'Manual: Teen Titans Go!',
       'shortTitle':'Manual: Teen Titans Go!','collectionTitle':'Manual: Teen Titans Go!',
       'episodeTitle':'Legs','bookmarkPosition':7000,'channel':{'channelNumber':'704'}}
  before={**row};result=recording_titles(row)
  self.assertEqual(result['title'],'Teen Titans Go!');self.assertEqual(result['shortTitle'],result['title'])
  self.assertEqual(result['collectionTitle'],result['title']);self.assertEqual(result['recordingId'],row['recordingId'])
  self.assertEqual(result['episodeTitle'],'Legs');self.assertEqual(result['bookmarkPosition'],7000);self.assertEqual(row,before)
 def test_native_reply_path_cleans_even_when_optional_metadata_is_unavailable(self):
  value=NativeRecordingMetadata.__new__(NativeRecordingMetadata)
  value.series_art=lambda row:row;value.native_base=lambda row:row;value.lookup=lambda row:None
  row={'type':'recording','recordingId':'tivo:rc.42','title':'Manual: A show'}
  self.assertEqual(value.adapt_item(row)['title'],'A show');self.assertEqual(row['title'],'Manual: A show')
 def test_unowned_library_titles_and_empty_labels_are_preserved(self):
  value=NativeRecordingMetadata.__new__(NativeRecordingMetadata)
  row={'type':'collection','collectionId':'tivo:cl.600000000','title':'Manual: A real title'}
  self.assertIs(value.adapt_item(row),row)
  self.assertEqual(recording_titles({'title':'Manual:'})['title'],'Manual:')

if __name__=='__main__':unittest.main()
