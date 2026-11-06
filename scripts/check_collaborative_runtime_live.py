"""Real Gemini, real team, real sandbox, isolated synthetic task; no production data.

Checks initial response, delegation, useful room exchange, private reply and @ reply.
The protocol/browser tests separately exercise concurrent delivery and submission races.
"""
import asyncio
import json
import time
from pathlib import Path

from the_lab.communication import CONVERSATION_TOOLS, validate_communication
from the_lab.config import Settings
from the_lab.runtime import Runtime
from the_lab.store import uid


async def main():
    root = Path('artifacts') / f'collaborative-runtime-{int(time.time())}'
    r = Runtime(Settings(data_dir=root, provider='gemini', model='gemini-3.7-flash',
                         google_location='eu', thinking_level='high'))
    r.closing = True
    p = r.project('Collaborative acceptance', '')
    pid, director = p['id'], p['director']
    # Reproduce switching from local inference before this agent has done any work.
    r.store.patch(director, inference_model='local:qwen3-coder')
    r.store.patch(pid, budget_usd=1.0, max_agents=3)
    r.message(pid, 'human',
              'Build heading_index.py using only Python standard library. Implement '
              'headings(text) returning (level, title) tuples for Markdown ATX headings '
              '(one to six # followed by a space, starting at column zero); ignore other lines. '
              'Organize a small team: delegate an independent review/test contribution to one '
              'colleague, exchange findings in our shared room, and deliver tested code together. '
              'This is a small bounded task; no downloads or extra features. '
              'Finish once implementation and review agree and the tests pass.')
    r.closing = False
    started = time.monotonic()

    async def until(predicate, timeout=180):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if result := predicate():
                return result
            failures = [a for a in r.store.agents(pid) if a['status'] in {'failed', 'paused', 'recovering'}]
            assert not failures, [(a['name'], a.get('activity'), a.get('error')) for a in failures]
            await asyncio.sleep(.2)
        raise AssertionError('Acceptance timed out; full journal is preserved in ' + str(root))

    def settled():
        return not any(not task.done() for task in r.tasks.values()) and not r.store.active_jobs(pid)

    def reply_to_human(channel, after, marker):
        return next((m for m in r.store.chat_messages(pid, channel=channel)
                     if m['sender'] not in {'human', 'system'} and m['created'] > after
                     and marker in m['text']), None)

    report = {'project': pid, 'model': r.s.model}
    try:
        r.intake(director)
        original_request = r.store.get(director)['history']
        await r.compact(director)
        assert r.store.get(director)['history'] == original_request
        assert r.store.get(director)['compactions'] == 0
        await r.start()
        r.kick(director)
        await until(lambda: len(r.store.agents(pid)) > 1)
        await until(settled)
        report['team_seconds'] = round(time.monotonic() - started, 2)
        agents = r.store.agents(pid)
        calls = r.store.list('call', pid, 1000)
        first_work = next(c for c in calls if c['agent_id'] == director and c['name'] not in CONVERSATION_TOOLS)
        assert first_work['args']['communication']['natural_speech'].strip() or any(
            c['name'] == 'chat' and c['agent_id'] == director and c['created'] < first_work['created'] for c in calls
        ), 'Director worked before responding'
        actions = [c for c in calls if c['name'] not in CONVERSATION_TOOLS]
        for call in actions:
            validate_communication([{'function_call': {'name': call['name'], 'args': call['args']}}])
            assert call['result'].get('communication_published'), call
        report['actions_with_communication'] = len(actions)
        report['first_response_before_work'] = True
        report['first_request_preserved_verbatim'] = True
        public = r.store.chat_messages(pid, channel='room')
        contributors = {m['sender'] for m in public if m['kind'] in {'message', 'result'}
                        and m['sender'] not in {'human', 'system'}}
        assert len(contributors) > 1, 'Only the director spoke'
        assert any(m['sender'] != director and m['targets'] for m in public
                   if m['sender'] not in {'human', 'system'}), 'No child exchange with a colleague'
        report['agents'] = [a['name'] for a in agents]
        report['room_contributors'] = len(contributors)
        report['intentions'] = sum(m['kind'] == 'update' for m in public)
        assert report['intentions'] >= len(actions)
        substantive = [m for m in public if m['sender'] == director and m['kind'] == 'message']
        assert len(substantive) > 1, 'Director posted only its opening message'
        report['director_updates'] = len(substantive)
        check = "from heading_index import headings; assert headings('# One\\ntext\\n## Two\\n####### No\\n#No\\n###### Six') == [(1, 'One'), (2, 'Two'), (6, 'Six')]; print('INDEPENDENT_HEADING_CHECK_OK')"
        import shlex
        job = await r.tool(director, 'command', {'command': 'python -c ' + shlex.quote(check), 'timeout': 15}, uid())
        result = await r.tool(director, 'job', {'id': job['job_id'], 'operation': 'wait'}, uid())
        assert result['exit_code'] == 0, result
        report['independent_code_check'] = True
        # A direct human exchange must remain private even after public team work.
        private = r.message(pid, 'human', 'Where is the implementation file? Reply here with '
                            'the path and the exact marker PRIVATE-REPLY-ACCEPTANCE. '
                            'Do not share this exchange or change the completed mission.', channel=director)
        answer = await until(lambda: reply_to_human(director, private['created'], 'PRIVATE-REPLY-ACCEPTANCE'), 60)
        await until(settled, 60)
        assert not any('PRIVATE-REPLY-ACCEPTANCE' in m['text']
                       for m in r.store.chat_messages(pid, channel='room'))
        report['private_reply'] = answer['id']
        public_question = r.message(pid, 'human', '@Director Give the team a brief factual '
                                    'status of the delivered code and tests. Include ROOM-REPLY-ACCEPTANCE. '
                                    'No further development needed.')
        answer = await until(lambda: reply_to_human('room', public_question['created'], 'ROOM-REPLY-ACCEPTANCE'), 60)
        await until(settled, 60)
        report['mention_reply'] = answer['id']
        report['cost_usd'] = r.cost(r.store.get(pid))
        report['usage'] = r.store.get(pid)['usage']
        report['elapsed_seconds'] = round(time.monotonic() - started, 2)
        report['passed'] = True
        print(json.dumps(report, indent=2), flush=True)
    finally:
        report['messages'] = r.store.chat_messages(pid)
        (root / 'result.json').write_text(json.dumps(report, indent=2))
        await r.project_action(pid, 'pause')
        await r.sandbox.remove(pid)
        await r.close()


asyncio.run(main())
