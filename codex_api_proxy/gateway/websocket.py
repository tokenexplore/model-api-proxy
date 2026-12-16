"""Bidirectional Responses WebSocket relay; unknown events pass through unchanged."""
import asyncio
import json
import ssl

from starlette.websockets import WebSocketDisconnect, WebSocketState
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from codex_api_proxy.config import upstream_ssl_verify
from .native import forward_headers
from .transport import HOP_HEADERS, query_params


async def relay_websocket(socket, adapter, fixed_model=None):
    import httpx
    auth = await adapter.native_credentials(socket)
    upstream = None
    failed = True
    try:
        for attempt in range(2):
            base = auth[0].replace('https://', 'wss://', 1).replace('http://', 'ws://', 1)
            url = str(httpx.URL(base.rstrip('/') + '/responses', params=query_params(socket)))
            headers = {k: v for k, v in forward_headers(socket, auth[1]).items()
                       if not k.lower().startswith('sec-websocket-') and k.lower() not in {'content-type', 'accept-encoding'}}
            options = {}
            if url.startswith('wss:'):
                verify = upstream_ssl_verify()
                options['ssl'] = ssl.create_default_context(cafile=verify if isinstance(verify, str) else None)
            try:
                upstream = await connect(url, additional_headers=headers, proxy=adapter.provider.proxy,
                                         max_size=None, compression=None, close_timeout=2, **options)
                break
            except InvalidStatus as exc:
                if attempt == 0 and exc.response.status_code == 401:
                    refreshed = await adapter.refresh_native_credentials(auth)
                    if refreshed is not None:
                        auth = refreshed
                        continue
                raise
        # Codex consumes turn state, reasoning and model metadata from the handshake.
        # The two WebSocket connections have independent protocol handshake headers.
        connection_headers = {name.strip().lower() for name in upstream.response.headers.get('connection', '').split(',')}
        response_headers = [(name.lower().encode('latin-1'), value.encode('latin-1'))
                            for name, value in upstream.response.headers.raw_items()
                            if name.lower() not in HOP_HEADERS | connection_headers
                            and not name.lower().startswith('sec-websocket-')]
        await socket.accept(headers=response_headers)

        async def client_to_upstream():
            while True:
                event = await socket.receive()
                if event['type'] == 'websocket.disconnect':
                    return
                data = event.get('text') if event.get('text') is not None else event.get('bytes')
                if fixed_model and isinstance(data, (str, bytes)):
                    payload = json.loads(data)
                    if isinstance(payload, dict) and payload.get('type') == 'response.create':
                        payload['model'] = fixed_model
                        data = json.dumps(payload).encode() if isinstance(data, bytes) else json.dumps(payload)
                await upstream.send(data)

        async def upstream_to_client():
            async for data in upstream:
                if isinstance(data, str):
                    await socket.send_text(data)
                else:
                    await socket.send_bytes(data)

        tasks = [asyncio.create_task(client_to_upstream()), asyncio.create_task(upstream_to_client())]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
            failed = False
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        if upstream is not None:
            await upstream.close()
        if socket.client_state != WebSocketState.DISCONNECTED and socket.application_state == WebSocketState.CONNECTED:
            try:
                await socket.close(code=1011 if failed else 1000)
            except RuntimeError:
                pass
