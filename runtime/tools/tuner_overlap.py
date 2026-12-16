"""Exact bounded MPEG-TS overlap across one native tuner's mux generations.

Comparison includes every packet in order. Only mux timestamps, continuity
counters and the mux's initial discontinuity flags are normalized. Source PES
provenance is supplied by hls_continuity_source; a download is never a commit.
"""
from collections import deque
import hashlib

P = 188
WRAP = 1 << 33
HISTORY = P * 4096
PREFIX = 8 * 1024 * 1024
WITNESS = 256
MAX_PES = 1024 * 1024
MAX_PENDING = 2 * 1024 * 1024


def stamp(data):
    if len(data) != 5 or any(not data[n] & 1 for n in (0, 2, 4)):
        raise ValueError('Invalid PES timestamp')
    return ((data[0] >> 1) & 7) << 30 | data[1] << 22 | (data[2] >> 1) << 15 | data[3] << 7 | data[4] >> 1


def write_stamp(data, value):
    value %= WRAP
    return bytes([(data[0] & 0xf1) | ((value >> 29) & 14), (value >> 22) & 255,
                  ((value >> 14) & 254) | 1, (value >> 7) & 255, ((value << 1) & 254) | 1])


def pcr(packet):
    if packet[3] & 0x20 and packet[4] >= 7 and packet[5] & 0x10:
        return packet[6] << 25 | packet[7] << 17 | packet[8] << 9 | packet[9] << 1 | packet[10] >> 7
    return None


def fields(packet):
    if len(packet) != P or packet[0] != 0x47 or packet[1] & 0x80 or packet[3] & 0xc0:
        raise ValueError('Unsupported transport packet')
    pid = (packet[1] & 31) << 8 | packet[2]
    control = packet[3] >> 4 & 3
    start = 4
    if control & 2:
        if packet[4] > 183:
            raise ValueError('Invalid adaptation field')
        start += packet[4] + 1
    if not control or start > P:
        raise ValueError('Invalid transport control')
    return pid, start if control & 1 else P


def transform(packet, delta=0, counters=None, compare=False):
    """Retain packet size/order/payload, shifting only clocks and CC fields.

    Split timestamp headers explicitly refuse comparison; the streaming
    Retimer below supports them once a previous exact overlap is proven.
    """
    pid, start = fields(packet)
    out = bytearray(packet)
    out[3] = (out[3] & 0xf0) | (0 if compare else (out[3] + (counters or {}).get(pid, 0)) & 15)
    if packet[3] & 0x20 and packet[4]:
        if compare:
            out[5] &= 0x7f
        if packet[4] >= 7 and packet[5] & 0x10:
            base = packet[6] << 25 | packet[7] << 17 | packet[8] << 9 | packet[9] << 1 | packet[10] >> 7
            value = (base + delta) % WRAP
            out[6:11] = bytes([(value >> 25) & 255, (value >> 17) & 255,
                              (value >> 9) & 255, (value >> 1) & 255,
                              (packet[10] & 0x7f) | (value & 1) << 7])
    if start < P and packet[1] & 0x40:
        payload = packet[start:]
        if payload[:3] == b'\0\0\1' and len(payload) >= 4 and (payload[3] in (0xbd, 0xfd) or 0xc0 <= payload[3] <= 0xef):
            if len(payload) < 9:
                raise ValueError('Split PES comparison header')
            flags = payload[7] >> 6
            need = 19 if flags == 3 else 14 if flags == 2 else 9
            if len(payload) < need:
                raise ValueError('Split PES comparison timestamp')
            if flags in (2, 3):
                for pos in (9, 14) if flags == 3 else (9,):
                    raw = payload[pos:pos + 5]
                    out[start + pos:start + pos + 5] = write_stamp(raw, stamp(raw) + delta)
    return bytes(out)


