"""Real local GPU + sandbox coding check, bounded by a wall-clock deadline.
No model outputs or command successes are simulated. Preserves test artifacts.
"""
import argparse
import asyncio
import json
import time
from pathlib import Path

from the_lab.config import Settings
from the_lab.runtime import Runtime
from the_lab.store import uid


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--model', required=True)
    parser.add_argument('--thinking', action='store_true')
    parser.add_argument('--seconds', type=int, default=300)
    args = parser.parse_args()
    folder = Path('artifacts') / ('local-coding-' + args.model + '-' + str(int(time.time())))
    runtime = Runtime(Settings(data_dir=folder, provider='local', local_model=args.model,
                               local_thinking=args.thinking, local_output_tokens=8192 if args.thinking else 4096))
    start = time.monotonic()
    project = runtime.project('Local coding acceptance', '')
    pid, aid = project['id'], project['director']
    runtime.message(pid, 'human', '''Bounded coding acceptance. Implement clamp(value, low, high) in clamp.py:
return low if value<low, high if value>high, otherwise value; raise ValueError if low>high.
Write test_clamp.py with pytest assertions for below/inside/above/exact-boundaries and reversed bounds.
Use the existing Python environment; no downloads, no subagents. Run pytest in the actual sandbox,
fix any failures, then use yield_work with its successful job ID as evidence. Keep messages concise.''')
    try:
        await asyncio.wait_for(runtime.tasks[aid], args.seconds)
        a = runtime.store.get(aid)
        jobs = runtime.store.list('job', pid)
        assert a['status'] == 'idle', (a['status'], a.get('error'))
        successful = [j for j in jobs if 'pytest' in j['command'] and j['status'] == 'completed' and j.get('exit_code') == 0]
        assert successful, 'No successful test command'
        source = (runtime.workspace(pid)/'clamp.py').read_text()
        assert 'def clamp' in source
        # Independently execute fresh assertions in the real sandbox; do not trust agent tests alone.
        (runtime.workspace(pid) / '_independent_check.py').write_text(
            'from clamp import clamp\n'
            'assert [clamp(x, 0, 10) for x in (-2, 0, 4, 10, 12)] == [0, 0, 4, 10, 10]\n'
            'try:\n    clamp(1, 3, 2)\nexcept ValueError:\n    pass\n'
            'else:\n    raise AssertionError("Missing reversed-bounds error")\n'
            'print("independent checks passed")\n'
        )
        cmd = 'python _independent_check.py'
        job = await runtime.tool(aid, 'command', {'command': cmd, 'timeout': 20}, uid())
        result = await runtime.tool(aid, 'job', {'id': job['job_id'], 'operation': 'wait'}, uid())
        assert result['status'] == 'completed' and 'independent checks passed' in result['output'], result
        report = {'model': args.model, 'thinking': args.thinking, 'elapsed_seconds': round(time.monotonic()-start, 1),
                  'project': pid, 'artifacts': str(folder), 'agent_test_jobs': len(successful),
                  'independent_checks': True, 'usage': runtime.store.get(pid)['usage'],
                  'cost_usd': runtime.cost(runtime.store.get(pid))}
        (folder/'result.json').write_text(json.dumps(report, indent=2))
        print(json.dumps(report, indent=2))
    finally:
        await runtime.project_action(pid, 'pause')
        await runtime.sandbox.remove(pid)
        await runtime.close()


asyncio.run(main())
