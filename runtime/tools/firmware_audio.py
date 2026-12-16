"""Play PCM submitted by the original firmware's Nexus AudioPlayback client."""
import argparse
import array
import ctypes
import ctypes.util
import os
from ctypes import wintypes
import select
import socket
import struct
import sys
import threading
import time
import wave
from host_performance import low_end

HEADER = struct.Struct('>4sIIIII')


def decode(packet):
    if len(packet) <= HEADER.size:
        raise ValueError('Truncated PCM packet')
    magic, channel, sequence, rate, bits, flags = HEADER.unpack_from(packet)
    channels = flags & 255
    if magic != b'OTAU' or channel >= 4 or not 8000 <= rate <= 192000 or bits not in (8, 16, 24, 32) or channels not in (1, 2):
        raise ValueError('Unsupported PCM packet')
    pcm = packet[HEADER.size:]
    if len(pcm) % (channels * bits // 8):
        raise ValueError('Incomplete PCM sample')
    # This Nexus interface consumes big-endian PCM. HPK swaps little-endian
    # input into that hardware order (TvHpkOutputPcmChannel, IDA 0x812d4).
    # WinMM/WAV consume little-endian samples. Preserve every sample value.
    little_endian = channel == 3 and bool(flags & 0x200)
    if bits == 16 and not little_endian:
        samples = array.array('H', pcm)
        samples.byteswap()
        pcm = samples.tobytes()
    elif bits > 16 and not little_endian:
        width = bits // 8
        pcm = b''.join(pcm[at:at + width][::-1] for at in range(0, len(pcm), width))
    # Windows PCM uses unsigned 8-bit and signed samples at larger widths.
    signed = bool(flags & 256)
    if signed == (bits == 8):
        pcm = bytearray(pcm)
        for at in range(bits // 8 - 1, len(pcm), bits // 8):
            pcm[at] ^= 128
        pcm = bytes(pcm)
    return channel, sequence, (rate, bits, channels), pcm


class WaveFormat(ctypes.Structure):
    _pack_ = 1
    _fields_ = [('tag', wintypes.WORD), ('channels', wintypes.WORD),
                ('rate', wintypes.DWORD), ('average', wintypes.DWORD),
                ('align', wintypes.WORD), ('bits', wintypes.WORD), ('extra', wintypes.WORD)]


class WaveHeader(ctypes.Structure):
    _fields_ = [('data', ctypes.c_void_p), ('length', wintypes.DWORD),
                ('recorded', wintypes.DWORD), ('user', ctypes.c_size_t),
                ('flags', wintypes.DWORD), ('loops', wintypes.DWORD),
                ('next', ctypes.c_void_p), ('reserved', ctypes.c_size_t)]


LOW_END=sys.platform=='linux' and low_end()  # SDL audio process layout is selected at startup.


class PcmBuffer:
    """Coalesce tiny UDP fragments and absorb media scheduling jitter.

    Device writes contain complete samples in 20 ms blocks. A media stream
    starts with 80 ms queued; short UI effects start immediately and flush
    their final partial block on idle.
    """
    def __init__(self,format,media=False,slow=None):
        rate,bits,channels=format
        self.align=bits//8*channels
        self.block=max(1,rate//50)*self.align
        # A busy two-core machine delivers packets up to about 80 ms late.
        slow=sys.platform=='linux' and low_end() if slow is None else slow
        self.prefill=self.block*(4 if media or slow else 0)
        self.media=media;self.started=False;self.data=bytearray();self.last=None
    def push(self,pcm,now):
        if self.last is not None and now-self.last>.2:self.started=False
        self.last=now;self.data.extend(pcm)
    def ready(self,now):
        if not self.started and len(self.data)>=self.prefill:self.started=True
        if not self.started and (self.media or self.last is None or now-self.last<.1 or not self.data):return []
        result=[]
        while len(self.data)>=self.block:
            result.append(bytes(self.data[:self.block]));del self.data[:self.block]
        # The end of a short effect must play even if it never filled the buffer.
        if not self.media and self.data and self.last is not None and now-self.last>=(.02 if not self.prefill else .1):
            self.started=True
            result.append(bytes(self.data));self.data.clear()
        return result


def quiet(block):
    """16-bit silence, allowing for a little dither."""
    samples=array.array('h',block[:len(block)//2*2])
    return not samples or max(samples)<=8 and min(samples)>=-8


def without_tail(blocks,queued,limit):
    """Drop silence that would only delay the next menu sound.

    The firmware sends each 80 ms beep with half a second of silence, faster
    than it plays. Playing it all put quick presses up to a second behind.
    """
    kept=[]
    for block in blocks:
        if queued>=limit and quiet(block):continue
        kept.append(block);queued+=len(block)
    return kept


class WaveOut:
    def __init__(self, format):
        if sys.platform != 'win32':
            raise OSError('Firmware PCM playback currently supports Windows')
        self.api = ctypes.WinDLL('winmm')
        self.handle = ctypes.c_void_p()
        self.pending = []
        self.writes=self.underruns=0
        rate, bits, channels = format
        align = channels * bits // 8
        self.format = WaveFormat(1, channels, rate, rate * align, align, bits, 0)
        self.api.waveOutOpen.argtypes = [ctypes.POINTER(ctypes.c_void_p), wintypes.UINT,
                                        ctypes.POINTER(WaveFormat), ctypes.c_size_t, ctypes.c_size_t, wintypes.DWORD]
        for name in ('waveOutPrepareHeader', 'waveOutWrite', 'waveOutUnprepareHeader'):
            getattr(self.api, name).argtypes = [ctypes.c_void_p, ctypes.POINTER(WaveHeader), wintypes.UINT]
        self.api.waveOutReset.argtypes = [ctypes.c_void_p]
        self.api.waveOutClose.argtypes = [ctypes.c_void_p]
        result = self.api.waveOutOpen(ctypes.byref(self.handle), 0xffffffff, ctypes.byref(self.format), 0, 0, 0)
        if result:
            raise OSError(f'waveOutOpen returned {result}')

    def play(self, blocks, media):
        for block in blocks:self.write(block)

    def reap(self):
        while self.pending and self.pending[0][0].flags & 1:
            header, data = self.pending.pop(0)
            self.api.waveOutUnprepareHeader(self.handle, ctypes.byref(header), ctypes.sizeof(header))

    def write(self, pcm):
        self.reap()
        if self.writes and not self.pending:self.underruns+=1
        # Bound latency if the host device stalls.
        if sum(h.length for h, _ in self.pending) > self.format.average:
            self.api.waveOutReset(self.handle)
            self.reap()
        data = ctypes.create_string_buffer(pcm)
        header = WaveHeader(ctypes.addressof(data), len(pcm), 0, 0, 0, 0, None, 0)
        result = self.api.waveOutPrepareHeader(self.handle, ctypes.byref(header), ctypes.sizeof(header))
        if result:
            raise OSError(f'waveOutPrepareHeader returned {result}')
        result = self.api.waveOutWrite(self.handle, ctypes.byref(header), ctypes.sizeof(header))
        if result:
            self.api.waveOutUnprepareHeader(self.handle, ctypes.byref(header), ctypes.sizeof(header))
            raise OSError(f'waveOutWrite returned {result}')
        self.pending.append((header, data))
        self.writes+=1

    def close(self):
        self.api.waveOutReset(self.handle)
        self.reap()
        self.api.waveOutClose(self.handle)


class SdlAudioSpec(ctypes.Structure):
    _fields_ = [('freq',ctypes.c_int),('format',ctypes.c_uint16),('channels',ctypes.c_uint8),
                ('silence',ctypes.c_uint8),('samples',ctypes.c_uint16),('padding',ctypes.c_uint16),
                ('size',ctypes.c_uint32),('callback',ctypes.c_void_p),('userdata',ctypes.c_void_p)]


class LinuxAudioOut:
    """SDL queued PCM through the logged-in Linux user's audio server."""
    def __init__(self, format):
        self.api=ctypes.CDLL((ctypes.util.find_library('SDL2') or ctypes.util.find_library('SDL2-2.0')))
        self.api.SDL_InitSubSystem.argtypes=[ctypes.c_uint32]
        self.api.SDL_OpenAudioDevice.argtypes=[ctypes.c_char_p,ctypes.c_int,ctypes.POINTER(SdlAudioSpec),ctypes.POINTER(SdlAudioSpec),ctypes.c_int]
        self.api.SDL_OpenAudioDevice.restype=ctypes.c_uint32
        self.api.SDL_QueueAudio.argtypes=[ctypes.c_uint32,ctypes.c_void_p,ctypes.c_uint32]
        self.api.SDL_GetQueuedAudioSize.argtypes=[ctypes.c_uint32]
        self.api.SDL_GetQueuedAudioSize.restype=ctypes.c_uint32
        for name in ('SDL_CloseAudioDevice','SDL_ClearQueuedAudio'):
            getattr(self.api,name).argtypes=[ctypes.c_uint32]
        self.api.SDL_PauseAudioDevice.argtypes=[ctypes.c_uint32,ctypes.c_int]
        self.api.SDL_GetError.restype=ctypes.c_char_p
        rate,bits,channels=format
        formats={8:0x0008,16:0x8010,32:0x8020}
        if bits not in formats:raise OSError('Unsupported Linux output PCM width')
        if self.api.SDL_InitSubSystem(0x10):raise OSError(self.api.SDL_GetError().decode())
        wanted=SdlAudioSpec(freq=rate,format=formats[bits],channels=channels,samples=1024)
        self.device=self.api.SDL_OpenAudioDevice(None,0,ctypes.byref(wanted),None,0)
        if not self.device:raise OSError(self.api.SDL_GetError().decode())
        self.average=rate*bits//8*channels;self.writes=self.underruns=0
        self.api.SDL_PauseAudioDevice(self.device,0)
    def reap(self):pass
    def play(self,blocks,media):
        # One call: SDL could otherwise take its next period between two
        # pieces of a short sound and fill the rest with silence.
        if not media:blocks=without_tail(blocks,self.api.SDL_GetQueuedAudioSize(self.device),self.average//10)
        if blocks:self.write(b''.join(blocks))
    def write(self,pcm):
        queued=self.api.SDL_GetQueuedAudioSize(self.device)
        if self.writes and not queued:self.underruns+=1
        if queued>self.average:self.api.SDL_ClearQueuedAudio(self.device)
        if self.api.SDL_QueueAudio(self.device,ctypes.c_char_p(pcm),len(pcm)):
            raise OSError(self.api.SDL_GetError().decode())
        self.writes+=1
    def close(self):self.api.SDL_CloseAudioDevice(self.device)


class PacketSource:
    def __init__(self,tcp_port=None):self.port=tcp_port;self.socket=None;self.pending=bytearray()
    def __enter__(self):
        if self.port is None:
            self.socket=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
            self.socket.bind(('127.0.0.1',11403));self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_RCVBUF,512*1024)
        return self
    def __exit__(self,*unused):
        if self.socket:self.socket.close()
    def packet(self):
        try:return self._packet()
        except (OSError,ConnectionError):
            if self.port is None:raise
            if self.socket:self.socket.close()
            self.socket=None;self.pending.clear();return None
    def _packet(self):
        if self.port is not None and self.socket is None:
            try:
                self.socket=socket.create_connection(('127.0.0.1',self.port),timeout=.1)
                self.socket.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
            except OSError:self.socket=None;time.sleep(.05);return None
        if self.port is not None and len(self.pending)>=4:
            length=struct.unpack_from('>I',self.pending)[0]
            if not 24<length<=65536:raise ValueError('Invalid audio transport packet')
            if len(self.pending)>=length+4:
                packet=bytes(self.pending[4:length+4]);del self.pending[:length+4]
                return packet,('linux-audio',0)
        if not select.select([self.socket],[],[],.05)[0]:return None
        if self.port is None:return self.socket.recvfrom(65536)
        data=self.socket.recv(65536)
        if not data:
            self.socket.close();self.socket=None;self.pending.clear();return None
        self.pending.extend(data);return self.packet()

def receive(stop, report=print, wav_path=None, play=True,tcp_port=None,mute_media=None):
    outputs = {}
    buffers = {}
    recording = None
    packets = nonzero = 0
    last_sequence = {}
    try:
        with PacketSource(tcp_port) as source:
            report('Firmware audio output ready')
            while not stop.is_set():
                incoming=source.packet()
                if mute_media and mute_media():
                    for stream in list(outputs):
                        if stream[1]==3:
                            outputs.pop(stream)[1].close();buffers.pop(stream,None)
                if incoming is None:
                    for stream,(_,output) in outputs.items():
                        output.play(buffers[stream].ready(time.monotonic()),stream[1]==3)
                        output.reap()
                    continue
                packet,peer=incoming
                try:
                    channel, sequence, format, pcm = decode(packet)
                except ValueError:
                    continue
                packets += 1
                nonzero += any(pcm)
                stream = (peer, channel)
                if channel==3 and mute_media and mute_media():continue
                if stream in last_sequence and sequence != (last_sequence[stream] + 1) & 0xffffffff:
                    report(f'Firmware audio discontinuity on channel {channel}')
                last_sequence[stream] = sequence
                if play:
                    if stream not in outputs or outputs[stream][0] != format:
                        if stream in outputs:
                            outputs[stream][1].close()
                        outputs[stream] = (format, (WaveOut if sys.platform=='win32' else LinuxAudioOut)(format))
                        buffers[stream]=PcmBuffer(format,media=channel==3)
                    buffers[stream].push(pcm,time.monotonic())
                    outputs[stream][1].play(buffers[stream].ready(time.monotonic()),channel==3)
                if wav_path:
                    if recording is None:
                        recording = wave.open(str(wav_path), 'wb')
                        recording.setparams((format[2], format[1] // 8, format[0], 0, 'NONE', 'not compressed'))
                        recording_format = format
                    if format == recording_format:
                        recording.writeframesraw(pcm)
    except OSError as exc:
        report(f'Firmware audio unavailable: {exc}')
    finally:
        for stream,(_,output) in outputs.items():
            if stream[1]==3:report(f'Decoded media audio: {output.writes} device blocks, {output.underruns} empty-queue writes')
            output.close()
        if recording:
            recording.close()
        report(f'Firmware audio: {packets} packets, {nonzero} with nonzero PCM')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--wav')
    parser.add_argument('--seconds', type=float, default=30)
    parser.add_argument('--no-play', action='store_true')
    args = parser.parse_args()
    stop = threading.Event()
    timer = threading.Timer(args.seconds, stop.set)
    timer.start()
    try:
        receive(stop, wav_path=args.wav, play=not args.no_play)
    finally:
        stop.set()
        timer.cancel()
