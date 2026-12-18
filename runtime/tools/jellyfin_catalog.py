"""Read MIPSdvr's On Demand and Guide data from a configured Jellyfin server."""
import argparse
from datetime import datetime, timedelta, timezone
import http.client
import json
import os
from pathlib import Path
import re
import ssl
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen


def load_local_config(path=None):
    """Read literal connection settings; never execute shell or dotenv text."""
    path = Path(path) if path is not None else Path(__file__).resolve().parents[1] / '.env.local'
    if not path.is_file():
        return
    allowed = {'OPENTE3_JELLYFIN_URL', 'OPENTE3_JELLYFIN_TOKEN', 'OPENTE3_JELLYFIN_USER_ID',
               'OPENTE3_JELLYFIN_MODE', 'OPENTE3_JELLYFIN_DB'}
    for number, line in enumerate(path.read_text(encoding='utf-8-sig').splitlines(), 1):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        key, separator, value = line.partition('=')
        key, value = key.strip(), value.strip()
        if not separator or key not in allowed:
            raise ValueError(f'Invalid MIPSdvr connection setting on line {number}')
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        if value:
            os.environ.setdefault(key, value)


class Jellyfin:
    _media_server_factory=True
    def __new__(cls,url,token,user_id=None,*,server_type=None):
        if cls.__dict__.get('_media_server_factory',False):
            from media_servers import client_class
            adapter=client_class(url,token,server_type)
            if adapter is not None:
                return object.__new__(adapter) if issubclass(adapter,cls) else adapter(url,token,user_id)
        return object.__new__(cls)

    def __init__(self, url, token, user_id=None,*,server_type=None):
        parsed = urlsplit(url)
        if (parsed.scheme not in ("http", "https") or not parsed.hostname
                or parsed.username is not None or parsed.query or parsed.fragment):
            raise ValueError("Jellyfin needs an HTTP or HTTPS server URL, including its base path if set")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", token):
            raise ValueError("Invalid Jellyfin access token")
        self.url = url.rstrip("/")
        from jellyfin_connection_stats import identity
        self.connection_stats_key=identity(self.url,token)
        from app_identity import authorization
        self.authorization = authorization(token)
        self.user_id = user_id or self.get("Users/Me")["Id"]

    def get(self, path, *, _timeout=None, **params):
        return self._json_request(path, 'GET', None, params, timeout=_timeout or 15)

    def steady_get(self, path, **params):
        """GET for something the viewer is waiting on: one slow reply from a
        distant server is asked again instead of failing the whole action."""
        try:return self.get(path, _timeout=6, **params)
        except ValueError as error:
            if ' HTTP 4' in str(error):raise
            return self.get(path, **params)

    def post(self, path, payload=None, **params):
        return self._json_request(path, 'POST', payload, params)

    def delete(self, path, **params):
        return self._json_request(path, 'DELETE', None, params)

    def channel_aliases(self):
        from jellyfin_channel_aliases import for_client
        return for_client(self)

    def request_url(self,path,**params):
        return self.channel_aliases().url(self.url,path,params)

    def _json_request(self, path, method, payload, params, timeout=15):
        from jellyfin_connection_stats import record
        stats_key=getattr(self,'connection_stats_key',None)
        record(stats_key,'attempt')
        aliases=self.channel_aliases()
        data = json.dumps(aliases.request(payload)).encode('utf-8') if payload is not None else b'' if method=='POST' else None
        request = Request(aliases.url(self.url,path,params), data=data, method=method,
                          headers={"Accept": "application/json", "Content-Type": "application/json"})
        from app_identity import version
        request.add_header('User-Agent', 'MIPSdvr/'+version())
        request.add_unredirected_header("Authorization", self.authorization)
        # Remote Jellyfin proxies occasionally close a chunked HTTPS response
        # after sending its headers (IncompleteRead/SSL EOF). GETs are
        # idempotent, so use a short bounded backoff before surfacing a
        # provider outage; native VOD opens depend on PlaybackInfo completing.
        attempts=4 if method in ('GET','HEAD') else 1
        try:
            for attempt in range(attempts):
                try:
                    with urlopen(request, timeout=timeout) as response:
                        body=response.read()
                        result=json.loads(body) if body else {}
                        record(stats_key,'success')
                        return aliases.response(result) if path!='Users/Me' else result
                except HTTPError:
                    raise
                except (URLError, TimeoutError, http.client.IncompleteRead,
                        http.client.RemoteDisconnected, ConnectionResetError, ssl.SSLError) as exc:
                    if attempt+1<attempts:
                        time.sleep((.2,.5,1.0)[min(attempt,2)])
                        continue
                    raise
        except HTTPError as exc:
            record(stats_key,'failure','HTTP '+str(exc.code))
            raise ValueError(f"Jellyfin returned HTTP {exc.code} for {path}") from exc
        except (URLError, TimeoutError, http.client.IncompleteRead,
                http.client.RemoteDisconnected, ConnectionResetError, ssl.SSLError,
                json.JSONDecodeError) as exc:
            record(stats_key,'failure',type(exc).__name__)
            raise ValueError(f"Could not read Jellyfin response for {path}: {exc}") from exc

    def items(self, path, **params):
        start = 0
        seen = set()
        while True:
            page = self.get(path, userId=self.user_id, startIndex=start, limit=200, **params)
            items = page["Items"]
            if not items:
                return
            ids = {item["Id"] for item in items}
            if start and ids <= seen:
                raise ValueError(f"Jellyfin repeated a page for {path}")
            for item in items:
                if item["Id"] not in seen:
                    seen.add(item["Id"])
                    yield item
            start += len(items)
            total = page.get("TotalRecordCount")
            if total is not None and start >= total:
                return

    def catalog(self, starts_at, hours):
        ends_at = starts_at + timedelta(hours=hours)
        on_demand = self.items(
            "Items", recursive="true", includeItemTypes="Movie,Series,Episode", fields="Overview,DateCreated",
            sortBy="SortName", sortOrder="Ascending", enableTotalRecordCount="true",
        )
        channels = self.items("LiveTv/Channels", enableTotalRecordCount="true")
        programs = self.items(
            "LiveTv/Programs", minEndDate=starts_at.isoformat(), maxStartDate=ends_at.isoformat(),
            sortBy="StartDate", sortOrder="Ascending", fields="Overview", enableTotalRecordCount="true",
        )
        return {
            "on_demand": [select(item, "Type", "Overview", "ProductionYear", "RunTimeTicks",
                                 "SeriesId", "SeasonId", "IndexNumber", "ParentIndexNumber",
                                 "DateCreated", "PremiereDate", "UserData")
                          for item in on_demand],
            "live_tv": {
                "window_start": starts_at.isoformat(),
                "window_end": ends_at.isoformat(),
                "channels": [select(item, "ChannelNumber", "ChannelType") for item in channels],
                "programs": [select(item, "ChannelId", "StartDate", "EndDate", "Overview",
                                    "EpisodeTitle", "IsMovie", "IsSeries", "IsSports", "IsLive",
                                    "IsRepeat", "IsNews", "IsKids")
                             for item in programs],
            },
        }


def select(item, *fields):
    return {key: item[key] for key in ("Id", "Name", "ImageTags", *fields) if key in item}


def main():
    load_local_config()
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--url", default=os.environ.get("OPENTE3_JELLYFIN_URL"))
    cli.add_argument("--user-id", default=os.environ.get("OPENTE3_JELLYFIN_USER_ID"))
    cli.add_argument("--guide-hours", type=int, default=24)
    args = cli.parse_args()
    token = os.environ.get("OPENTE3_JELLYFIN_TOKEN")
    if not args.url or not token:
        cli.error("set OPENTE3_JELLYFIN_URL and OPENTE3_JELLYFIN_TOKEN in the host environment")
    if args.guide_hours < 1:
        cli.error("--guide-hours must be positive")
    try:
        client = Jellyfin(args.url, token, args.user_id)
        print(json.dumps(client.catalog(datetime.now(timezone.utc), args.guide_hours), ensure_ascii=True))
    except (KeyError, OverflowError, TypeError, ValueError) as exc:
        cli.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