class Pes:
    """Complete compressed PES witnesses; bounded on every PID and byte count."""
    def __init__(self, callback):
        self.callback = callback
        self.pending = {}
        self.position = 0
        self.pids = set()

    def feed(self, data, shift=0):
        for at in range(0, len(data), P):
            packet = data[at:at + P]
            pid, start = fields(packet)
            self.position += 1
            if start == P:
                continue
            payload = packet[start:]
            if packet[1] & 0x40:
                self.finish(pid, shift)
                if payload[:3] == b'\0\0\1' and len(payload) >= 9 and (payload[3] in (0xbd, 0xfd) or 0xc0 <= payload[3] <= 0xef):
                    if len(self.pending) >= 32:
                        self.pending.clear()
                    self.pending[pid] = (bytearray(), self.position)
                    self.pids.add(pid)
            pending = self.pending.get(pid)
            if pending is None:
                continue
            body, began = pending
            if sum(len(item[0]) for item in self.pending.values()) + len(payload) > MAX_PENDING:
                self.pending.clear()
                continue
            body.extend(payload)
            if len(body) > MAX_PES:
                self.pending.pop(pid, None)
                continue
            length = (body[4] << 8 | body[5]) + 6 if len(body) >= 6 else 0
            if length > 6 and len(body) >= length:
                self.finish(pid, shift, length)

    def finish(self, pid, shift, length=None):
        item = self.pending.pop(pid, None)
        if item is None:
            return
        data, began = item
        if length is not None:
            data = data[:length]
        if len(data) < 14 or data[7] >> 6 not in (2, 3) or len(data) < 9 + data[8]:
            return
        try:
            pts = (stamp(data[9:14]) + shift) % WRAP
        except ValueError:
            return
        kind = 'video' if 0xe0 <= data[3] <= 0xef else 'audio'
        signature = (kind, pts, hashlib.sha256(data[9 + data[8]:]).digest())
        self.callback(signature, began, self.position)


class Retimer:
    """New packets only; retain global order while a split PES header completes."""
    def __init__(self, delta, counters, previous=None):
        self.delta, self.counters = delta, counters
        self.previous = previous or {}
        self.queue = []
        self.headers = {}

    def feed(self, data):
        ready = []
        for at in range(0, len(data), P):
            if not self.headers and self.queue:
                ready.extend(self.queue)
                self.queue.clear()
            packet = data[at:at + P]
            pid, start = fields(packet)
            if pid not in self.counters and pid in self.previous:
                self.counters[pid] = (self.previous[pid] + (start < P) - (packet[3] & 15)) & 15
            # PCR and CC are packet-local; PES timestamps may cross packets.
            has_pcr = packet[3] & 0x20 and packet[4] >= 7 and packet[5] & 0x10
            needs_edit = self.counters.get(pid, 0) or has_pcr or packet[1]&0x40 or pid in self.headers
            out = bytearray(packet) if needs_edit else packet
            if needs_edit:
                out[3] = (out[3] & 0xf0) | ((out[3] + self.counters.get(pid, 0)) & 15)
            if has_pcr:
                base = packet[6] << 25 | packet[7] << 17 | packet[8] << 9 | packet[9] << 1 | packet[10] >> 7
                value = (base + self.delta) % WRAP
                out[6:11] = bytes([(value >> 25) & 255, (value >> 17) & 255,
                                  (value >> 9) & 255, (value >> 1) & 255,
                                  (packet[10] & 0x7f) | (value & 1) << 7])
            self.queue.append(out)
            if len(self.queue) > 256:
                raise ValueError('PES retiming header bound exceeded')
            if start == P:
                continue
            if packet[1] & 0x40:
                self.headers.pop(pid, None)
                raw=packet[start:]
                if (len(raw)>=19 and raw[:3]==b'\0\0\1' and
                        (raw[3] in (0xbd,0xfd) or 0xc0<=raw[3]<=0xef)):
                    flags=raw[7]>>6
                    for offset in (9,14) if flags==3 else (9,) if flags==2 else ():
                        out[start+offset:start+offset+5]=write_stamp(raw[offset:offset+5],stamp(raw[offset:offset+5])+self.delta)
                    continue
                self.headers[pid] = []
            locations = self.headers.get(pid)
            if locations is None:
                continue
            for pos in range(start, P):
                locations.append((out, pos))
                raw = bytes(p[n] for p, n in locations)
                if len(raw) == 3 and raw != b'\0\0\1':
                    self.headers.pop(pid, None)
                    break
                if len(raw) < 9:
                    continue
                if raw[3] not in (0xbd, 0xfd) and not 0xc0 <= raw[3] <= 0xef:
                    self.headers.pop(pid, None)
                    break
                flags = raw[7] >> 6
                need = 19 if flags == 3 else 14 if flags == 2 else 9
                if len(raw) < need:
                    continue
                for offset in (9, 14) if flags == 3 else (9,) if flags == 2 else ():
                    changed = write_stamp(raw[offset:offset + 5], stamp(raw[offset:offset + 5]) + self.delta)
                    for (target, index), value in zip(locations[offset:offset + 5], changed):
                        target[index] = value
                self.headers.pop(pid, None)
                break
        if not self.headers:
            ready.extend(self.queue)
            self.queue.clear()
        return b''.join(ready)

    def finish(self):
        if self.headers:
            raise ValueError('Truncated PES timestamp on source EOF')
        self.headers.clear()
        result = b''.join(self.queue)
        self.queue.clear()
        return result


