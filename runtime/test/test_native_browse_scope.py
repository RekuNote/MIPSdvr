import unittest
from native_browse_scope import NativeBrowseScope,ROOT

class BrowseScope(unittest.TestCase):
 def setUp(self):
  self.now=100;self.scope=NativeBrowseScope(lambda:self.now)
  self.route={'type':'mixSearch','entryPoint':'opente3OnDemand'}
  self.reply={'type':'mixList','mix':[{'mixId':ROOT}]}
  # Captured native VOD leftNavigation query after the owned root response.
  self.query={'type':'mixMappingSearch','count':11,'offset':0,'orderBy':['displayRank']}
 def test_actual_missing_parent_request_is_bound_once_to_explicit_owned_root(self):
  self.scope.observe(self.route,self.reply)
  result=self.scope.request(self.query)
  self.assertEqual(result['parentMixId'],[ROOT]);self.assertNotIn('parentMixId',self.query)
  self.assertIs(self.scope.request(self.query),self.query)
 def test_no_global_interception_cross_connection_or_expired_context(self):
  self.assertIs(self.scope.request(self.query),self.query)
  self.scope.observe(self.route,self.reply)
  self.assertIs(NativeBrowseScope().request(self.query),self.query)
  self.now+=16;self.assertIs(self.scope.request(self.query),self.query)
 def test_other_provider_or_explicit_filters_remain_unchanged(self):
  for key in ('parentMixId','parentEntryPoint','mixMappingId','objectIdAndType','entryPoint'):
   self.scope.observe(self.route,self.reply)
   value={**self.query,key:['foreign']};self.assertIs(self.scope.request(value),value)
  self.scope.observe({'type':'mixSearch','entryPoint':'foreign'},self.reply)
  self.assertIs(self.scope.request(self.query),self.query)
 def test_navigation_and_failed_root_clear_scope(self):
  self.scope.observe(self.route,self.reply)
  self.scope.request({'type':'mixSearch','entryPoint':'other'})
  self.assertIs(self.scope.request(self.query),self.query)
  self.scope.observe(self.route,{'type':'error'})
  self.assertIs(self.scope.request(self.query),self.query)

if __name__=='__main__':unittest.main()
