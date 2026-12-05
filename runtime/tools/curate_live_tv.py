"""Publish Jellyfin M3U channels only after an EPG match and decoded-frame check.

Source URLs and the original Live TV configuration are retained in the ignored
runtime directory. Number assignment happens before filtering, so excluded
channels leave gaps and never renumber their neighbours.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

from jellyfin_source import configured_source

ATTR = re.compile(r'([\w-]+)="([^"\r\n]*)"')
DIRECTORY = Path(__file__).resolve().parents[1] / 'research/brf/boot/live-tv'


def download(path, maximum, agent=None):
    if urlsplit(path).scheme in ('http', 'https'):
        request = Request(path, headers={'User-Agent': agent or 'MIPSdvr/0.1'})
        with urlopen(request, timeout=30) as response:
            body = response.read(maximum + 1)
    else:
        with open(path, 'rb') as file:
            body = file.read(maximum + 1)
    if len(body) > maximum:
        raise ValueError('Live TV input exceeds bound')
    if body.startswith(b'\x1f\x8b'):
        with gzip.GzipFile(fileobj=io.BytesIO(body)) as compressed:
            body = compressed.read(maximum + 1)
        if len(body) > maximum:
            raise ValueError('Expanded XMLTV exceeds bound')
    return body


def parse_m3u(body):
    pending, result, extra = None, [], []
    for line in body.decode('utf-8-sig').splitlines():
        line = line.strip()
        if line.startswith('#EXTINF:'):
            attributes = dict(ATTR.findall(line))
            without = ATTR.sub('', line)
            name = without.partition(',')[2].strip()
            pending, extra = {'attributes': attributes, 'name': name}, []
        elif pending and line.startswith('#'):
            extra.append(line)
        elif pending and line:
            pending.update(url=line, extra=extra)
            result.append(pending); pending = None
            if len(result) > 10000:
                raise ValueError('Playlist exceeds channel limit')
    return result


def xml_time(value):
    try:
        return datetime.strptime(value, '%Y%m%d%H%M%S %z')
    except ValueError:
        return datetime.strptime(value, '%Y%m%d%H%M%S').replace(tzinfo=timezone.utc)


def epg_ids(body, now):
    root = ET.fromstring(body)
    active = set()
    for programme in root.findall('programme'):
        try:
            if (xml_time(programme.get('stop', '')) > now and
                    xml_time(programme.get('start', '')) < now + timedelta(hours=8) and
                    (programme.findtext('title') or '').strip()):
                active.add(programme.get('channel'))
        except ValueError:
            continue
    names = {}
    for channel in root.findall('channel'):
        if channel.get('id') not in active:
            continue
        for name in channel.findall('display-name'):
            key = re.sub(r'[^a-z0-9]', '', (name.text or '').lower())
            names.setdefault(key, set()).add(channel.get('id'))
    return active, names


def filtered_xmltv(body, visible_ids):
    root = ET.fromstring(body)
    for child in list(root):
        identity = child.get('channel') if child.tag == 'programme' else child.get('id')
        if child.tag in ('channel', 'programme') and identity not in visible_ids:
            root.remove(child)
        elif child.tag == 'programme':
            # Programme posters can expand a small text guide into gigabytes
            # of Jellyfin cache. Keep channel logos and all programme text.
            for icon in list(child.findall('icon')): child.remove(icon)
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)


def guide_paths(config, state, visible_ids, directory):
    paths, changed = {}, False
    for provider in config.get('ListingProviders', []):
        if provider.get('Type') != 'xmltv': continue
        # The combined source match can use this provider on either M3U
        # tuner. Its Jellyfin scope must agree with those matched IDs.
        if not provider.get('EnableAllTuners'):
            provider['EnableAllTuners'] = True; changed = True
        identity = provider['Id']
        original = state.setdefault('providers', {}).setdefault(identity, provider['Path'])
        body = download(original, 64 * 1024 * 1024, provider.get('UserAgent'))
        filtered = filtered_xmltv(body, visible_ids)
        path = directory / f'{identity}.xml'
        if not path.exists() or path.read_bytes() != filtered:
            atomic(path, filtered); changed = True
        if provider['Path'] != str(path.resolve()):changed = True
        paths[identity] = str(path.resolve())
    return paths, changed


def expire_local_xmltv_cache(client, guides):
    # Jellyfin 10.11.6 XmlTvListingsProvider.GetXml caches by provider ID
    # for one hour, even for local XML files. Expire only changed copies for
    # the providers we publish, before requesting the normal guide refresh.
    # The server then replaces its own cache through its original code path.
    if urlsplit(client.url).hostname not in ('127.0.0.1', 'localhost', '::1'):
        return 0
    cache_path=client.get('System/Info').get('CachePath')
    if not cache_path:return 0
    root=(Path(cache_path)/'xmltv').resolve()
    expired=0
    for identity,source in guides.items():
        if not re.fullmatch(r'[0-9a-fA-F]{32}',identity):continue
        cached=root/(identity+'.xml')
        if cached.resolve().parent!=root or not cached.is_file():continue
        if cached.read_bytes()==Path(source).read_bytes():continue
        os.utime(cached,(cached.stat().st_atime,time.time()-7200))
        expired+=1
    return expired


def match_epg(entry, active, names):
    identity = entry['attributes'].get('tvg-id', '')
    for candidate in (identity, identity.split('@')[0]):
        if candidate in active:
            return candidate
    key = re.sub(r'[^a-z0-9]', '', entry['name'].lower())
    matches = names.get(key, set())
    return next(iter(matches)) if len(matches) == 1 else None


def probe(entry, ffmpeg, agent=None):
    if urlsplit(entry['url']).scheme not in ('http', 'https'):
        return False
    command = [ffmpeg, '-hide_banner', '-loglevel', 'error', '-nostdin', '-threads', '1',
               '-rw_timeout', '8000000']
    if agent:
        command += ['-user_agent', agent]
    command += ['-i', entry['url'], '-map', '0:v:0', '-frames:v', '1', '-an',
                '-vf', 'scale=2:2', '-threads', '1', '-pix_fmt', 'rgb24', '-f', 'rawvideo', 'pipe:1']
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=22,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return result.returncode == 0 and len(result.stdout) == 12
    except (OSError, subprocess.TimeoutExpired):
        return False


def render(entries):
    lines = ['#EXTM3U']
    for entry in entries:
        attributes = {**entry['attributes'], 'tvg-id': entry['epg'], 'tvg-chno': str(entry['number'])}
        if any('"' in value or '\r' in value or '\n' in value for value in attributes.values()):
            raise ValueError('Invalid playlist attribute')
        lines.append('#EXTINF:-1 ' + ' '.join(f'{key}="{value}"' for key, value in attributes.items()) + ',' + entry['name'])
        lines.extend(entry['extra'])
        lines.append(entry['url'])
    return ('\n'.join(lines) + '\n').encode('utf-8')


def atomic(path, body):
    pending = path.with_suffix(path.suffix + '.pending')
    pending.write_bytes(body); pending.replace(path)


def publish_checked(client, directory=DIRECTORY):
    """Apply a completed check without probing the same streams a second time."""
    status_path = directory / 'status.json'
    if not status_path.exists() or time.time() - status_path.stat().st_mtime > 900:
        raise ValueError('A completed channel check from the last 15 minutes is required')
    status = json.loads(status_path.read_text())
    state = json.loads((directory / 'sources.private.json').read_text())
    latest = client.get('System/Configuration/livetv')
    guides, _ = guide_paths(latest, state, {entry['epg'] for entry in status['channels']}, directory)
    atomic(directory / 'sources.private.json', json.dumps(state, indent=2).encode())
    for provider in latest.get('ListingProviders', []):
        if provider['Id'] in guides: provider['Path'] = guides[provider['Id']]
    selected = set()
    for tuner in latest.get('TunerHosts', []):
        identity = tuner['Id']
        if identity not in status['tuners']: continue
        path = directory / f'{identity}.m3u'
        if tuner['Url'] not in (state['sources'][identity], str(path.resolve())):
            raise ValueError('Tuner source changed during channel checks; refresh required')
        checked = parse_m3u(path.read_bytes())
        if len(checked) != status['tuners'][identity]['visible']:
            raise ValueError('Checked channel manifest differs from published feed')
        tuner['Url'] = str(path.resolve()); selected.add(identity)
    if selected != set(status['tuners']):
        raise ValueError('Tuner configuration changed during channel checks')
    client.post('System/Configuration/livetv', latest)
    from signed_live_source import remember_feeds
    remember_feeds(client.url, [state['sources'][identity] for identity in sorted(selected)])
    expire_local_xmltv_cache(client,guides)
    for task in client.get('ScheduledTasks'):
        if task.get('Key') == 'RefreshGuide' and task.get('State') != 'Running':
            client.post('ScheduledTasks/Running/' + task['Id'])
    print('OPENTE3_FILTERED_TUNERS_APPLIED', flush=True)


def register_sources(client, directory=DIRECTORY):
    """Bootstrap transport refresh from an existing, still-configured curator.

    Only exact tuner-file associations qualify. Unknown/non-admin server
    configurations leave ordinary Jellyfin playback unchanged.
    """
    state_path = directory / 'sources.private.json'
    if not state_path.exists():
        return 0
    state = json.loads(state_path.read_text())
    config = client.get('System/Configuration/livetv')
    sources = [state['sources'][tuner['Id']] for tuner in config.get('TunerHosts', [])
               if tuner.get('Type') == 'm3u' and tuner.get('Id') in state.get('sources', {})
               and tuner.get('Url') == str((directory / (tuner['Id'] + '.m3u')).resolve())]
    if sources:
        from signed_live_source import remember_feeds
        remember_feeds(client.url, sources)
    return len(sources)


def refresh(client, ffmpeg, apply=False, directory=DIRECTORY):
    directory.mkdir(parents=True, exist_ok=True)
    config = client.get('System/Configuration/livetv')
    backup = directory / 'original-config.private.json'
    if not backup.exists():
        atomic(backup, json.dumps(config, indent=2).encode())
    state_path = directory / 'sources.private.json'
    state = json.loads(state_path.read_text()) if state_path.exists() else {'sources': {}, 'numbers': {}}
    inventory = []
    for offset in range(0, 10000, 200):
        page = client.get('LiveTv/Channels', userId=client.user_id, startIndex=offset, limit=200)
        inventory.extend(page['Items'])
        if offset + len(page['Items']) >= page['TotalRecordCount']:
            break
    number_by_name = {item['Name']: item.get('ChannelNumber') for item in inventory}
    occupied = {int(n) for n in number_by_name.values() if str(n).isdigit()}
    occupied.update(state['numbers'].values())
    next_number = max(occupied, default=0) + 1
    active, names = set(), {}
    now = datetime.now(timezone.utc)
    for provider in config.get('ListingProviders', []):
        if provider.get('Type') != 'xmltv':
            continue
        original = state.setdefault('providers', {}).setdefault(provider['Id'], provider['Path'])
        ids, aliases = epg_ids(download(original, 64 * 1024 * 1024, provider.get('UserAgent')), now)
        active.update(ids)
        for key, values in aliases.items():
            names.setdefault(key, set()).update(values)
    candidates, feeds, counts = [], {}, {}
    for tuner in config.get('TunerHosts', []):
        if tuner.get('Type') != 'm3u':
            continue
        identity = tuner['Id']
        source = state['sources'].setdefault(identity, tuner['Url'])
        entries = parse_m3u(download(source, 4 * 1024 * 1024, tuner.get('UserAgent')))
        counts[identity] = {'total': len(entries), 'no_epg': 0, 'failed': 0, 'visible': 0}
        feeds[identity] = []
        for entry in entries:
            entry['tuner'] = identity
            key = hashlib.sha256((identity + '\0' + entry['url']).encode()).hexdigest()
            if key not in state['numbers']:
                original = entry['attributes'].get('tvg-chno') or number_by_name.get(entry['name'])
                if str(original).isdigit() and int(original) > 0:
                    state['numbers'][key] = int(original)
                else:
                    while next_number in occupied: next_number += 1
                    state['numbers'][key] = next_number; occupied.add(next_number); next_number += 1
            entry['number'] = state['numbers'][key]
            entry['epg'] = match_epg(entry, active, names)
            if entry['epg']:
                candidates.append((entry, tuner.get('UserAgent')))
            else:
                counts[identity]['no_epg'] += 1
    # Save numbering for *all* inputs before health filtering, including hidden ones.
    atomic(state_path, json.dumps(state, indent=2).encode())
    print(f'OPENTE3_CHANNEL_CHECK candidates={len(candidates)}', flush=True)
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = {executor.submit(probe, entry, ffmpeg, agent): entry for entry, agent in candidates}
        for future in as_completed(futures):
            entry = futures[future]; count = counts[entry['tuner']]
            if future.result():
                feeds[entry['tuner']].append(entry); count['visible'] += 1
            else:
                count['failed'] += 1
            print(f'OPENTE3_CHANNEL_CHECK_RESULT number={entry["number"]} working={future.result()}', flush=True)
    changed = False
    for tuner in config.get('TunerHosts', []):
        if tuner['Id'] not in feeds: continue
        path = directory / f'{tuner["Id"]}.m3u'
        body = render(sorted(feeds[tuner['Id']], key=lambda entry: entry['number']))
        if not path.exists() or path.read_bytes() != body:
            atomic(path, body); changed = True
        if tuner['Url'] != str(path.resolve()):
            tuner['Url'] = str(path.resolve()); changed = True
    atomic(directory / 'status.json', json.dumps({'started_at': now.isoformat(),
        'checked_at': datetime.now(timezone.utc).isoformat(), 'tuners': counts,
        'channels': [{'number': e['number'], 'name': e['name'], 'epg': e['epg']} for feed in feeds.values() for e in feed]}, indent=2).encode())
    if apply:
        # Re-read immediately before updating to preserve edits to other settings.
        latest = client.get('System/Configuration/livetv')
        guides, guide_changed = guide_paths(latest, state, {entry['epg'] for feed in feeds.values() for entry in feed}, directory)
        atomic(state_path, json.dumps(state, indent=2).encode())
        for provider in latest.get('ListingProviders', []):
            if provider['Id'] in guides: provider['Path'] = guides[provider['Id']]
        paths = {t['Id']: t['Url'] for t in config['TunerHosts'] if t['Id'] in feeds}
        for tuner in latest.get('TunerHosts', []):
            if tuner['Id'] in paths: tuner['Url'] = paths[tuner['Id']]
        if changed or guide_changed:
            client.post('System/Configuration/livetv', latest)
            expire_local_xmltv_cache(client,guides)
            for task in client.get('ScheduledTasks'):
                if task.get('Key') == 'RefreshGuide' and task.get('State') != 'Running':
                    client.post('ScheduledTasks/Running/' + task['Id'])
            print('OPENTE3_FILTERED_TUNERS_APPLIED', flush=True)
        from signed_live_source import remember_feeds
        remember_feeds(client.url, [state['sources'][identity] for identity in sorted(feeds)])
    print(json.dumps(counts), flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--apply', action='store_true')
    cli.add_argument('--watch', action='store_true')
    cli.add_argument('--initial-delay', type=float, default=0, help='delay the first background refresh in seconds')
    cli.add_argument('--publish-checked', action='store_true', help='publish a completed recent check without repeating probes')
    cli.add_argument('--register-sources', action='store_true', help='register existing verified curator sources without changing the lineup')
    cli.add_argument('--ffmpeg', default=shutil.which('ffmpeg'))
    args = cli.parse_args()
    if not args.ffmpeg and not args.register_sources: cli.error('FFmpeg is required for decoded-frame checks')
    client = configured_source().client
    if args.register_sources:
        try:
            count = register_sources(client)
            print(f'OPENTE3_SIGNED_SOURCES_REGISTERED feeds={count}', flush=True)
        except Exception as error:
            print(f'OPENTE3_SIGNED_SOURCES_UNAVAILABLE {type(error).__name__}', flush=True)
        return
    if args.publish_checked:
        if not args.apply: cli.error('--publish-checked requires --apply')
        publish_checked(client)
        return
    if args.initial_delay < 0: cli.error('--initial-delay must not be negative')
    if args.initial_delay: time.sleep(args.initial_delay)
    while True:
        try:
            refresh(client, args.ffmpeg, args.apply)
        except Exception as error:
            # Source URLs and server errors can contain credentials.
            print(f'OPENTE3_CHANNEL_REFRESH_FAILED {type(error).__name__}', flush=True)
            if not args.watch: raise SystemExit(1)
        if not args.watch: break
        time.sleep(600)


if __name__ == '__main__': main()
