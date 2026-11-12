"""Opt-in real Gemini file-edit probe, isolated from production projects.

Run with .venv/bin/python tests/acceptance/check_efficient_edits_live.py --run.
This tests native edit behavior, not end-to-end multi-agent efficiency.
"""

import argparse
import asyncio
import json
import time
from pathlib import Path

from check_research_dialogue_live import SpendLimit

from the_lab.config import Settings
from the_lab.runtime import Runtime
from the_lab.store import uid


async def run():
    output = Path('artifacts') / ('efficient-edits-' + time.strftime('%Y%m%d-%H%M%S'))
    settings = Settings(data_dir=output / 'data', model_output_tokens=2048, model_response_attempts=3)
    budget = SpendLimit(settings, .20)
    r = Runtime(settings)
    r.closing = True
    p = r.project('Native targeted edits', '')
    aid = p['director']
    original = ('# Retain this adapter and its unrelated documentation.\n'
                'def missing(payload):\n    return payload["total_missing_cells"]\n'
                + ''.join(f'# Stable documentation line {i}: keep unrelated material intact.\n' for i in range(140))
                + 'def completeness(payload):\n    return payload["overall_completeness_pct"]\n'
                + 'def stats(payload):\n    return payload["stats"]\n')
    target = r.workspace(p['id']) / 'adapter.py'
    target.write_text(original)
    expected = original.replace('"total_missing_cells"', '"missing_cells"').replace(
        '"overall_completeness_pct"', '"completeness_pct"').replace('"stats"', '"column_stats"')
    r.message(p['id'], 'human', 'Update adapter.py to the agreed API fields: missing_cells, '
              'completeness_pct and column_stats. Preserve all unrelated content. This is a tiny '
              'file-edit task; no commands, installations, new agents or extra reports. Finish briefly.')
    report = {'scope': 'Real Gemini and real native tools; no production state', 'turns': []}
    try:
        for turn in range(6):
            r.intake(aid)
            a = r.store.get(aid)
            context = r.context(a)
            usage = await r.model.context_usage(a['history'], context)
            budget.reserve(3 * (usage.input_tokens + 1024), 3 * settings.model_output_tokens)

            async def account(diagnostic):
                r.account(p['id'], diagnostic['usage'])
                budget.account(diagnostic['usage'])
                r.store.event(p['id'], 'model.response', {'agent_id': aid, **diagnostic})

            response, _ = await r.model.generate(a['history'], context, on_response=account,
                                                 output_capacity=settings.model_output_tokens)
            calls = [{'key': uid(), **part['function_call']} for part in response['parts'] if part.get('function_call')]
            if any(c['name'] not in {'files', 'edit_file', 'write_file', 'chat', 'yield_work'} for c in calls):
                report['stop_reason'] = 'Proposed tools outside diagnostic scope; not executed'
                break
            r.store.patch(aid, history=a['history'] + [response], pending=calls)
            stopped = await r.execute_pending(aid) if calls else True
            entry = {'turn': turn + 1, 'tools': [c['name'] for c in calls],
                     'edit_pairs': [len(c['args'].get('edits', [1])) for c in calls if c['name'] == 'edit_file'],
                     'errors': [r.store.get(c['key'])['result'].get('error') for c in calls],
                     'estimated_usd': round(budget.spent, 6)}
            report['turns'].append(entry)
            print(json.dumps(entry), flush=True)
            if stopped:
                break
    finally:
        report.update(exact_expected_content=target.read_text() == expected,
                      estimated_usd=budget.spent, usage=r.store.get(p['id'])['usage'],
                      limit='No full CSV benchmark or guarantee of fewer autonomous turns.')
        (output / 'result.json').write_text(json.dumps(report, indent=2))
        r.store.close()
        print(json.dumps({'report': str(output / 'result.json'),
                          'exact_expected_content': report['exact_expected_content'],
                          'estimated_usd': budget.spent}), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', action='store_true', help='Allow a real Gemini probe, estimated cap $0.20')
    if parser.parse_args().run:
        asyncio.run(run())
    else:
        parser.print_help()
