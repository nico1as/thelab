"""Real, bounded provider + tool + handoff check. No generated shell commands are executed.

python tests/acceptance/check_provider_live.py --provider gemini --model gemini-3.7-flash --region eu
python tests/acceptance/check_provider_live.py --provider local --model qwen3-coder
python tests/acceptance/check_provider_live.py --provider anthropic_vertex --model claude-sonnet-5-5 --region eu
"""
import argparse
import asyncio
import json
import tempfile
from pathlib import Path

from the_lab.inference_settings import load_configuration
from the_lab.runtime import Runtime, content


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--provider', choices=['gemini', 'local', 'anthropic_vertex'], required=True)
    parser.add_argument('--model', required=True)
    parser.add_argument('--region', default='eu')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='thelab-provider-') as directory:
        config = load_configuration().reconfigured({
            'data_dir': Path(directory), 'provider': args.provider, 'model': args.model,
            'local_model': args.model, 'google_location': args.region,
            'thinking_level': 'auto', 'model_output_tokens': 2048})
        r = Runtime(config)
        r.closing = True  # tool contract only, never auto-schedule agents
        p = r.project('Provider acceptance', '')
        aid = p['director']
        (r.workspace(p['id']) / 'marker.txt').write_text('THELAB-PROVIDER-RECEIPT\n')
        history = [content('Diagnostic task: use files operation read path marker.txt. '
                           'After receiving its actual contents, answer with that marker in plain text. '
                           'Do not call any other tools or create agents.')]
        diagnostics = []
        async def record(value):
            diagnostics.append({k: value.get(k) for k in ['accepted', 'finish_reason', 'model_version', 'usage']})
        try:
            response, _ = await r.model.generate(history, r.context(r.store.get(aid)), on_response=record)
            calls = [part['function_call'] for part in response['parts'] if 'function_call' in part]
            assert len(calls) == 1, f'Expected one source-read call: {calls}'
            call = calls[0]
            assert call['name'] == 'files' and call['args']['operation'] == 'read'
            assert call['args']['path'] == 'marker.txt'
            result = await r.tool(aid, call['name'], call['args'], 'provider-check')
            history.extend([response, {'role': 'user', 'parts': [{'function_response': {
                'name': call['name'], 'response': result,
                **({'id': call['id']} if call.get('id') else {})}}]}])
            answer, _ = await r.model.generate(history, r.context(r.store.get(aid)), on_response=record)
            assert any('THELAB-PROVIDER-RECEIPT' in part.get('text', '') for part in answer['parts'])
            history.append(answer)
            summary, usage = await r.model.summarize(history, r.human_reference(r.store.get(aid)),
                                                     r.mission_reference(r.store.get(aid)))
            assert 'marker.txt' in summary and summary.strip()
            print(json.dumps({'provider': args.provider, 'model': args.model, 'region': args.region,
                              'real_file_read': True, 'tool_roundtrip': True, 'summary': True,
                              'responses': diagnostics, 'summary_usage': usage}, indent=2))
        finally:
            await r.close()


asyncio.run(main())
