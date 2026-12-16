"""Explicit live-account compaction probe; uses synthetic history and real model quota."""
import argparse
import asyncio

import httpx

from codex_api_proxy.desktop.bindings import cached_models
from codex_api_proxy.desktop.server import create_simple_app
from codex_api_proxy.models import list_models
from codex_api_proxy.sse_utils import parse_sse_events


async def run():
    catalog = await list_models()
    ids = [entry['id'] for entry in catalog['data']]
    preferred, _ = cached_models()
    model = preferred if preferred in ids else ids[0]
    app = create_simple_app()
    payload = {
        'model': model,
        'instructions': 'You are a coding assistant. Summarize the conversation when compacting.',
        'input': [
            {'role': 'user', 'content': [{'type': 'input_text', 'text': 'We are building a Python local proxy. It must preserve protocol bytes and use one listening port.'}]},
            {'role': 'assistant', 'content': [{'type': 'output_text', 'text': 'The project uses Python, supports native relay, and listens on one configured port.'}]},
            {'type': 'compaction_trigger'},
        ],
        'stream': True, 'store': False,
    }
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://proxy', timeout=60) as client:
            response = await client.post('/v1/responses', json=payload)
            assert response.status_code == 200, f'Compaction upstream status: {response.status_code}'
            events = parse_sse_events(response.text)
            completed = [e['response'] for e in events if e.get('type') == 'response.completed']
            assert completed, 'Missing response.completed'
            assert any(i.get('type') in {'compaction', 'context_compaction'} for r in completed for i in r.get('output', [])), 'Missing compaction output'
            assert any(r.get('usage') for r in completed), 'Missing actual upstream usage'
    print('Live Codex compaction passed: /responses trigger -> actual compaction output and usage (no content logged)')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', action='store_true', required=True, help='Use the local Codex account and real quota')
    parser.parse_args()
    asyncio.run(run())
