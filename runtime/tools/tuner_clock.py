"""Observe TS clocks and retain one timestamp epoch per actual tuner channel.

The clock observer never modifies bytes. A separately verified exact HLS
overlap may keep a replacement mux on the previous native output timeline.
"""
import math
import time

CLOCK_RATE=90000
WRAP=1<<33
HALF_WRAP=WRAP>>1


def unwrap(value,reference):
    return value if reference is None else reference+(value-reference+HALF_WRAP)%WRAP-HALF_WRAP


def pes_stamp(value,prefix):
    if len(value)!=5 or value[0]>>4!=prefix or not all(value[at]&1 for at in (0,2,4)):return None
    return ((value[0]>>1)&7)<<30|value[1]<<22|(value[2]>>1)<<15|value[3]<<7|value[4]>>1


class ClockStats:
    """Bounded packet/PES header observer, including 33-bit timestamp wrap."""
    def __init__(self):
        self.tail=b'';self.headers={};self.first_wall=None;self.last_wall=None;self.last=None
        self.ticks=0;self.samples=0;self.forward_jumps=0;self.backward_jumps=0
        self.reference=None;self.highwater=None;self.last_pcr=None;self.pts_samples=0;self.dts_samples=0
        self.streams=0;self.stream_offset=0;self.discontinuities=0

    def begin_stream(self,offset):
        # A fragment from the old socket cannot be joined to a new mux packet.
        self.tail=b'';self.headers.clear();self.streams+=1;self.stream_offset=offset
        anchor=int(offset*CLOCK_RATE)
        self.reference=max(anchor,self.highwater) if self.highwater is not None else anchor

    def observe_stamp(self,value):
        value=unwrap(value,self.reference)
        if self.highwater is None or value>self.highwater:self.highwater=value
        self.reference=self.highwater
        return value

    def pes(self,pid,packet,payload):
        counter=packet[3]&15
        if packet[1]&0x40:
            # PAT/PMT and other sections fail the prefix check below. Retain
            # only a small header, even when PES begins at the packet edge.
            self.headers.pop(pid,None)
            if len(self.headers)>=64:self.headers.pop(next(iter(self.headers)))
            self.headers[pid]=(b'',counter)
        elif pid not in self.headers:return
        else:
            _,previous=self.headers[pid]
            if counter==previous:return  # Retransmitted payload packet.
            if counter!=(previous+1)&15:self.headers.pop(pid,None);return
        data,_=self.headers[pid];data=(data+payload)[:19]
        self.headers[pid]=(data,counter)
        if len(data)<3:return
        if data[:3]!=b'\x00\x00\x01':self.headers.pop(pid,None);return
        if len(data)<9:return
        if not (data[3] in (0xbd,0xfd) or 0xc0<=data[3]<=0xef) or data[6]&0xc0!=0x80:
            self.headers.pop(pid,None);return
        flags=data[7]>>6;required=19 if flags==3 else 14 if flags==2 else 9
        if data[8]<required-9:self.headers.pop(pid,None);return
        if len(data)<required:return
        self.headers.pop(pid,None)
        if flags not in (2,3):return
        value=pes_stamp(data[9:14],3 if flags==3 else 2)
        if value is not None:self.observe_stamp(value);self.pts_samples+=1
        if flags==3:
            value=pes_stamp(data[14:19],1)
            if value is not None:self.observe_stamp(value);self.dts_samples+=1

    def feed(self,data):
        data=self.tail+data;count=len(data)//188;now=time.monotonic()
        for at in range(0,count*188,188):
            packet=data[at:at+188]
            if packet[0]!=0x47 or packet[1]&0x80:continue
            pid=((packet[1]&31)<<8)|packet[2];control=(packet[3]>>4)&3;start=4
            if control&2:
                length=packet[4]
                if length>183:continue
                start+=1+length
                if length>=1:self.discontinuities+=bool(packet[5]&0x80)
                if length>=7 and packet[5]&0x10:
                    value=(packet[6]<<25)|(packet[7]<<17)|(packet[8]<<9)|(packet[9]<<1)|(packet[10]>>7)
                    observed=self.observe_stamp(value)
                    if self.last_pcr is not None:
                        delta=observed-self.last_pcr
                        self.ticks+=delta;self.forward_jumps+=delta>CLOCK_RATE;self.backward_jumps+=delta<0
                    if self.first_wall is None:self.first_wall=now
                    self.last_wall=now;self.last=value;self.last_pcr=observed;self.samples+=1
            if control&1 and not packet[3]&0xc0 and start<188:self.pes(pid,packet,packet[start:])
        self.tail=data[count*188:]

    def snapshot(self):
        return dict(samples=self.samples,pcr_seconds=self.ticks/CLOCK_RATE,
                    wall_seconds=self.last_wall-self.first_wall if self.first_wall is not None else 0,
                    forward_jumps=self.forward_jumps,backward_jumps=self.backward_jumps,
                    pts_samples=self.pts_samples,dts_samples=self.dts_samples,
                    highest_timestamp_seconds=self.highwater/CLOCK_RATE if self.highwater is not None else None,
                    upstream_reopens=max(0,self.streams-1),stream_timestamp_offset=self.stream_offset,
                    discontinuities=self.discontinuities)


class TuneEpoch:
    """A tuner-owned identity and clock survive connection/consumer lifetimes."""
    def __init__(self,identity):
        self.identity=identity;self.origin=None;self.clock=ClockStats()
        from tuner_overlap import Epoch
        self.continuity=Epoch()
    def offset(self,now=None):
        now=time.monotonic() if now is None else now
        if self.origin is None:self.origin=now
        # FFmpeg's duration parser rejects Python's tiny scientific-notation
        # floats. Round UP to milliseconds so str(offset) stays decimal and
        # never lowers the wall/high-water boundary.
        elapsed=math.ceil(max(0,now-self.origin)*1000)
        floor=(self.clock.highwater+9000+89)//90 if self.clock.highwater is not None else 0
        return max(elapsed,floor)/1000
