"""Prefer explicitly available HDMI/DisplayPort audio in the logged-in session.

PulseAudio and PipeWire's Pulse server share the pactl interface. Device names
alone never prove that a display is connected. Keep the working fallback when
HDMI availability is unknown/no, carry the current master volume/mute on a
route change, and leave individual stream volume/mute values alone.
"""
import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import select
import subprocess
import sys
import time
from host_performance import low_end


class AudioError(RuntimeError):
    pass


def members(value):
    if isinstance(value, dict):
        return [dict(item, name=item.get('name', name)) if isinstance(item, dict) else {'name': name}
                for name, item in value.items()]
    if isinstance(value, list):
        return [item if isinstance(item, dict) else {'name': item} for item in value]
    return []


def available(value):
    if value is True or str(value).lower() in ('yes', 'available', 'true'):
        return True
    if value is False or str(value).lower() in ('no', 'not available', 'unavailable', 'false'):
        return False
    return None


def hdmi(port):
    return any(word in str(port.get(key, '')).lower() for key in ('name', 'type')
               for word in ('hdmi', 'displayport', 'display port'))


def active(value):
    return value.get('name') if isinstance(value, dict) else value


def number(value):
    try:return int(value) if not isinstance(value,bool) else 0
    except (TypeError,ValueError):return 0


def hdmi_sink(sink):
    ports=members(sink.get('ports'))
    selected=next((p for p in ports if p.get('name')==active(sink.get('active_port'))),None)
    if selected is not None:return hdmi(selected)
    return any(hdmi(p) for p in ports) or 'hdmi' in str(sink.get('name', '')).lower()


@dataclass(frozen=True)
class Route:
    kind: str
    sink: str = ''
    port: str = ''
    card: str = ''
    profile: str = ''


def routes(sinks, cards, default, fallback='', blocked=frozenset()):
    """Pure selector. Explicit jack availability is required only for HDMI."""
    current = next((s for s in sinks if s.get('name') == default), None)
    card_index = {str(c.get('index')): c for c in cards}
    digital = []
    analog = []
    for sink in sinks:
        name = sink.get('name')
        if not isinstance(name,str) or not name:
            continue
        ports = members(sink.get('ports'))
        card = card_index.get(str(sink.get('card')), {})
        card_ports = {p.get('name'): p for p in members(card.get('ports'))}
        for port in ports:
            port_name = str(port.get('name', ''))
            state = available(port.get('availability'))
            card_state = available(card_ports.get(port_name, {}).get('availability'))
            if state is False or card_state is False:
                continue
            route = Route('hdmi' if hdmi(port) else 'fallback', name, port_name)
            rank = (name == default and port_name == active(sink.get('active_port')),
                    name == fallback, number(port.get('priority')), number(sink.get('priority')), name, port_name)
            if hdmi(port):
                if state is True or card_state is True:
                    digital.append((rank, route))
            else:
                analog.append((rank, route))
        if not ports and not hdmi_sink(sink) and name != 'auto_null':
            analog.append(((name == default, name == fallback, 0, number(sink.get('priority')), name, ''), Route('fallback', name)))
    if digital:
        return max(digital, key=lambda pair: pair[0])[1]
    profiles = []
    fallback_profiles = []
    for card in cards:
        if not isinstance(card.get('name'),str) or not card['name']:continue
        all_profiles = {p.get('name'): p for p in members(card.get('profiles'))}
        for port in members(card.get('ports')):
            is_hdmi = hdmi(port)
            state = available(port.get('availability'))
            if (is_hdmi and state is not True) or (not is_hdmi and state is False):
                continue
            for entry in members(port.get('profiles')):
                profile_name = entry.get('name', '')
                if not isinstance(profile_name,str) or not profile_name:continue
                profile = all_profiles.get(profile_name, entry)
                if available(profile.get('available')) is not True or number(profile.get('sinks')) < 1:
                    continue
                if profile_name.startswith('output:'):
                    if is_hdmi != ('output:hdmi' in profile_name):
                        continue
                    if not is_hdmi and 'output:analog' not in profile_name:
                        continue
                # UCM HiFi profiles use a shared, descriptive profile name;
                # the explicit port->profile mapping identifies its outputs.
                route = Route('hdmi' if is_hdmi else 'fallback', port=str(port.get('name', '')),
                              card=str(card.get('name', '')), profile=profile_name)
                if route in blocked:
                    continue
                # Retain an input-capable profile rather than disabling a mic.
                rank = (number(profile.get('sources')) > 0, number(profile.get('priority')), route.card, route.port, profile_name)
                (profiles if is_hdmi else fallback_profiles).append((rank, route))
    if profiles:
        return max(profiles, key=lambda pair: pair[0])[1]
    if analog:
        return max(analog, key=lambda pair: pair[0])[1]
    if fallback_profiles and (current is None or hdmi_sink(current)):
        return max(fallback_profiles, key=lambda pair: pair[0])[1]
    return None


