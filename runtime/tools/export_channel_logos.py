"""Export configured channel artwork without publishing source URLs or credentials.

The hosting manifest matches exact, case-sensitive XMLTV/tvg-id identifiers.
Unidentified entries and conflicting artwork are retained for manual review but
are deliberately excluded from automatic cross-install matching.
"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import time
from urllib.parse import unquote, urlsplit
from urllib.request import Request, urlopen

MAX_IMAGE = 4 * 1024 * 1024


def png(body):
    from PIL import Image, ImageOps
    if not body or len(body) > MAX_IMAGE:
        raise ValueError('Invalid artwork size')
    if body.lstrip().startswith(b'<'):
        import xml.etree.ElementTree as XML
        if re.search(br'<!DOCTYPE|<!ENTITY', body, re.I):raise ValueError('External SVG content')
        root=XML.fromstring(body)
        if root.tag.rsplit('}',1)[-1]!='svg':raise ValueError('Not an SVG logo')
        for node in root.iter():
            if node.tag.rsplit('}',1)[-1] in ('script','foreignObject'):raise ValueError('Unsupported SVG content')
            for name,value in node.attrib.items():
                if name.rsplit('}',1)[-1] in ('href','src') and not value.startswith('#'):
                    raise ValueError('External SVG content')
            css=' '.join(node.attrib.values())+' '+(node.text or '')
            if '@import' in css.lower() or any(not url.strip(" \t\r\n\"'").startswith('#') for url in re.findall(r'url\((.*?)\)',css,re.I)):
                raise ValueError('External SVG content')
        body=subprocess.run(['rsvg-convert','--format=png','--keep-aspect-ratio','--width=512','--height=512'],
                            input=body,capture_output=True,check=True,timeout=12).stdout
    with Image.open(io.BytesIO(body)) as image:
        if (image.format not in ('PNG', 'JPEG', 'WEBP', 'GIF', 'AVIF') or
                not 0 < image.width <= 4096 or not 0 < image.height <= 4096 or
                image.width * image.height > 4194304):
            raise ValueError('Unsupported artwork')
        image.seek(0)
        converted = ImageOps.contain(image.convert('RGBA'), (512, 512), Image.Resampling.LANCZOS)
        result = io.BytesIO()
        converted.save(result, 'PNG', optimize=True)
        body=result.getvalue()
        from discord_metadata import PLACEHOLDERS
        if 'logos/'+hashlib.sha256(body).hexdigest()+'.png' in PLACEHOLDERS:raise ValueError('Provider notice is not channel artwork')
        return body


def fetch(url):
    parsed = urlsplit(url)
    if parsed.scheme == 'file' and parsed.netloc in ('', 'localhost'):
        with Path(unquote(parsed.path)).open('rb') as stream:
            return png(stream.read(MAX_IMAGE + 1))
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        raise ValueError('Unsupported artwork source')
    with urlopen(Request(url, headers={'User-Agent': 'OpenTiVo-Logo-Export/1'}), timeout=12) as response:
        return png(response.read(MAX_IMAGE + 1))


def manifest(entries):
    """No name/number heuristics, case folding or invented identifier aliases."""
    groups = {}
    for row in entries:
        identity = row.get('id', '')
        if identity:
            groups.setdefault(identity, []).append(row)
    channels = {}
    conflicts = []
    for identity, rows in sorted(groups.items()):
        from discord_metadata import PLACEHOLDERS
        files = {row['file'] for row in rows if row.get('file') and row['file'] not in PLACEHOLDERS}
        if len(files) == 1:
            channels[identity] = {'file': next(iter(files)),
                                  'names': sorted({row['name'] for row in rows})}
        elif len(rows) > 1:
            conflicts.append({'id': identity, 'entries': rows})
    return dict(schema=1, match='exact-xmltv-id', case_sensitive=True,
                channels=channels, conflicts=conflicts,
                unidentified=[r for r in entries if not r.get('id')],
                missing=[r for r in entries if not r.get('file') or r.get('file') in PLACEHOLDERS])


def export(sources, output, progress=None):
    from curate_live_tv import parse_m3u, download
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    (output / 'logos').mkdir()
    rows = []
    for source in sources:
        body = download(source['url'], 4 * 1024 * 1024)
        for row in parse_m3u(body):
            attributes = row['attributes']
            identity = attributes.get('tvg-id', '').strip()
            # Reject control characters and credential-shaped identifiers.
            if (len(identity) > 256 or re.search(r'[\x00-\x1f\x7f]|://|(?i:api_key=|access_token=|bearer )', identity)):
                identity = ''
            rows.append(dict(id=identity, name=row['name'][:200],
                             logo=attributes.get('tvg-logo', '')))
    urls = sorted({r['logo'] for r in rows if r['logo']})
    images = {}
    def job(url):
        try:
            body = fetch(url)
            digest = hashlib.sha256(body).hexdigest()
            return url, digest, body
        except Exception:
            # Logs/hosting manifests must never contain a provider URL/token.
            return url, '', b''
    with ThreadPoolExecutor(max_workers=4) as pool:
        for index, (url, digest, body) in enumerate(pool.map(job, urls), 1):
            if digest:
                relative = 'logos/' + digest + '.png'
                path = output / relative
                if not path.exists():
                    path.write_bytes(body)
                images[url] = relative
            if progress:
                progress(index, len(urls))
    entries = [dict(id=r['id'], name=r['name'], file=images.get(r['logo'], '')) for r in rows]
    result = manifest(entries)
    (output / 'manifest.json').write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    (output / 'all-channels.json').write_text(json.dumps(entries, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    (output / 'README.txt').write_text(
        'OpenTiVo channel logos\n\n'
        'Host this folder with its manifest.json and logos/ directory.\n'
        'manifest.json uses exact, case-sensitive XMLTV/tvg-id identifiers.\n'
        'Never match channel names, channel numbers, partial IDs or a similar region.\n'
        'Conflicts and unidentified entries are excluded from automatic matching.\n'
        'all-channels.json retains every configured entry for review.\n'
        'No source URLs, API keys, account IDs or custom channel numbers are included.\n', encoding='utf-8')
    return dict(entries=len(entries), logo_files=len(list((output / 'logos').glob('*.png'))),
                matched_ids=len(result['channels']), missing=len(result['missing']),
                conflicts=len(result['conflicts']), unidentified=len(result['unidentified']))


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--sources', type=Path, default=Path('/var/lib/opentivo-local-channels/sources.json'))
    args = parser.parse_args()
    values = json.loads(args.sources.read_text())
    print(json.dumps(export(values['streams'], args.destination)))
