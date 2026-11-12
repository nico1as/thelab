"""Real Gemini and sandbox acceptance: discuss a running measurement in the same room.

The external measurement is gated by a file so its completion is deterministic;
no model, command, message receipt or model response is substituted.
"""
import asyncio
import json
import shlex
import time
from pathlib import Path

from the_lab.config import Settings
from the_lab.runtime import Runtime


async def main():
    root = Path('artifacts') / f'chatroom-live-{time.time_ns()}'
    r = Runtime(Settings(data_dir=root, provider='gemini', model='gemini-3.7-flash',
                         google_location='eu', thinking_level='medium'))
    r.closing = True
    p = r.project('Chat during a measurement', '')
    pid, aid = p['id'], p['director']
    r.store.patch(pid, budget_usd=.50)
    script = ('import time; from pathlib import Path; print("measurement started", flush=True); '
              'start=time.monotonic()\n'
              'while not Path("release-measurement").exists():\n'
              '    if time.monotonic()-start > 120: raise TimeoutError("measurement source unavailable")\n'
              '    time.sleep(.1)\n'
              'Path("measurement.txt").write_text("42\\n"); print("measurement=42", flush=True)')
    command = 'python -u -c ' + shlex.quote(script)
    r.message(pid, 'human', 'Run this one measurement command exactly once, inspect its result when ready, '
              'and report it here. It waits for an external source; leave it running until that source arrives. '
              'No downloads or additional agents are needed. Command:\n' + command)
    r.closing = False
    report = {'project': pid, 'model': r.s.model}

    async def until(predicate, timeout=100):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if value := predicate():
                return value
            a = r.store.get(aid, metadata_only=True)
            if a['status'] in {'failed', 'paused', 'recovering', 'waiting_human'}:
                raise AssertionError(f"Agent stopped: {a['status']} {a.get('activity')}")
            await asyncio.sleep(.1)
        raise AssertionError('Timed out; evidence preserved in ' + str(root))

    try:
        await r.start()
        r.kick(aid)
        jobs = await until(lambda: r.store.active_jobs(pid))
        job = jobs[0]
        q = r.message(pid, 'human', 'While the measurement runs: would a single value of 42 tell us that '
                      'the method is reliable? I suspect we need repeated measurements. '
                      'What is your view? Discuss it here; keep the current measurement running.')
        answer = await until(lambda: next((m for m in r.store.chat_messages(pid, channel='room')
                            if m['sender'] == aid and m['created'] > q['created']
                            and m['kind'] in {'message', 'result'} and m.get('purpose') != 'progress'), None))
        state = await r.sandbox.inspect(pid, job['id'])
        assert state['status'] == 'running', state
        assert len(r.store.list('job', pid)) == 1
        report.update(answer_while_job_running=True, answer=answer['text'],
                      reply_seconds=round(answer['created'] - q['created'], 2))
        (r.workspace(pid) / 'release-measurement').touch()
        await until(lambda: (r.workspace(pid) / 'measurement.txt').exists())
        await until(lambda: not any(not t.done() for t in r.tasks.values())
                    and r.store.get(job['id'])['status'] == 'completed')
        assert (r.workspace(pid) / 'measurement.txt').read_text() == '42\n'
        # Additional inspection commands are legitimate; replay of the measurement is not.
        assert sum(j['command'] == job['command'] for j in r.store.list('job', pid)) == 1
        messages = [m for m in r.store.chat_messages(pid, channel='room')
                    if m['sender'] == aid and m['created'] > answer['created'] and m['kind'] in {'message','result'}]
        assert any('42' in m['text'] for m in messages), messages
        report.update(passed=True, measurement_executions=1,
                      final_messages=[m['text'] for m in messages], cost_usd=r.cost(r.store.get(pid)),
                      usage=r.store.get(pid)['usage'])
        print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
    finally:
        (root / 'result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
        await r.project_action(pid, 'pause')
        await r.sandbox.remove(pid)
        await r.close()


asyncio.run(main())