def preference_path():
    return Path(os.environ.get('OPENTE3_TRANSLATION_DATA', '/var/lib/opente3'))/'audio-output.json'


def preference():
    """The output chosen in Settings > Audio, or None for automatic."""
    try:value = json.loads(preference_path().read_text(encoding='utf-8'))
    except (OSError, ValueError):return None
    if isinstance(value, dict) and all(isinstance(value.get(k), str) and value[k] for k in ('card', 'port')):return value
    return None


def choose(output):
    path = preference_path()
    if output is None:
        path.unlink(missing_ok=True)
        return
    temporary = path.with_suffix('.new')
    temporary.write_text(json.dumps({k: output[k] for k in ('card', 'port', 'label')}), encoding='utf-8')
    temporary.chmod(0o644)
    temporary.replace(path)


def same(first, second):
    return bool(first and second and first['card'] == second['card'] and first['port'] == second['port'])


def port_profiles(card, port):
    """Usable output profiles of a card port, best first."""
    named = {p.get('name'): p for p in members(card.get('profiles'))}
    result = []
    for entry in members(port.get('profiles')):
        name = entry.get('name', '')
        profile = named.get(name, entry)
        if not isinstance(name, str) or not name or available(profile.get('available')) is False or number(profile.get('sinks')) < 1:continue
        result.append((number(profile.get('sources')) > 0, number(profile.get('priority')), name))
    return [name for *_, name in sorted(result, reverse=True)]


def is_input(port):
    """A duplex profile also lists its microphone's port."""
    name = str(port.get('name', '')).lower()
    return name.startswith('[in]') or 'input' in name or str(port.get('type', '')).lower() in ('mic', 'line', 'headset mic')


def output_label(card, port):
    properties = card.get('properties') or {}
    kind = str(port.get('type', '')).lower()
    if hdmi(port):
        product = (port.get('properties') or {}).get('device.product.name')
        return 'TV (HDMI)'+(': '+product if product else '')
    name = str(port.get('description') or port.get('name'))
    if properties.get('device.bus') in ('usb', 'bluetooth'):
        return str(properties.get('device.description') or 'USB audio')+' - '+name
    return {'speaker': "This device's speaker", 'headphones': 'Headphone jack'}.get(kind, name)


def choices(sinks, cards, default):
    """Connected outputs a viewer can pick, and the one in use."""
    result = []
    current = None
    sink = next((s for s in sinks if s.get('name') == default), {})
    for card in cards:
        if not isinstance(card.get('name'), str):continue
        for port in members(card.get('ports')):
            if is_input(port) or available(port.get('availability')) is False or not port_profiles(card, port):continue
            row = dict(card=card['name'], port=str(port.get('name')), label=output_label(card, port))
            result.append((number(port.get('priority')), row))
            if str(sink.get('card')) == str(card.get('index')) and active(sink.get('active_port')) == row['port']:current = row
    return [row for _, row in sorted(result, key=lambda pair: -pair[0])], current


