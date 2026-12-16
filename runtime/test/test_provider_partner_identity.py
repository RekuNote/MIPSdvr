"""Live-source choice cannot overwrite an unrelated VOD provider's native label."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
with patch.dict(sys.modules,{'jellyfin_artwork':SimpleNamespace(shared_artwork=None)}):
    from jellyfin_ondemand import OnDemand,PARTNER_ID


class ProviderIdentity(unittest.TestCase):
    def setUp(self):
        self.primary=SimpleNamespace(provider_section='jellyfin',provider_name='Jellyfin')
        self.second=SimpleNamespace(provider_section='jellyfin.2',provider_name='Jellyfin (US)')
        self.local=SimpleNamespace(provider_section='jellyfin.local',provider_name='Local Channels')
        self.sources=[('jellyfin',self.primary),('jellyfin.2',self.second),('jellyfin.local',self.local)]
        self.demand=OnDemand.__new__(OnDemand)
        self.demand.source=SimpleNamespace(sources=self.sources,client=object(),
                                          preferred_section='jellyfin.local',source_for=lambda identity:self.primary)
    def test_primary_and_every_numeric_id_keep_their_existing_values(self):
        self.assertEqual(self.demand.partner('jellyfin')['partnerId'],PARTNER_ID)
        for section,index in [('jellyfin',1),('jellyfin.0',0),('jellyfin.1',1),('jellyfin.2',2),('jellyfin.17',17)]:
            self.assertEqual(self.demand.partner(section)['partnerId'],f'tivo:pt.{2147482999+index}')
            self.assertEqual(self.demand.download_partner(section)['partnerId'],f'tivo:pt.{0x60000000+index}')
    def test_local_source_does_not_overwrite_primary_stream_or_download_labels(self):
        partners=self.demand.partners();native_cache={row['partnerId']:row for row in partners}
        self.assertEqual(len(native_cache),len(partners))
        self.assertEqual(native_cache[self.demand.partner('jellyfin')['partnerId']]['displayName'],'Jellyfin')
        self.assertEqual(native_cache[self.demand.download_partner('jellyfin')['partnerId']]['displayName'],'Download from Jellyfin')
        self.assertEqual(native_cache[self.demand.partner('jellyfin.local')['partnerId']]['displayName'],'Local Channels')
        self.assertEqual(native_cache[self.demand.download_partner('jellyfin.local')['partnerId']]['displayName'],'Download from Local Channels')
    def test_named_ids_are_unique_stable_and_disjoint_for_each_delivery_type(self):
        self.sources.append(('jellyfin.archive',SimpleNamespace(provider_name='Archive')))
        first={(section,download):self.demand.partner_identity(section,download) for section,_ in self.sources for download in (False,True)}
        self.assertEqual(len(set(first.values())),len(first))
        self.sources.reverse()
        self.assertEqual(first,{(section,download):self.demand.partner_identity(section,download) for section,_ in self.sources for download in (False,True)})
    def test_hash_collisions_resolve_deterministically_instead_of_overwriting(self):
        self.sources.append(('jellyfin.archive',SimpleNamespace(provider_name='Archive')))
        with patch('jellyfin_ondemand.zlib.crc32',return_value=123):
            first=[self.demand.partner_identity(section) for section in ('jellyfin.local','jellyfin.archive')]
            self.sources.reverse()
            self.assertNotEqual(first[0],first[1])
            self.assertEqual(first,[self.demand.partner_identity(section) for section in ('jellyfin.local','jellyfin.archive')])
    def test_actual_vod_offer_keeps_its_owner_when_local_is_preferred_live_source(self):
        number=0x20000001;identity='1'*32
        self.demand.items={number:dict(Id=identity,Name='Fixture movie',Type='Movie',_server='jellyfin')}
        self.demand.content=lambda *args,**kwargs:dict(type='content',title='Fixture movie')
        self.demand.asset=lambda value,**kw:dict(type='asset',assetId=f'tivo:as.{value}')
        offer=self.demand.offer(number)
        native_cache={row['partnerId']:row for row in self.demand.partners()}
        self.assertEqual(offer['partnerInfo']['displayName'],'Jellyfin')
        self.assertEqual(native_cache[offer['partnerId']]['displayName'],'Jellyfin')
        self.assertIs(self.demand.source.source_for(identity),self.primary)


if __name__=='__main__':unittest.main(verbosity=2)
