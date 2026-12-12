import unittest
from episode_display import episode_title

class EpisodeDisplay(unittest.TestCase):
 def test_actual_filename_labels_keep_episode_titles_and_specials(self):
  self.assertEqual(episode_title({'Name':'Family.Guy.S-1E01.Peter.Peter.Pumpkin.Cheater'}),'Peter Peter Pumpkin Cheater')
  self.assertEqual(episode_title({'Name':'Family.Guy.S00E01.Halloween'}),'Halloween')
 def test_release_suffix_is_removed_but_normal_punctuation_is_unchanged(self):
  self.assertEqual(episode_title({'Name':'Family.Guy.S01E02.I.Never.Met.the.Dead.Man.1080p.WEB-DL.x264.mkv'}),'I Never Met the Dead Man')
  self.assertEqual(episode_title({'Name':'Brian & Stewie: Part 1'}),'Brian & Stewie: Part 1')
 def test_no_metadata_or_identity_mutation_and_missing_title_has_finite_fallback(self):
  item={'Id':'owned','Name':'Family.Guy.S01E02.mkv','IndexNumber':2};before=dict(item)
  self.assertEqual(episode_title(item),'Episode 2');self.assertEqual(item,before)

if __name__=='__main__':unittest.main()