def outputs():
    return choices(*Pulse().snapshot())


def preferred_route(sinks, cards, wanted, blocked=frozenset()):
    """Route for the viewer's own choice, or None while it is not connected."""
    card = next((c for c in cards if wanted and c.get('name') == wanted['card']), None)
    port = next((p for p in members((card or {}).get('ports')) if p.get('name') == wanted['port']), None)
    if port is None or available(port.get('availability')) is False:return None
    kind = 'hdmi' if hdmi(port) else 'fallback'
    for sink in sinks:
        if str(sink.get('card')) == str(card.get('index')) and any(p.get('name') == wanted['port'] for p in members(sink.get('ports'))):
            return Route(kind, sink['name'], wanted['port'])
    for profile in port_profiles(card, port):
        route = Route(kind, port=wanted['port'], card=card['name'], profile=profile)
        if route not in blocked:return route
    return None


def master(sink):
    if sink is None:
        return None
    volumes = sink.get('volume', {})
    values = {name: int(item['value']) for name, item in volumes.items()
              if isinstance(item, dict) and isinstance(item.get('value'), int) and not isinstance(item['value'], bool)}
    if not values or any(v < 0 or v > 0x7fffffff for v in values.values()) or not isinstance(sink.get('mute'), bool):
        raise AudioError('Current master audio state is unavailable')
    return values, sink['mute']


class Pulse:
    def command(self, *args):
        env = dict(os.environ, LC_ALL='C')
        # Services started for the viewer's account have no login environment.
        if not env.get('XDG_RUNTIME_DIR') and hasattr(os, 'getuid'):env['XDG_RUNTIME_DIR'] = '/run/user/'+str(os.getuid())
        result = subprocess.run(['pactl', *map(str, args)], capture_output=True, text=True, timeout=4, env=env)
        if result.returncode:
            raise AudioError('Audio server operation failed')
        if len(result.stdout) > 4 * 1024 * 1024:
            raise AudioError('Audio server response is too large')
        return result.stdout

    def snapshot(self):
        sinks = json.loads(self.command('--format=json', 'list', 'sinks'))
        cards = json.loads(self.command('--format=json', 'list', 'cards'))
        default = self.command('get-default-sink').strip()
        if not isinstance(sinks, list) or not isinstance(cards, list):
            raise AudioError('Unsupported audio inventory')
        return sinks, cards, default

    def inputs(self):
        result = json.loads(self.command('--format=json', 'list', 'sink-inputs'))
        if not isinstance(result, list):
            raise AudioError('Unsupported audio streams')
        return result


def identity(value):
    # UCM names legitimately include spaces/brackets/parentheses. Arguments
    # are passed directly, never evaluated by a shell.
    if not isinstance(value, str) or not 1<=len(value)<=512 or value.startswith('-') or any(ord(c)<32 or ord(c)==127 for c in value):
        raise AudioError('Invalid audio endpoint identity')
    return value


