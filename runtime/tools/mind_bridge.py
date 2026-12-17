"""Local transparent bridge for the unchanged HD client's Mind RPC stream.

The upstream is the firmware's own service via QEMU's localhost forwarding.
Trace records redact credentials. Optional Jellyfin mode supplies My Shows
DVR records; the original UI code, assets and renderer remain unchanged.
"""
import argparse
import asyncio
import contextlib
import json
import importlib
import os
from pathlib import Path
import re
from native_browse_scope import NativeBrowseScope


def redact(value):
    if isinstance(value, dict):
        return {k: ('<redacted>' if any(s in k.lower() for s in ('credential', 'token', 'password', 'mediaaccesskey'))
                    else redact(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


class Framer:
    def __init__(self, retain_wire=False):
        self.buffer = bytearray()
        self.disabled = False
        self.retain_wire = retain_wire

    def feed(self, chunk):
        if self.disabled:
            return []
        self.buffer.extend(chunk)
        frames = []
        while self.buffer and self.buffer[0] == 0:
            del self.buffer[0]
        while b'\n' in self.buffer:
            line_end = self.buffer.index(b'\n') + 1
            match = re.fullmatch(rb'MRPC/2 (\d+) (\d+)\r?\n', self.buffer[:line_end])
            if not match:
                self.disabled = True
                frames.append({'unrecognized_prefix': bytes(self.buffer[:8]).hex(), 'bytes': len(self.buffer)})
                self.buffer.clear()
                return frames
            header_size, body_size = map(int, match.groups())
            size = line_end + header_size + body_size
            if size > 8 * 1024 * 1024:
                raise ValueError('Mind RPC frame exceeds 8 MiB')
            if len(self.buffer) < size:
                break
            header = bytes(self.buffer[line_end:line_end + header_size]).decode('utf-8', errors='replace')
            body = bytes(self.buffer[line_end + header_size:size])
            wire = bytes(self.buffer[:size])
            del self.buffer[:size]
            try:
                original_payload = json.loads(body)
                payload = redact(original_payload)
            except (ValueError, UnicodeDecodeError):
                original_payload = None
                payload = {'unparsed_body_size': len(body)}
            headers = {}
            for line in header.splitlines():
                k, sep, v = line.partition(':')
                if sep:
                    headers[k.strip()] = '<redacted>' if k.lower() in ('authorization', 'cookie') else v.strip()
            frame = {'headers': headers, 'body': payload}
            if self.retain_wire:
                frame.update(_wire=wire, _body=original_payload)
            frames.append(frame)
            while self.buffer and self.buffer[0] == 0:
                del self.buffer[0]
        return frames


SLOW_REPLY_MS = 2000
REPLY_MAX_FLOOR_MS = 1000
_RPC_ID = re.compile(r'[0-9]{1,20}')
_REQUEST_TYPE = re.compile(r'[A-Za-z][A-Za-z0-9]{0,63}')


class ReplyTiming:
    """Latency of adapter replies: RpcId, RequestType and milliseconds only.

    Never logs bodies, object IDs, titles, URLs or credentials. queue_ms is
    the time a request waited behind earlier frames on its connection,
    work_ms the adapter reply, send_ms the write to the firmware client.
    """
    def __init__(self, slow_ms=SLOW_REPLY_MS, max_floor_ms=REPLY_MAX_FLOOR_MS, emit=None):
        self.slow_ms = slow_ms
        self.max_floor_ms = max_floor_ms
        self.maximum = {}
        self.emit = emit or (lambda line: print(line, flush=True))

    def record(self, rpc_id, request_type, queue_ms, work_ms, send_ms):
        rpc = rpc_id if isinstance(rpc_id, str) and _RPC_ID.fullmatch(rpc_id) else '?'
        kind = request_type if isinstance(request_type, str) and _REQUEST_TYPE.fullmatch(request_type) else '?'
        queue_ms, work_ms, send_ms = (max(0, int(value)) for value in (queue_ms, work_ms, send_ms))
        total = queue_ms + work_ms + send_ms
        lines = []
        if total >= self.slow_ms:
            lines.append(f'OPENTE3_MIND_SLOW_REPLY rpc={rpc} type={kind} ms={total} '
                         f'queue_ms={queue_ms} work_ms={work_ms} send_ms={send_ms}')
        if total >= self.max_floor_ms and total > self.maximum.get(kind, 0) and (
                kind in self.maximum or len(self.maximum) < 64):
            self.maximum[kind] = total
            lines.append(f'OPENTE3_MIND_REPLY_MAX type={kind} ms={total}')
        for line in lines:
            with contextlib.suppress(OSError, ValueError):
                self.emit(line)
        return lines


def encode_frame(headers, body):
    header = ''.join(f'{k}: {v}\r\n' for k, v in headers.items()).encode() + b'\r\n'
    payload = json.dumps(body, separators=(',', ':'), ensure_ascii=True).encode()
    return f'MRPC/2 {len(header)} {len(payload)}\r\n'.encode() + header + payload + b'\0'


async def candy_bar_updates(provider, request, body_id, initial, send,
                            interval=1.0, timeout=45.0):
    """Complete an open artwork response without blocking other Mind requests."""
    previous = initial.get('cacheKey')
    deadline = asyncio.get_running_loop().time() + timeout
    latest = initial
    while latest.get('cacheInterval') == 2:
        await asyncio.sleep(interval)
        latest = await asyncio.to_thread(provider.reply, request, body_id)
        final = latest.get('cacheInterval') != 2 or asyncio.get_running_loop().time() >= deadline
        if latest.get('cacheKey') != previous or final:
            await send(latest, final)
            previous = latest.get('cacheKey')
        if final:
            return


async def app_catalogue_updates(provider,request,body_id,initial,revision,send,
                                *,interval=1.0,revision_reader=None):
    """Update an explicit native Apps subscription after registry publication.

    A completed APK install/remove atomically replaces the registry. Poll only
    its local inode metadata; regenerate the original response on a change,
    and retain the same RPC until its native cancellation or connection close.
    """
    if revision_reader is None:
        from native_apps import catalogue_revision
        revision_reader=catalogue_revision
    previous=initial
    while True:
        await asyncio.sleep(interval)
        latest_revision=revision_reader()
        if latest_revision==revision:continue
        revision=latest_revision
        latest=await asyncio.to_thread(provider.reply,request,body_id)
        if not isinstance(latest,dict) or latest.get('type')!='uiElementList':
            raise ValueError('Invalid native Apps subscription response')
        if latest!=previous:
            await send(latest,False)
            previous=latest


async def inventory_updates(provider,request,body_id,initial,send,*,interval=1.0):
    """Keep an original My Shows subscription current after a cold refresh.

    The first bounded reply can precede the local inventory worker. Publish
    its result on the same RPC instead of leaving the UI's empty ID cache in
    place until the user opens another app. Cancelled RPCs stop this task.
    """
    helper=provider.native_downloads()
    revision=-1;previous=initial;next_refresh=0
    while True:
        await asyncio.sleep(interval)
        now=asyncio.get_running_loop().time()
        if now>=next_refresh:
            helper._request_refresh();next_refresh=now+5
        current=helper.revision
        if current==revision:continue
        revision=current
        latest=await asyncio.to_thread(lambda:provider.adapt_response(helper._view()._answer(request,body_id)))
        if not isinstance(latest,dict) or latest.get('type') not in ('idSequence','myShowsItemList'):
            raise ValueError('Invalid native inventory subscription response')
        if latest!=previous:
            await send(latest,False);previous=latest


async def run(args):
    trace = args.trace.open('a', encoding='utf-8', buffering=1)
    serial = 0
    active = {}
    injected_serial = 1000000
    adapter = None
    provider_module = None
    provider_stamp = None
    if args.jellyfin and os.environ.get('OPENTE3_JELLYFIN_STARTUP_OFFLINE') == '1':
        # Started without the network (cached lineup). Jellyfin requests
        # would only wait on the missing network, and requests behind them on
        # the same connection (opening Settings and its menus) timed out.
        # Pass everything to the original Mind until the runtime restarts
        # online (linux_backend.recover_online).
        print('OPENTE3_JELLYFIN_PROVIDER_OFFLINE passthrough=1', flush=True)
    elif args.jellyfin:
        import jellyfin_mind as provider_module
        adapter = provider_module.JellyfinMind(args.jellyfin_mode)
        provider_stamp = Path(provider_module.__file__).stat().st_mtime_ns
        print(f'OPENTE3_JELLYFIN_PROVIDER_READY source={type(adapter.source).__name__}', flush=True)

    event_loop=asyncio.get_running_loop()
    timing = ReplyTiming()
    async def native_read_async(body):
        if not active:raise ValueError('Native Mind is not authenticated')
        return await next(reversed(active.values()))(body)
    def native_reader(body):
        return asyncio.run_coroutine_threadsafe(native_read_async(body),event_loop).result(timeout=18)
    if adapter is not None:adapter.native_reader=native_reader

    async def connection(reader, writer):
        nonlocal serial, adapter, provider_stamp, provider_module
        serial += 1
        number = serial
        upstream = None
        injected = {}
        updates = {}
        native_updates = set()
        browse_scope = NativeBrowseScope()
        try:
            remote_reader, upstream = await asyncio.open_connection('127.0.0.1', args.upstream_port)
            client_lock = asyncio.Lock()
            upstream_lock = asyncio.Lock()

            async def send_reply(rpc_id, reply, final):
                response_headers = {'Content-Type': 'application/json',
                    'IsFinal': 'true' if final else 'false', 'RpcId': rpc_id, 'Type': 'response'}
                async with client_lock:
                    writer.write(encode_frame(response_headers, reply))
                    await writer.drain()
                trace.write(json.dumps({'connection': number, 'direction': 'jellyfin-response',
                    'headers': response_headers, 'body': redact(reply)}) + '\n')

            async def update_art(rpc_id, provider, request, body_id, initial, native=False):
                catalog = getattr(provider, 'on_demand', provider)
                async def publish(reply, final):
                    if native:
                        await asyncio.to_thread(catalog.notify_discovery_ready, reply)
                    else:
                        await send_reply(rpc_id, reply, final)
                try:
                    await candy_bar_updates(provider, request, body_id, initial,
                        publish, timeout=180.0 if native else 45.0)
                except (OSError, ValueError, KeyError, TypeError, IndexError):
                    if not native and not writer.is_closing():
                        with contextlib.suppress(OSError):
                            await send_reply(rpc_id, initial, True)
                finally:
                    if updates.get(rpc_id) is asyncio.current_task():
                        updates.pop(rpc_id, None)
                        native_updates.discard(rpc_id)

            async def update_apps(rpc_id,provider,request,body_id,initial,revision):
                try:
                    async def publish(reply,final):await send_reply(rpc_id,reply,final)
                    await app_catalogue_updates(provider,request,body_id,initial,revision,publish)
                except (OSError,ValueError,KeyError,TypeError,IndexError):
                    if not writer.is_closing():
                        with contextlib.suppress(OSError):await send_reply(rpc_id,initial,True)
                finally:
                    if updates.get(rpc_id) is asyncio.current_task():updates.pop(rpc_id,None)

            async def update_inventory(rpc_id,provider,request,body_id,initial):
                try:
                    async def publish(reply,final):await send_reply(rpc_id,reply,final)
                    await inventory_updates(provider,request,body_id,initial,publish)
                except (OSError,ValueError,KeyError,TypeError,IndexError):
                    pass
                finally:
                    if updates.get(rpc_id) is asyncio.current_task():updates.pop(rpc_id,None)

            async def inject(body):
                nonlocal injected_serial
                injected_serial += 1
                rpc_id = str(injected_serial)
                result = asyncio.get_running_loop().create_future()
                injected[rpc_id] = result
                headers = {'RpcId': rpc_id, 'Type': 'request', 'RequestType': body['type'],
                    'ApplicationName': 'com.tivo.Encore', 'ApplicationSessionId': '0',
                    'Content-Type': 'application/json', 'ResponseCount': 'single', 'SchemaVersion': '25'}
                async with upstream_lock:
                    upstream.write(encode_frame(headers, body))
                    await upstream.drain()
                try:
                    return await asyncio.wait_for(result, 15)
                finally:
                    injected.pop(rpc_id, None)

            async def copy(source, destination, direction):
                nonlocal adapter, provider_stamp, provider_module
                parser = Framer(retain_wire=bool(adapter))
                first = True
                while chunk := await source.read(65536):
                    received = event_loop.time()
                    if first:
                        trace.write(json.dumps({'connection': number, 'direction': direction,
                                                'wire_prefix': chunk[:8].hex(), 'bytes': len(chunk)}) + '\n')
                        first = False
                    if not adapter:
                        destination.write(chunk)
                        await destination.drain()
                    for frame in parser.feed(chunk):
                        trace.write(json.dumps({'connection': number, 'direction': direction,
                            **{k: v for k, v in frame.items() if not k.startswith('_')}}) + '\n')
                        if not adapter:
                            continue
                        if '_wire' not in frame:
                            raise ValueError('Unrecognized Mind framing')
                        headers = frame['headers']
                        if direction == 'request' and headers.get('Type') == 'cancel':
                            if headers.get('RpcId') in native_updates:
                                continue # The single RPC is already complete; artwork still finishes.
                            update = updates.pop(headers.get('RpcId'), None)
                            if update:
                                update.cancel()
                                continue
                        if direction == 'response' and headers.get('RpcId') in injected:
                            pending = injected[headers['RpcId']]
                            if not pending.done():
                                pending.set_result(frame['_body'])
                            continue
                        if direction == 'response' and (frame['_body'] or {}).get('type') == 'bodyAuthenticateResponse':
                            if frame['_body'].get('status') == 'success':
                                active[number] = inject
                        if args.reload_provider and direction == 'request':
                            current_stamp = Path(provider_module.__file__).stat().st_mtime_ns
                            if current_stamp != provider_stamp:
                                provider_stamp = current_stamp
                                try:
                                    provider_module = importlib.reload(provider_module)
                                    replacement = provider_module.JellyfinMind(args.jellyfin_mode)
                                    replacement.native_reader=native_reader;adapter = replacement
                                    print('OPENTE3_JELLYFIN_PROVIDER_RELOADED', flush=True)
                                except Exception as exc:
                                    # Keep serving with the working provider: an
                                    # error here closes the HD menus.
                                    print(f'OPENTE3_JELLYFIN_PROVIDER_RELOAD_FAILED {type(exc).__name__}', flush=True)
                        scoped_request=(browse_scope.request(frame['_body']) if direction=='request' else frame['_body'])
                        if direction == 'request' and adapter.handles(headers.get('RequestType'), scoped_request):
                            if headers.get('Type') == 'cancel':
                                update = updates.pop(headers.get('RpcId'), None)
                                if update:
                                    update.cancel()
                                continue
                            native_refresh = False
                            apps_subscription=False;apps_revision=None
                            work_started = event_loop.time()
                            try:
                                request = scoped_request
                                if request is not frame['_body']:
                                    trace.write(json.dumps({'connection':number,'direction':'adapter-request',
                                        'headers':headers,'body':redact(request)})+'\n')
                                catalog = getattr(adapter, 'on_demand', adapter)
                                if (headers.get('RequestType')=='uiElementSearch'
                                        and headers.get('ResponseCount')=='multiple'):
                                    from native_apps import AREAS,catalogue_revision
                                    apps_subscription=request.get('displayArea') in AREAS
                                    if apps_subscription:apps_revision=catalogue_revision()
                                native_refresh = (headers.get('RequestType') == 'candyBarGet'
                                    and getattr(catalog, 'native_discovery_updates', lambda: False)())
                                if (headers.get('RequestType') == 'candyBarGet'
                                        and (native_refresh or headers.get('ResponseCount') == 'multiple')):
                                    request = {**request, '_opentivoArtworkUpdates': True}
                                body = await asyncio.to_thread(adapter.reply, request, headers.get('BodyId', 'tsn:*UNSET*'))
                                browse_scope.observe(request,body)
                            except Exception as exc:
                                # Any escape here closes the HD menus' connection, and they exit.
                                print(f'OPENTE3_JELLYFIN_QUERY_ERROR {type(exc).__name__}', flush=True)
                                body = {'type': 'error', 'code': 'operationFailed', 'text': 'Jellyfin library request failed'}
                            work_finished = event_loop.time()
                            bodies = body if isinstance(body, list) else [body]
                            refresh_art = ((native_refresh or headers.get('ResponseCount') == 'multiple')
                                and len(bodies) == 1 and isinstance(body, dict)
                                and body.get('type') == 'candyBar' and body.get('cacheInterval') == 2
                                and len(updates) < 8)
                            refresh_apps=(apps_subscription and len(bodies)==1 and isinstance(body,dict)
                                and body.get('type')=='uiElementList'
                                and (len(updates)<8 or headers['RpcId'] in updates))
                            refresh_inventory=(request.get('type')=='myShowsItemSearch'
                                and headers.get('ResponseCount')=='multiple'
                                and callable(getattr(adapter,'native_downloads',None))
                                and adapter.native_downloads().claims('myShowsItemSearch',request)
                                and len(bodies)==1 and isinstance(body,dict)
                                and body.get('type') in ('idSequence','myShowsItemList')
                                and (len(updates)<8 or headers['RpcId'] in updates))
                            for index, reply in enumerate(bodies):
                                await send_reply(headers['RpcId'], reply,
                                    not ((refresh_art and not native_refresh) or refresh_apps
                                         or headers.get('ResponseCount') == 'multiple' and not apps_subscription
                                         or index < len(bodies) - 1))
                            timing.record(headers.get('RpcId'), headers.get('RequestType'),
                                (work_started - received) * 1000, (work_finished - work_started) * 1000,
                                (event_loop.time() - work_finished) * 1000)
                            if refresh_inventory:
                                rpc_id=headers['RpcId'];old_update=updates.pop(rpc_id,None)
                                if old_update:old_update.cancel()
                                updates[rpc_id]=asyncio.create_task(update_inventory(rpc_id,adapter,request,
                                    headers.get('BodyId','tsn:*UNSET*'),body))
                            if refresh_apps:
                                rpc_id=headers['RpcId']
                                old_update=updates.pop(rpc_id,None)
                                if old_update:old_update.cancel()
                                updates[rpc_id]=asyncio.create_task(update_apps(rpc_id,adapter,request,
                                    headers.get('BodyId','tsn:*UNSET*'),body,apps_revision))
                            if refresh_art:
                                rpc_id = headers['RpcId']
                                old_update = updates.pop(rpc_id, None)
                                if old_update:
                                    old_update.cancel()
                                if native_refresh:native_updates.add(rpc_id)
                                updates[rpc_id] = asyncio.create_task(update_art(rpc_id, adapter,
                                    request, headers.get('BodyId', 'tsn:*UNSET*'), body, native_refresh))
                        elif direction == 'response':
                            body=frame['_body']
                            adapt=getattr(adapter,'adapt_response',None)
                            adapted=adapt(body) if adapt and isinstance(body,dict) else body
                            native=getattr(adapter,'_native_recording_metadata',None)
                            job=getattr(native,'catalog_job',None)
                            if (isinstance(body,dict) and body.get('type')=='myShowsItemList' and job is not None
                                    and not job.done() and str(headers.get('IsFinal')).lower()=='true'):
                                # Let this upstream reader consume the injected
                                # native query while a separate task holds the
                                # one final UI reply. Never wait for our own
                                # query inside this copy loop or send duplicate
                                # inventory pages to the original client.
                                async def finish_preview(original,header,provider,pending):
                                    try:
                                        with contextlib.suppress(Exception):
                                            await asyncio.wait_for(asyncio.shield(asyncio.wrap_future(pending)),2)
                                        try:latest=provider.adapt_response(original)
                                        except (OSError,ValueError,KeyError,TypeError):latest=original
                                        async with client_lock:
                                            writer.write(encode_frame(header,latest)+b'\0');await writer.drain()
                                        trace.write(json.dumps({'connection':number,'direction':'adapter-response',
                                            'headers':header,'body':redact(latest)})+'\n')
                                    finally:updates.pop(header.get('RpcId'),None)
                                rpc_id=headers.get('RpcId')
                                updates[rpc_id]=asyncio.create_task(finish_preview(body,dict(headers),adapter,job))
                                continue
                            wire=frame['_wire']
                            if adapted is not body:
                                wire=encode_frame(headers,adapted)
                                trace.write(json.dumps({'connection':number,'direction':'adapter-response',
                                    'headers':headers,'body':redact(adapted)})+'\n')
                            async with client_lock:
                                destination.write(wire + b'\0')
                                await destination.drain()
                        else:
                            wire=frame['_wire']
                            adapt_request=getattr(adapter,'adapt_request',None)
                            if direction=='request' and adapt_request and isinstance(frame['_body'],dict):
                                try:changed=adapt_request(headers.get('RequestType'),frame['_body'])
                                except (OSError,ValueError,KeyError,TypeError):changed=None
                                if changed is not None:
                                    wire=encode_frame(headers,changed)
                                    trace.write(json.dumps({'connection':number,'direction':'adapter-request',
                                        'headers':headers,'body':redact(changed)})+'\n')
                            async with upstream_lock:
                                destination.write(wire + b'\0')
                                await destination.drain()

            tasks = [asyncio.create_task(copy(reader, upstream, 'request')),
                     asyncio.create_task(copy(remote_reader, writer, 'response'))]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        except (OSError, ValueError) as exc:
            print(f'Mind bridge connection {number}: {type(exc).__name__}', flush=True)
        finally:
            active.pop(number, None)
            pending_updates = list(updates.values())
            for task in pending_updates:
                task.cancel()
            await asyncio.gather(*pending_updates, return_exceptions=True)
            for pending in injected.values():
                if not pending.done():
                    pending.cancel()
            for stream in (writer, upstream):
                if stream:
                    stream.close()
                    with contextlib.suppress(OSError):
                        await stream.wait_closed()

    server = await asyncio.start_server(connection, '127.0.0.1', args.port)
    control = None
    if args.control_port:
        if not adapter:
            raise ValueError('Diagnostic control requires the framed Jellyfin bridge')

        async def diagnostic(reader, writer):
            try:
                payload = json.loads(await asyncio.wait_for(reader.readline(), 5))
                allowed = {'uiNavigate', 'uiDestinationSearch', 'onDemandClientSearch',
                           'videoProviderSearch', 'channelSearch', 'collectionSearch', 'uiElementSearch'}
                if payload.get('type') not in allowed:
                    raise ValueError('Unsupported diagnostic request')
                if not active:
                    raise ValueError('The original UI has not authenticated yet')
                reply = await active[max(active)](payload)
                writer.write(json.dumps({'result': redact(reply)}).encode() + b'\n')
            except (OSError, ValueError, asyncio.TimeoutError) as exc:
                writer.write(json.dumps({'error': type(exc).__name__, 'message': str(exc)}).encode() + b'\n')
            finally:
                with contextlib.suppress(OSError):
                    await writer.drain()
                writer.close()
        control = await asyncio.start_server(diagnostic, '127.0.0.1', args.control_port, limit=65536)
    desktop_control=None
    if getattr(args,'desktop_control_port',None):
        if not adapter:print('OPENTE3_DESKTOP_ACTIONS_OFFLINE',flush=True)
    if getattr(args,'desktop_control_port',None) and adapter:
        from desktop_device_actions import DeviceActions
        actions=DeviceActions(lambda:adapter,play_verified=bool(getattr(args,'desktop_native_play',False)),
            wishlist_verified=bool(getattr(args,'desktop_native_wishlist',False)))
        from desktop_myshows import NativeMyShows
        myshows=NativeMyShows(lambda:adapter)
        if getattr(args,'desktop_native_play',False):
            from vod_autoplay import Coordinator
            from setup_linux_translation import data_root
            autoplay=Coordinator(data_root())
            async def continue_episode():
                while True:
                    await asyncio.sleep(.25)
                    # An absent Mind client may mean the user left On Demand.
                    # Autoplay never wakes My Shows or steals another screen.
                    if not active:continue
                    current_adapter=adapter
                    try:
                        native=await asyncio.to_thread(autoplay.prepare,current_adapter,actions)
                        if not native or adapter is not current_adapter or not active:continue
                        reply=await active[max(active)](native)
                        accepted=isinstance(reply,dict) and reply.get('type')!='error' and reply.get('status') not in ('failure','failed','error')
                        print('OPENTE3_VOD_AUTOPLAY accepted='+str(int(accepted)),flush=True)
                    except (OSError,ValueError,KeyError,TypeError,asyncio.TimeoutError) as error:
                        print('OPENTE3_VOD_AUTOPLAY_ERROR '+type(error).__name__,flush=True)
            asyncio.create_task(continue_episode())
        async def desktop(reader,writer):
            try:
                raw=await asyncio.wait_for(reader.readline(),5)
                if len(raw)>32768 or not raw.endswith(b'\n'):raise ValueError('Invalid device action')
                request=json.loads(raw)
                # My Shows reads use the original Mind inventory. Authenticate
                # the native UI connection before reading it; otherwise the
                # read path fails early with "Native Mind is not authenticated"
                # and the Desktop companion can only show its fallback list.
                if isinstance(request,dict) and request.get('action')=='myshows-list' and not active:
                    def wake():
                        from tivo_remote import send
                        send(['NOWSHOWING'],port=31340)
                    with contextlib.suppress(OSError,ValueError):await asyncio.to_thread(wake)
                    for _ in range(30):
                        if active:break
                        await asyncio.sleep(.5)
                    if not active:raise ValueError('The native UI has not authenticated yet')
                # All source lookups/transfers run away from the Mind stream
                # event loop; native menu/animation replies remain live.
                result=await asyncio.to_thread(myshows.read,request) if isinstance(request,dict) and request.get('action')=='myshows-list' else await asyncio.to_thread(actions.prepare,request)
                native=result.pop('_native_request',None)
                if native:
                    # The original UI keeps its Mind connection only while a
                    # screen such as My Shows needs it. Open My Shows (the
                    # request is about to start playback on the TiVo anyway)
                    # so the UI reconnects, then wait for it.
                    if not active:
                        def wake():
                            from tivo_remote import send
                            send(['NOWSHOWING'],port=31340)
                        with contextlib.suppress(OSError,ValueError):await asyncio.to_thread(wake)
                    for _ in range(30):
                        if active:break
                        await asyncio.sleep(.5)
                    if not active:raise ValueError('The native UI has not authenticated yet')
                    reply=await active[max(active)](native)
                    if not isinstance(reply,dict) or reply.get('type')=='error' or reply.get('status') in ('failure','failed','error'):
                        print('OPENTE3_DESKTOP_NATIVE_REJECTED type='+str(native.get('type'))+' reply='+
                              str(reply.get('type') if isinstance(reply,dict) else type(reply).__name__)+
                              ' code='+str(reply.get('code','') if isinstance(reply,dict) else '')[:40],flush=True)
                        raise ValueError('The native player did not accept this item')
                    result['native_status']='accepted'
                response={'ok':True,'result':result}
            except (BlockingIOError,PermissionError,ValueError,KeyError,TypeError,OSError,asyncio.TimeoutError) as error:
                # Do not forward upstream exception text, URLs or credentials.
                # Log only the type and the action (our own messages for ValueError).
                detail=str(error)[:80] if type(error) in (ValueError,PermissionError) and '://' not in str(error) else ''
                print('OPENTE3_DESKTOP_ACTION_FAILED error='+type(error).__name__+' detail='+detail,flush=True)
                response={'ok':False,'error':'The device could not complete that media action. Refresh and try again.'}
            try:
                writer.write(json.dumps(response).encode()+b'\n')
                await asyncio.wait_for(writer.drain(),3)
            except (OSError,asyncio.TimeoutError):pass
            finally:writer.close()
        desktop_control=await asyncio.start_server(desktop,'127.0.0.1',args.desktop_control_port,limit=32768)
    print(f'OPENTE3_MIND_BRIDGE_READY port={args.port} upstream={args.upstream_port}', flush=True)
    async with server:
        await server.serve_forever()


def main():
    import faulthandler
    faulthandler.enable(all_threads=True)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=11401)
    parser.add_argument('--upstream-port', type=int, default=11400)
    parser.add_argument('--trace', type=Path, required=True)
    parser.add_argument('--jellyfin', action='store_true', help='provide My Shows data from the configured Jellyfin source')
    parser.add_argument('--jellyfin-mode', choices=('api', 'local-db'))
    parser.add_argument('--reload-provider', action='store_true', help='reload edited provider code without disconnecting the firmware client')
    parser.add_argument('--control-port', type=int, help='optional localhost diagnostic RPC port')
    parser.add_argument('--desktop-control-port',type=int,help='typed loopback Desktop media actions')
    parser.add_argument('--desktop-native-play',action='store_true',help='enable verified original player navigation')
    parser.add_argument('--desktop-native-wishlist',action='store_true',help='enable verified original WishList navigation')
    args = parser.parse_args()
    asyncio.run(run(args))


if __name__ == '__main__':
    main()
