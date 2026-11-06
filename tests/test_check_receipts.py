"""Real source files and real container executions; no model or runner substitutes."""
import os

import pytest

from the_lab.config import Settings
from the_lab.evidence import check_state, fingerprints
from the_lab.runtime import Runtime
from the_lab.store import Store, uid


def test_fingerprints_preserve_content_identity_and_report_missing_or_unsafe_paths(tmp_path):
    (tmp_path / 'impl.py').write_text('value = 1\n')
    before = fingerprints(tmp_path, ['impl.py'])
    job = {'status': 'completed', 'exit_code': 0, 'check': {'before': before, 'after': before}}
    assert check_state(job, fingerprints(tmp_path, ['impl.py'])) == 'passed'
    (tmp_path / 'impl.py').write_text('value = 2\n')
    assert check_state(job, fingerprints(tmp_path, ['impl.py'])) == 'stale'
    assert all('error' in value for value in fingerprints(tmp_path, ['missing.py', '../outside']).values())
    assert check_state({'status': 'completed', 'exit_code': 0}) == 'undeclared'


container = pytest.mark.skipif(os.getenv('LAB_CONTAINER_TESTS') != '1', reason='Real container opt-in')


async def run_command(r, aid, **args):
    result = await r.tool(aid, 'command', args, uid())
    result = await r.tool(aid, 'job', {'id': result['job_id'], 'operation': 'wait'}, uid())
    assert result['status'] not in {'starting', 'running'}
    return result


@container
@pytest.mark.integration
@pytest.mark.asyncio
async def test_real_fail_inspect_retry_fix_validate_and_detect_later_regression(tmp_path):
    r = Runtime(Settings(data_dir=tmp_path))
    r.closing = True
    p = r.project('Recovery and receipts', '')
    aid = p['director']
    try:
        await r.tool(aid, 'write_file', {'path': 'calc.py', 'content': 'def double(x): return x + 1\n'}, uid())
        await r.tool(aid, 'write_file', {'path': 'test_calc.py', 'content':
            'import unittest\nfrom calc import double\n'
            'class Cases(unittest.TestCase):\n'
            '    def test_positive(self): self.assertEqual(double(7), 14)\n'
            '    def test_zero(self): self.assertEqual(double(0), 0)\n'
            '    def test_negative(self): self.assertEqual(double(-3), -6)\n'}, uid())
        args = {'command': 'python -B -m unittest -v test_calc', 'check': 'Double positive, zero and negative values',
                'check_paths': ['calc.py', 'test_calc.py']}
        first = await run_command(r, aid, **args)
        assert first['exit_code'] != 0 and 'AssertionError' in first['output']
        await r.tool(aid, 'files', {'operation': 'read', 'path': 'calc.py'}, uid())
        await run_command(r, aid, command='python -c "print(123)"')
        second = await run_command(r, aid, **args)
        attempts = r.store.recent_command_failures(p['id'], aid)
        assert len(attempts) == 1 and attempts[0]['attempts'] == 2
        assert {j['id'] for j in attempts[0]['recent']} == {first['id'], second['id']}
        await r.tool(aid, 'job', {'id': second['id'], 'operation': 'inspect'}, uid())
        assert r.store.command_attempts(second)['attempts'] == 2
        r.save_compaction(r.store.get(aid), 'Inspected the failed assertion; fix still needed.', [])
        assert r.mission_reference(r.store.get(aid))['recent_command_failures'][0]['attempts'] == 2
        reopened = Store(tmp_path/'control.sqlite')
        try:
            assert reopened.recent_command_failures(p['id'], aid)[0]['attempts'] == 2
        finally:
            reopened.close()
        await r.tool(aid, 'edit_file', {'path': 'calc.py', 'old': 'x + 1', 'new': 'x * 2'}, uid())
        passed = await run_command(r, aid, **args)
        assert passed['exit_code'] == 0 and 'Ran 3 tests' in passed['output']
        assert not r.store.recent_command_failures(p['id'], aid)
        assert r.store.get(aid)['evidence_jobs'] == [passed['id']]
        receipt = await r.check_receipt(passed)
        assert receipt['state'] == 'passed' and set(receipt['revisions']) == {'calc.py', 'test_calc.py'}
        inspected = await r.tool(aid, 'job', {'id': passed['id'], 'operation': 'inspect'}, uid())
        assert inspected['evidence']['state'] == 'passed'
        result = await r.tool(aid, 'yield_work', {'summary': 'The three assertions pass.'}, uid())
        assert result['validation'] == 'reported'
        message = r.store.chat_messages(p['id'])[-1]
        assert message['evidence_receipts'][0]['job_id'] == passed['id']
        await r.tool(aid, 'edit_file', {'path': 'calc.py', 'old': 'x * 2', 'new': 'x * 3'}, uid())
        assert (await r.check_receipt(passed))['state'] == 'stale'
        inspected = await r.tool(aid, 'job', {'id': passed['id'], 'operation': 'inspect'}, uid())
        assert inspected['exit_code'] == 0 and inspected['evidence']['state'] == 'stale'
        result = await r.tool(aid, 'yield_work', {'summary': 'Code changed after the test.'}, uid())
        assert result['validation'] == 'unverified'
        ordinary = await run_command(r, aid, command='echo OK')
        result = await r.tool(aid, 'yield_work', {'summary': 'Echo is not a test', 'evidence_jobs': [ordinary['id']]}, uid())
        assert result['validation'] == 'unverified'
        await r.sandbox.remove(p['id'])
        assert (await r.check_receipt(passed))['state'] == 'stale'  # No container required for old evidence.
        assert r.store.get(passed['id'])['status'] == 'completed'
    finally:
        await r.sandbox.remove(p['id'])
        await r.close()


@container
@pytest.mark.integration
@pytest.mark.asyncio
async def test_real_check_detects_edits_while_running_and_missing_declared_scope(tmp_path):
    r = Runtime(Settings(data_dir=tmp_path, command_wait_seconds=0))
    r.closing = True
    p = r.project('Concurrent edit', '')
    aid = p['director']
    try:
        (r.workspace(p['id'])/'calc.py').write_text('value = 1\n')
        clean = await run_command(r, aid, command='python -B -c "import calc; assert calc.value == 1"',
                                  check='Initial value is 1', check_paths=['calc.py'])
        assert (await r.check_receipt(clean))['state'] == 'passed'
        started = await r.tool(aid, 'command', {
            'command': 'python -c "import time; time.sleep(1); import calc; assert calc.value == 2"',
            'check': 'Value is 2', 'check_paths': ['calc.py']}, uid())
        await r.tool(aid, 'edit_file', {'path': 'calc.py', 'old': '1', 'new': '2'}, uid())
        completed = await r.tool(aid, 'job', {'id': started['job_id'], 'operation': 'wait'}, uid())
        assert completed['exit_code'] == 0
        assert (await r.check_receipt(completed))['state'] == 'changed_during_check'
        untracked = await run_command(r, aid, command='echo OK', check='Unscoped command')
        assert (await r.check_receipt(untracked))['state'] == 'untracked'
    finally:
        await r.sandbox.remove(p['id'])
        await r.close()
