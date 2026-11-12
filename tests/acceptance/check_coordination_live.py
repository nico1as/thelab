"""Bounded real Gemini checks: thinking controls and child -> parent communication.

Uses isolated files, no existing project history, no model mocks, no shell tools.
This validates transport/routing, not long-term research quality.
"""
import argparse
import asyncio
import json
import tempfile
from pathlib import Path

from google.genai import types

from the_lab.config import Settings
from the_lab.model import Gemini, thinking_config
from the_lab.runtime import Runtime


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--skip-probes', action='store_true')
    args = parser.parse_args()
    probes = []
    for model, region, effort in ([] if args.skip_probes else [('gemini-3.7-flash', 'eu', 'low'),
                                  ('gemini-3.7-flash', 'eu', 'high'),
                                  ('gemini-2.5-pro', 'europe-west4', 'medium')]):
        settings = Settings(model=model, google_location=region, thinking_level=effort)
        provider = Gemini(settings)
        try:
            reply = await provider.client.aio.models.generate_content(
                model=model, contents='Reply only OK.',
                config=types.GenerateContentConfig(max_output_tokens=8192,
                    automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                    thinking_config=thinking_config(settings)))
            assert reply.text and 'OK' in reply.text, (model, reply.finish_reason if hasattr(reply, 'finish_reason') else '')
            probes.append({'model': model, 'thinking': effort, 'accepted': True,
                           'usage': reply.usage_metadata.model_dump(exclude_none=True)})
            print(json.dumps(probes[-1]), flush=True)
        finally:
            await provider.close()
    with tempfile.TemporaryDirectory(prefix='thelab-coordination-') as folder:
        r = Runtime(Settings(data_dir=Path(folder), model='gemini-3.7-flash', google_location='eu', thinking_level='medium'))
        r.closing = True
        p = r.project('Routing acceptance', 'Review measurements.txt and tell the human whether the candidate improves the baseline. '
                      'This is a bounded measurement check: no further development, shell commands or additional agents.')
        parent = p['director']
        child = r.agent(p['id'], 'Measurement', 'Read measurements.txt and report the measured improvement to your parent using chat delivery=request. '
                        'Use parent request routing without notify or @mentions. Then finish your contribution.', parent)
        aid = child['id']
        (r.workspace(p['id'])/'measurements.txt').write_text('Independent measurement: baseline=17, candidate=23. Receipt: ROUTE-20260929.\n')
        r.store.patch(p['id'], budget_usd=0.30)
        r.message(p['id'], parent, child['task'], targets=[aid], kind='assignment')
        r.store.patch(parent, status='waiting_team')
        r.closing = False
        # Only start the child. Its chat delivery must actually wake the parent.
        r.kick(aid)
        try:
            async def completed():
                while True:
                    messages = r.store.chat_messages(p['id'])
                    reports = [m for m in messages if m['sender']==parent and m['kind'] in {'message','result'}]
                    if reports and any('23' in m['text'] or '6' in m['text'] for m in reports):
                        return reports
                    errors = [a for a in r.store.agents(p['id']) if a['status'] in {'failed','paused','recovering'}]
                    assert not errors, [(a['name'], a.get('error'), a.get('provider_incident')) for a in errors]
                    await asyncio.sleep(0.25)
            reports = await asyncio.wait_for(completed(), 90)
            messages = r.store.chat_messages(p['id'])
            delivered = [m for m in messages if m['sender']==aid and m['kind']=='message' and parent in m['targets']]
            assert delivered, 'No actual default chat notification to parent'
            report = {'thinking_probes': probes, 'default_parent_delivery': True,
                      'parent_automatically_woken': True, 'human_followups': 0,
                      'child_message': delivered[0]['text'], 'parent_response': [m['text'] for m in reports],
                      'routing_usage': r.store.get(p['id'])['usage'], 'cost_usd': r.cost(r.store.get(p['id']))}
            Path('artifacts').mkdir(exist_ok=True)
            Path('artifacts/coordination-live.json').write_text(json.dumps(report, indent=2))
            print(json.dumps(report, indent=2), flush=True)
        finally:
            await r.project_action(p['id'], 'pause')
            await r.sandbox.remove(p['id'])
            await r.close()


asyncio.run(asyncio.wait_for(main(), 180))
