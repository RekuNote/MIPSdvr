"""Tiny clips get no download row when a full-size version exists (Release54)."""
from pathlib import Path
import sys,unittest
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
with patch.dict(sys.modules,{'jellyfin_artwork':SimpleNamespace(shared_artwork=None)}):
    from jellyfin_ondemand import OnDemand

DELIVERY={'type':'partnerInfo','partnerId':'tivo:pt.1610612738','name':'Download from Jellyfin (US)','displayName':'Download from Jellyfin (US)','displayRank':1002}


def demand(sizes):
    value=object.__new__(OnDemand)
    value.source=SimpleNamespace(client=object())
    value.items={n:{'MediaSources':[{'Size':size}]} for n,size in sizes.items()}
    value.ensure_item=lambda n:None
    value.offer=lambda n:{'partnerId':'tivo:pt.2147483001','transportType':'ipVod','offerId':f'tivo:of.{n}'}
    value.download_offer=lambda n:{'partnerId':f'tivo:pt.dl{n}','transportType':'dod','offerId':f'tivo:of.{n+0x70000000}'}
    return value


class DownloadVersionPartnerTest(unittest.TestCase):
    def test_clips_get_no_download_row_when_a_full_version_exists(self):
        groups=demand({1:9_900_000_000,2:5_600_000,3:3_500_000_000}).offer_groups([1,2,3])
        downloads=[g for g in groups if g['example']['transportType']=='dod']
        self.assertEqual(sorted(g['example']['offerId'] for g in downloads),[f'tivo:of.{1+0x70000000}',f'tivo:of.{3+0x70000000}'])

    def test_only_clips_still_offer_downloads(self):
        groups=demand({1:5_000_000,2:6_000_000}).offer_groups([1,2])
        self.assertEqual(sum(g['example']['transportType']=='dod' for g in groups),2)


if __name__=='__main__':unittest.main()
