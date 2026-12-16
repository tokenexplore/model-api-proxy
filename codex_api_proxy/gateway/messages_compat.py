"""Legacy Messages/Codex conversion with real upstream usage, never invented totals."""
import json

from starlette.responses import JSONResponse, StreamingResponse

from codex_api_proxy.anthropic_messages import (
    anthropic_to_responses_request, responses_events_to_anthropic_message,
    stream_anthropic_message_events, encode_anthropic_sse,
)
from .errors import GatewayError
from .responses import response_bytes
from .transport import json_sse


def actual_usage(response):
    value = response.get('usage')
    if not isinstance(value, dict) or 'input_tokens' not in value or 'output_tokens' not in value:
        raise GatewayError(502, 'Upstream did not provide token usage', 'upstream_protocol_error')
    cached = value.get('input_tokens_details', {}).get('cached_tokens', 0)
    return {'input_tokens': value['input_tokens'] - cached, 'cache_read_input_tokens': cached,
            'output_tokens': value['output_tokens']}


async def forward_messages(adapter, payload, request):
    if any(payload.get(key) for key in ('thinking', 'compaction', 'context_management')):
        raise GatewayError(422, 'Claude-specific thinking/compaction requires the Claude native upstream; Codex cannot provide Claude signatures', 'native_upstream_required')
    converted = anthropic_to_responses_request(payload)
    response = await adapter.native('responses', request, body=json.dumps(converted).encode())
    if response.status_code >= 400:
        return response
    source = response_bytes(response)
    if not payload.get('stream'):
        events = []
        try:
            async for event in json_sse(source):
                events.append(event)
            complete = next((e['response'] for e in reversed(events) if e.get('type') == 'response.completed'), None)
            if complete is None:
                raise GatewayError(502, 'Incomplete Codex response', 'upstream_protocol_error')
            result = responses_events_to_anthropic_message(events, model=payload['model'])
            result['usage'] = actual_usage(complete)
            return JSONResponse(result)
        finally:
            await source.aclose()

    async def generate():
        complete = None
        async def normalized():
            nonlocal complete
            async for event in json_sse(source):
                if event.get('type') == 'response.completed':
                    complete = event.get('response')
                yield ('data: '+json.dumps(event)+'\n\n').encode()
        normalized_source = normalized()
        try:
            async for chunk in stream_anthropic_message_events(normalized_source, model=payload['model']):
                text = chunk.decode()
                if text.startswith('event: message_delta'):
                    if complete is None:
                        raise GatewayError(502, 'Incomplete Codex response', 'upstream_protocol_error')
                    event = json.loads(text.split('data: ', 1)[1])
                    event['usage'] = actual_usage(complete)
                    chunk = encode_anthropic_sse('message_delta', event)
                yield chunk
        except Exception:
            yield encode_anthropic_sse('error', {'type':'error','error':{'type':'api_error','message':'Codex compatibility stream failed; no complete usage is available'}})
        finally:
            await normalized_source.aclose()
            await source.aclose()
    return StreamingResponse(generate(), media_type='text/event-stream')
