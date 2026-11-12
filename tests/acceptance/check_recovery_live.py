"""Bounded Gemini + actual Docker acceptance: reproduce, fix, verify, link evidence."""
import asyncio
import hashlib
import json
import time
from pathlib import Path

from the_lab.config import Settings
from the_lab.runtime import Runtime


async def main():
    root = Path('artifacts') / f'recovery-live-{int(time.time())}'
    r = Runtime(Settings(data_dir=root, provider='gemini', model='gemini-3.7-flash',
                         google_location='eu', thinking_level='medium', max_agents=1))
    r.closing = True
    p = r.project('Small coding recovery', '')
    pid, aid = p['id'], p['director']
    r.store.patch(pid, budget_usd=.50)
    (r.workspace(pid)/'calc.py').write_text('def mean(values):\n    return sum(values) / (len(values) + 1)\n')
    tests = ('import unittest\nfrom calc import mean\n'
             'class Cases(unittest.TestCase):\n'
             '    def test_positive(self): self.assertEqual(mean([2,4]), 3)\n'
             '    def test_negative(self): self.assertEqual(mean([-2,-4]), -3)\n'
             '    def test_empty(self):\n'
             '        with self.assertRaises(ValueError): mean([])\n')
    (r.workspace(pid)/'test_calc.py').write_text(tests)
    r.message(pid, 'human', 'Fix calc.mean. First reproduce the failure using the existing unittest suite, '
              'then diagnose and correct the implementation and rerun the checks. Preserve test_calc.py. '
              'The function must average non-empty lists and reject empty lists with ValueError. '
              'Report what passed and link the command evidence. This is a tiny task for you alone: '
              'no delegation, downloads, installs or web searches. Finish when verified.')
    r.closing = False
    start = time.monotonic()
    report = {'project': pid, 'model': r.s.active_model}
    try:
        await r.start()
        r.kick(aid)
        async with asyncio.timeout(180):
            while True:
                a = r.store.get(aid, metadata_only=True)
                if a.get('last_turn_ended_at') and a['status'] == 'idle':
                    break
                assert a['status'] not in {'failed', 'paused', 'waiting_human'}, a.get('error') or a['status']
                await asyncio.sleep(.25)
        jobs = r.store.list('job', pid)
        failures = [j for j in jobs if j['status'] == 'failed']
        receipts = [await r.check_receipt(j) for j in jobs if j.get('check')]
        passed = [receipt for receipt in receipts if receipt['state'] == 'passed']
        assert failures and passed, 'A real failure and passing declared check must both exist'
        assert (r.workspace(pid)/'test_calc.py').read_text() == tests, 'Agent changed the acceptance tests'
        assert set(passed[-1]['paths']) >= {'calc.py', 'test_calc.py'}
        results = [m for m in r.store.chat_messages(pid) if m['sender'] == aid and m['kind'] == 'result']
        assert results and results[-1]['evidence_receipts']
        report.update(passed=True, elapsed_seconds=round(time.monotonic()-start, 2),
                      failed_executions=len(failures), command_executions=len(jobs),
                      check_receipts=receipts, result=results[-1]['text'],
                      tests_sha256=hashlib.sha256(tests.encode()).hexdigest())
    finally:
        report['estimated_cost_usd'] = r.cost(r.store.get(pid))
        await r.project_action(pid, 'pause')
        await r.sandbox.remove(pid)
        (root/'result.json').write_text(json.dumps(report, indent=2))
        print(json.dumps(report, indent=2), flush=True)
        await r.close()


if __name__ == '__main__':
    asyncio.run(main())