class Policy:
    def __init__(self, pulse=None, clock=time.monotonic):
        self.pulse = pulse or Pulse()
        self.clock = clock
        self.fallback = ''
        self.pending = None
        self.blocked = set()
        self.topology = None
        self.last = None
        self.last_master = None

    def reset(self):
        self.pending = None
        self.blocked.clear()
        self.topology = None
        self.last = None
        self.last_master = None

    def reconcile(self):
        sinks, cards, default = self.pulse.snapshot()
        # Availability changes permit retrying a previously failing profile;
        # our own profile/sink/volume changes do not clear that failure guard.
        topology = tuple(sorted((str(c.get('name')), str(p.get('name')), str(p.get('availability')))
                         for c in cards for p in members(c.get('ports'))))
        if self.topology != topology:
            self.blocked.clear()
            self.topology = topology
        current = next((s for s in sinks if s.get('name') == default), None)
        if self.last is not None and self.last[1] == default:
            self.last_master = master(current)
        if current is not None and not hdmi_sink(current):
            self.fallback = default
        chosen = preferred_route(sinks, cards, preference())
        selected = chosen or routes(sinks, cards, default, self.fallback, self.blocked)
        if selected is None:
            self.pending = None
            return None
        if not selected.sink:
            card = next(c for c in cards if c.get('name') == selected.card)
            if self.pending is not None and self.pending[0] == selected:
                if self.clock() - self.pending[2] < 5:
                    return None
                # The session manager may restore another profile after login.
                # Keep applying the viewer's own choice; give up only on ours.
                if chosen:
                    self.pending = (selected, None, self.clock())
                    if active(card.get('active_profile')) != selected.profile:
                        self.pulse.command('set-card-profile', identity(selected.card), identity(selected.profile))
                    return None
                self.blocked.add(selected)
                self.pending = None
                return self.reconcile()
            state = None if chosen else master(current)
            self.pending = (selected, state, self.clock())
            if active(card.get('active_profile')) != selected.profile:
                try:
                    self.pulse.command('set-card-profile', identity(selected.card), identity(selected.profile))
                except (AudioError, OSError, subprocess.SubprocessError):
                    if chosen:return None
                    self.blocked.add(selected)
                    self.pending = None
                    return None
                # New sinks normally appear synchronously; events retry a
                # delayed server without repeatedly changing the profile.
                return self.reconcile()
            return None
        target = next(s for s in sinks if s.get('name') == selected.sink)
        changing = default != selected.sink or (selected.port and active(target.get('active_port')) != selected.port)
        carried = None
        if self.last is not None and self.last[1] != default and self.last_master is not None:
            previous = routes(sinks,cards,self.last[1],self.fallback,self.blocked)
            disappeared = self.last[0]=='hdmi' and (previous is None or previous.sink!=self.last[1])
            auto_hdmi = self.last[0]=='fallback' and selected.kind=='hdmi' and selected.sink==default
            if disappeared or auto_hdmi:carried=self.last_master
        state = self.pending[1] if self.pending is not None else (carried or (master(current) if changing else None))
        if chosen:state = None  # each output keeps its own volume
        if selected.port and active(target.get('active_port')) != selected.port:
            self.pulse.command('set-sink-port', identity(selected.sink), identity(selected.port))
        if state is not None:
            values, muted = state
            channels = target.get('channel_map', '')
            channels = channels.split(',') if isinstance(channels, str) else channels
            if not channels:
                channels = list(target.get('volume', {})) or list(values)
            levels = [str(values.get(name.strip(), max(values.values()))) for name in channels]
            # Never force 100% or a blind unmute. Carry precisely the user's
            # current master state; individual stream state remains untouched.
            if muted:
                self.pulse.command('set-sink-mute', identity(selected.sink), '1')
            self.pulse.command('set-sink-volume', identity(selected.sink), *levels)
            if not muted:
                self.pulse.command('set-sink-mute', identity(selected.sink), '0')
        if default != selected.sink:
            self.pulse.command('set-default-sink', identity(selected.sink))
        self.pending = None
        self.last_master = state if state is not None else master(target)
        for stream in self.pulse.inputs():
            index = stream.get('index')
            if isinstance(index, int) and not isinstance(index, bool) and index >= 0 and str(stream.get('sink')) != str(target.get('index')):
                try:
                    self.pulse.command('move-sink-input', str(index), identity(selected.sink))
                except AudioError:
                    # Short UI effects may finish between enumeration/move.
                    pass
        status = selected.kind, selected.sink, selected.port
        if status != self.last:
            print('OpenTiVo audio output: '+('HDMI' if selected.kind == 'hdmi' else 'available fallback'), flush=True)
            self.last = status
        return selected


def start():
    if sys.platform != 'linux':
        return
    try:
        repair_link()
        Policy().reconcile()
    except (AudioError, OSError, ValueError, subprocess.SubprocessError):
        pass
    subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--watch'],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def repair_link():
    from display_policy import enable_hdmi_audio
    enable_hdmi_audio(recover_missing_eld=True)


