"""Minimal PSI for hardware-configured H.264/PES inputs lacking program tables."""
import struct

def crc32(data):
    value=0xffffffff
    for byte in data:
        value^=byte<<24
        for _ in range(8):value=((value<<1)^ (0x04c11db7 if value&0x80000000 else 0))&0xffffffff
    return value

def section_packet(pid,section):
    section+=struct.pack('>I',crc32(section))
    payload=b'\0'+section
    return bytes((0x47,0x40|(pid>>8),pid&255,0x10))+payload+bytes((255,))*(184-len(payload))

def program_tables(video_pid,audio_pid,stream_type):
    if not (0<video_pid<0x1fff and 0<audio_pid<0x1fff and video_pid!=audio_pid):raise ValueError('Invalid native AV PIDs')
    pmt=0x1ffe
    while pmt in (video_pid,audio_pid):pmt-=1
    pat=bytes((0,0xb0,13,0,1,0xc1,0,0,0,1,0xe0|(pmt>>8),pmt&255))
    table=bytes((2,0xb0,23,0,1,0xc1,0,0,0xe0|(video_pid>>8),video_pid&255,0xf0,0,
                 0x1b,0xe0|(video_pid>>8),video_pid&255,0xf0,0,
                 stream_type,0xe0|(audio_pid>>8),audio_pid&255,0xf0,0))
    return section_packet(0,pat)+section_packet(pmt,table)

def audio_stream_type(packet,pid):
    if len(packet)!=188 or packet[0]!=0x47 or not packet[1]&0x40 or not packet[3]&0x10:return None
    if ((packet[1]&31)<<8|packet[2])!=pid:return None
    at=4+(1+packet[4] if packet[3]&0x20 else 0)
    pes=packet[at:]
    if len(pes)<9 or pes[:3]!=b'\0\0\1':return None
    audio=pes[9+pes[8]:]
    if len(audio)<7:return None
    if audio[0]==0xff and audio[1]&0xf6==0xf0:return 0x0f # ADTS AAC
    if audio[0]==0x56 and audio[1]&0xe0==0xe0:return 0x11 # LATM/LOAS
    if audio[:2]==b'\x0b\x77':return 0x81 # AC-3
    if audio[0]==0xff and audio[1]&0xe0==0xe0 and audio[1]&6:return 3 if audio[1]&8 else 4
    return None
