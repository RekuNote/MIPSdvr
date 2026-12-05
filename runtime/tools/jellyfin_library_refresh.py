"""Refresh private provider library indexes independently of the TiVo UI."""
import os
import signal
import threading
import time
from urllib.error import HTTPError
from jellyfin_library_cache import scan


def rejected(error):
    while error is not None:
        if isinstance(error, HTTPError) and error.code in (401, 403):
            return True
        error = error.__cause__
    return False


def main():
    from debian_config import read_settings, connection_environment
    from jellyfin_source import configured_source
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    workers = {}
    provider_keys=set()
    force = set()  # Refresh completed snapshots once on each service/OS boot.
    while not stop.is_set():
        try:
            os.environ.update(connection_environment(read_settings()))
            combined = configured_source()
            sources = getattr(combined, 'sources', [('jellyfin', combined)])
            def identity(s):
                return str(s.library_cache.path)+repr(s.library_signature())
            active = {identity(s) for _,s in sources
                      if getattr(s,'library_cache',None) is not None}
            for key, (worker, cancelled) in list(workers.items()):
                if key not in active:
                    cancelled.set()
                    if not worker.is_alive():workers.pop(key)
            for section, source in sources:
                cache = getattr(source, 'library_cache', None)
                if cache is None: continue
                key = identity(source)
                stats_key=getattr(source.client,'connection_stats_key',None)
                if stats_key:
                    from jellyfin_connection_stats import record
                    provider_keys.add(stats_key);record(stats_key,'next-check',time.time()+60)
                if key in workers and workers[key][0].is_alive(): continue
                first = key not in force; force.add(key)
                cancelled = threading.Event()
                def refresh(source=source, cache=cache, first=first, cancelled=cancelled):
                    stats_key=getattr(source.client,'connection_stats_key',None)
                    successful=False
                    try:
                        from jellyfin_recommendations import refresh as refresh_browse
                        def recommendations(force=False):
                            try:refresh_browse(source,cache,cancelled,force=force)
                            except (OSError,ValueError) as error:
                                if rejected(error):cache.block()
                                # Provider failures retain the last good ranking.
                        # Existing permitted rows can be personalized now;
                        # a slow full-library scan may take much longer.
                        if any(scope.rsplit(':',1)[-1] in ('Movie','Series') and state['cached']
                               for scope,state in cache.status().items()):
                            recommendations()
                        successful=bool(scan(source, cache, cancelled, force=first))
                        if not cancelled.is_set():
                            recommendations(force=successful)
                    except Exception as error:
                        if rejected(error): cache.block()
                        # Exception text can include credential-bearing URLs.
                        print('OPENTE3_LIBRARY_CACHE_RETRY', source.provider_section,
                              type(error).__name__,
                              type(error.__cause__).__name__ if error.__cause__ else 'no-cause',
                              getattr(error.__cause__,'code',''),flush=True)
                    finally:
                        if stats_key:
                            from jellyfin_connection_stats import record
                            record(stats_key,'index-finished' if successful and not cancelled.is_set() else 'index-stopped')
                worker = threading.Thread(target=refresh, daemon=True)
                workers[key] = worker, cancelled; worker.start()
            if hasattr(combined, 'close_catalog'): combined.close_catalog()
        except Exception as error:
            print('OPENTE3_LIBRARY_CACHE_CONFIG', type(error).__name__, flush=True)
        stop.wait(60)
    for _,cancelled in workers.values():cancelled.set()
    from jellyfin_connection_stats import record
    for key in provider_keys:record(key,'next-check',0);record(key,'index-stopped')


if __name__ == '__main__':
    main()