class Epoch:
    """One source/tune; history is fed only by the actual feeder broadcast."""
    def __init__(self):
        self.history = deque(maxlen=HISTORY // P)
        self.anchors = deque(maxlen=128)
        self.pes = Pes(lambda signature, began, end: self.anchors.append((signature, began, end)))
        self.shift = None
        self.ledger = None
        self.enabled = False
        self.applied = self.suppressed = 0
        self.counters = {}

    def clear_output(self):
        self.history.clear()
        self.anchors.clear()
        self.counters.clear()
        self.pes = Pes(lambda signature, began, end: self.anchors.append((signature, began, end)))

    def emitted(self, data):
        if not self.enabled or self.shift is None or len(data) % P:
            return
        try:
            for at in range(0, len(data), P):
                packet = data[at:at + P]
                self.history.append(packet)
                self.counters[((packet[1]&31)<<8)|packet[2]] = packet[3]&15
            self.pes.feed(data, self.shift)
        except ValueError:
            self.clear_output()

    def snapshot(self):
        if not self.enabled or not self.ledger or len(self.history) < WITNESS:
            return None
        packets = list(self.history)
        # Every active media PID needs its last emitted packet inside the
        # exact ordered witness. Sparse audio cannot be inferred from video.
        required = set(self.pes.pids)
        count = 0
        for packet in reversed(packets):
            count += 1
            required.discard(((packet[1]&31)<<8)|packet[2])
            if count >= WITNESS and not required:
                break
        if required:
            return None
        first = self.pes.position - count + 1
        eligible = [(signature, self.ledger.lookup(signature)) for signature, began, end in self.anchors
                    if began >= first and end <= self.pes.position]
        eligible = [(signature, source) for signature, source in eligible if source is not None]
        if not eligible:
            return None
        try:
            history = [(transform(packet, self.shift, compare=True), packet)
                       for packet in packets[-count:]]
        except ValueError:
            return None
        return history, eligible[-1], self.ledger.version, dict(self.counters)


class Filter:
    def __init__(self, epoch, snapshot, shift):
        self.epoch, self.snapshot, self.shift = epoch, snapshot, shift
        self.tail = b''
        self.prefix = bytearray()
        self.keys = deque(maxlen=len(snapshot[0]) if snapshot else WITNESS)
        self.retimer = None
        self.bypass = snapshot is None

    def feed(self, data):
        raw = self.tail + data
        count = len(raw) // P * P
        data, self.tail = raw[:count], raw[count:]
        if self.retimer:
            if self.epoch.ledger.version != self.snapshot[2]:
                raise ValueError('HLS source changed after verified overlap')
            return self.retimer.feed(data)
        if self.bypass:
            return data
        history, (signature, provenance), version, previous = self.snapshot
        wanted = [key for key, _ in history]
        old_pcr = next((value for key in reversed(wanted) if (value := pcr(key)) is not None), None)
        self.prefix.extend(data)
        try:
            for at in range(0, len(data), P):
                packet = data[at:at + P]
                normalized = transform(packet, self.shift, compare=True)
                self.keys.append(normalized)
                if len(self.keys) == len(history) and self.keys[-1] == wanted[-1] and list(self.keys) == wanted:
                    if self.epoch.ledger.version != version or self.epoch.ledger.lookup(signature) != provenance:
                        break
                    end = len(self.prefix) - len(data) + at + P
                    new_witness = self.prefix[end - len(history) * P:end]
                    counters = {}
                    for n, (_, old) in enumerate(history):
                        new = new_witness[n * P:(n + 1) * P]
                        pid, _ = fields(old)
                        counters[pid] = ((old[3] & 15) - (new[3] & 15)) & 15
                    # Both sides were reconstructed on the exact source clock.
                    delta = self.shift - self.epoch.shift
                    self.retimer = Retimer(delta, counters, previous)
                    self.epoch.applied += 1
                    self.epoch.suppressed += end
                    # Retimed bytes retain the previous native->source mapping.
                    self.shift = self.epoch.shift
                    result = self.retimer.feed(bytes(self.prefix[end:]))
                    self.prefix.clear()
                    return result
                current_pcr = pcr(normalized)
                if old_pcr is not None and current_pcr is not None and (current_pcr-old_pcr+WRAP//2)%WRAP-WRAP//2 > 18000:
                    # This is only a refusal deadline: passing the old clock
                    # cannot authorize dropping anything without the full match.
                    self.bypass = True
                    break
        except ValueError:
            self.bypass = True
        if len(self.prefix) >= PREFIX or self.epoch.ledger.version != version:
            self.bypass = True
        if self.bypass:
            result = bytes(self.prefix)
            self.prefix.clear()
            return result
        return b''

    def finish(self):
        if self.tail:
            raise ValueError('Truncated TS packet on source EOF')
        if self.retimer:
            return self.retimer.finish()
        result = bytes(self.prefix)
        self.prefix.clear()
        return result


class Reader:
    def __init__(self, stream, epoch, *, pace=False, stop=None):
        self.stream, self.epoch = stream, epoch
        from tuner_pacing import Pacer
        self.pacer = Pacer(stop) if pace else None
        self.saved = epoch.snapshot()
        epoch.enabled = False
        self.pending = bytearray()
        self.split = b''
        self.shift = None
        self.filter = None
        self.ended = False
        self.output_started = False
        def observed(signature, began, end):
            candidate = epoch.ledger.calibrate(signature)
            if candidate is not None and self.shift is None:
                self.shift = candidate
        self.calibration = Pes(observed)

    def output(self, result):
        if not result:
            return result
        self.epoch.enabled = self.shift is not None
        self.epoch.shift = self.filter.shift if self.filter and self.filter.retimer else self.shift
        if not self.output_started:
            if not self.filter or not self.filter.retimer:
                self.epoch.clear_output()
            self.output_started = True
        return result

    def read(self):
        if self.pacer is None:
            return self._read()
        while not self.pacer.stop.is_set():
            if self.pacer.empty:
                result = self._read()
                if not result:
                    return self.pacer.finish()
                self.pacer.put(result)
            result = self.pacer.take()
            if result is not None:
                return result
        return b''

    def _read(self):
        while not self.ended:
            data = self.stream._read_transport()
            if not data:
                self.ended = True
                if self.filter:
                    result = self.filter.finish()
                else:
                    result = bytes(self.pending)
                    if self.split:
                        raise ValueError('Truncated TS packet on calibration EOF')
                return self.output(result)
            if self.filter is None:
                self.pending.extend(data)
                raw = self.split + data
                complete = len(raw) // P * P
                self.split = raw[complete:]
                try:
                    self.calibration.feed(raw[:complete])
                except ValueError:
                    self.shift = None
                    self.saved = None
                    self.filter = Filter(self.epoch, None, 0)
                if self.shift is not None or len(self.pending) >= 256 * 1024 or self.filter is not None:
                    self.epoch.enabled = self.shift is not None
                    self.filter = Filter(self.epoch, self.saved if self.shift is not None else None, self.shift or 0)
                    result = self.filter.feed(bytes(self.pending))
                    self.pending.clear()
                else:
                    continue
            else:
                result = self.filter.feed(data)
            if result:
                # The old source mapping survives proved overlap; a bypass
                # establishes this mux's independently calibrated mapping.
                return self.output(result)
        return b''
