"""Provider-owned media URLs; ordinary Jellyfin requests retain their routes."""
import re
from urllib.parse import parse_qsl,urlencode,urlsplit


def request_url(client,path,**params):
    parsed=urlsplit(path)
    if parsed.scheme or parsed.netloc or parsed.fragment:
        raise ValueError('Use a relative media server route')
    values=dict(parse_qsl(parsed.query,keep_blank_values=True));values.update(params)
    route=parsed.path.lstrip('/')
    custom=getattr(type(client),'request_url',None)
    if callable(custom):return custom(client,route,**values)
    custom=vars(client).get('request_url') if hasattr(client,'__dict__') else None
    if callable(custom):return custom(route,**values)
    return client.url.rstrip('/')+'/'+route+('?' + urlencode(values,doseq=True) if values else '')


def request_headers(client,**extra):
    custom=getattr(type(client),'request_headers',None)
    values=dict(custom(client)) if callable(custom) else {'Authorization':client.authorization}
    values.update(extra)
    return values


def credential_identity(client):
    headers=request_headers(client)
    for name,value in headers.items():
        if name.lower() in ('x-plex-token','x-emby-token','x-mediabrowser-token'):return str(value)
    authorization=str(client.authorization)
    token=re.search(r'(?:^|,)\s*Token\s*=\s*"([^\"]+)"',authorization,re.I)
    return token.group(1) if token else authorization