def steady_buffer():
    """Use 43 ms audio periods on two-core machines.

    The viewer's streams otherwise run in 5 ms periods, which a busy two-core
    processor misses several times a second (heard as choppy sound).
    """
    if not low_end():
        return
    try:
        subprocess.run(['pw-metadata', '-n', 'settings', '0', 'clock.force-quantum', '2048'],
                       timeout=4, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        pass


def watch():
    import fcntl
    runtime = Path(os.environ.get('XDG_RUNTIME_DIR', '/run/user/'+str(os.getuid())))
    runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
    source_stamp = Path(__file__).stat().st_mtime_ns
    with (runtime/'opente3-audio-policy.lock').open('w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        policy = Policy()
        retry = 2
        while Path(__file__).stat().st_mtime_ns == source_stamp:
            subscriber = None
            try:
                subscriber = subprocess.Popen(['pactl', 'subscribe'], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL, env=dict(os.environ, LC_ALL='C'), bufsize=0)
                repair_link()
                steady_buffer()
                policy.reconcile()
                retry = 2
                dirty = None
                last = time.monotonic()
                while subscriber.poll() is None:
                    ready, _, _ = select.select([subscriber.stdout], [], [], .25 if dirty is not None else (5 if policy.pending else 30))
                    if ready:
                        data = os.read(subscriber.stdout.fileno(), 65536)
                        if not data:
                            break
                        if re.search(rb" on (?:card|sink|sink-input|server) #", data):
                            dirty = dirty or time.monotonic()
                        if re.search(rb" on (?:card|server) #", data):
                            repair_link()
                    now = time.monotonic()
                    if dirty is not None and now-dirty >= .2 or now-last >= (5 if policy.pending else 30):
                        if dirty is None:repair_link()
                        policy.reconcile(); dirty = None; last = now
                    if Path(__file__).stat().st_mtime_ns != source_stamp:
                        break
            except (AudioError, OSError, ValueError, subprocess.SubprocessError):
                pass
            finally:
                if subscriber is not None and subscriber.poll() is None:
                    subscriber.terminate()
                    try:subscriber.wait(timeout=3)
                    except subprocess.TimeoutExpired:subscriber.kill();subscriber.wait()
            policy.reset()
            if Path(__file__).stat().st_mtime_ns != source_stamp:
                break
            time.sleep(retry); retry = min(15, retry*2)
    # Adopt an OTA-updated module rather than retaining old Python code.
    os.execv(sys.executable, [sys.executable, str(Path(__file__).resolve()), '--watch'])


def ensure_user_session():
    """OTA root helper: start only inside the installed user's live audio session."""
    if os.geteuid() != 0:
        start(); return
    import pwd
    from debian_config import host_settings
    account = pwd.getpwnam(host_settings()['user'])
    runtime = Path('/run/user')/str(account.pw_uid)
    socket = runtime/'pulse/native'
    if runtime.is_dir() and socket.exists():
        session=['HOME='+account.pw_dir,'DISPLAY='+os.environ.get('DISPLAY',':0'),
                 'XDG_RUNTIME_DIR='+str(runtime),'PULSE_SERVER=unix:'+str(socket)]
        authority=Path(account.pw_dir)/'.Xauthority'
        if authority.is_file():session.append('XAUTHORITY='+str(authority))
        subprocess.run(['runuser', '-u', account.pw_name, '--', 'env', *session,
                        sys.executable, str(Path(__file__).resolve()), '--start'],
                       check=True, timeout=20, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--watch', action='store_true')
    parser.add_argument('--start', action='store_true')
    parser.add_argument('--ensure-user-session', action='store_true')
    args = parser.parse_args()
    if args.watch:watch()
    elif args.ensure_user_session:ensure_user_session()
    elif args.start:start()
    else:Policy().reconcile()
