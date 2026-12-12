"""Bind the stock VOD root's next child query to its explicit local route.

Encore leftNavigation omits its parent filter after an entry-point root.
Keep this short-lived context per MRPC connection, never across clients.
"""
import time

ROOT='tivo:mx.2147482999'

class NativeBrowseScope:
    def __init__(self,clock=time.monotonic):
        self.clock=clock;self.pending=None

    def request(self,request):
        if not isinstance(request,dict):return request
        kind=request.get('type')
        if kind=='mixSearch':self.pending=None
        if kind!='mixMappingSearch':return request
        pending=self.pending;self.pending=None
        if (pending is None or not 0<=self.clock()-pending<=15 or
                any(request.get(key) for key in ('parentMixId','parentEntryPoint','mixMappingId','objectIdAndType','entryPoint'))):
            return request
        return {**request,'parentMixId':[ROOT]}

    def observe(self,request,reply):
        if (request.get('type')=='mixSearch' and request.get('entryPoint')=='opente3OnDemand' and
                isinstance(reply,dict) and reply.get('type')=='mixList' and
                len(reply.get('mix') or [])==1 and reply['mix'][0].get('mixId')==ROOT):
            self.pending=self.clock()
