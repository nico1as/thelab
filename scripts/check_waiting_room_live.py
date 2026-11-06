"""Real Gemini + sandbox: an ambient update enables coding while a dependency stays pending."""
import asyncio
import json
import time
from pathlib import Path

from the_lab.config import Settings
from the_lab.runtime import Runtime
from the_lab.store import uid


async def main():
    root = Path('artifacts') / f'waiting-room-{int(time.time())}'
    r = Runtime(Settings(data_dir=root, model='gemini-3.7-flash', google_location='eu', thinking_level='medium'))
    r.closing = True
    p = r.project('Ambient collaboration acceptance', 'Maintain timestamp conversion in parser.py. Final measurement from Bob is still required before the task is complete.')
    pid = p['id']
    r.store.patch(pid, budget_usd=0.30)
    r.store.patch(p['director'], status='paused')  # No paid director loop in this focused diagnostic.
    bob = r.agent(pid, 'Bob', 'Supply the final measurement later.', p['director'])
    alice = r.agent(pid, 'Alice', 'Maintain parser.py. Bob has not supplied the final measurement yet. '
                    'Use relevant shared information to make and test independent changes while waiting. '
                    'Keep the dependency on Bob pending. No new agents, downloads or long-running commands.', p['director'])
    aid = alice['id']
    (r.workspace(pid)/'parser.py').write_text('def seconds(timestamp):\n    return timestamp\n')
    await r.tool(aid, 'wait_for', {'agents':['Bob'], 'reason':'Final measurement from Bob'}, uid())
    r.closing = False
    # No @mention or human assignment to Alice. This event alone must resume her.
    r.message(pid, 'human', 'For everyone: timestamps are in milliseconds. The seconds() helper must divide by 1000. '
              'This change can be implemented and tested independently; Bob is still preparing the final measurement.')
    try:
        task = r.tasks[aid]
        await asyncio.wait_for(task, 120)
        a = r.store.get(aid)
        assert a['status'] == 'waiting_team' and bob['id'] in a['waiting_for']['agents'], a
        command = "python -c 'from parser import seconds; assert seconds(1500) == 1.5; assert seconds(0) == 0; print(\"independent validation passed\")'"
        job = await r.tool(aid, 'command', {'command':command, 'timeout':15}, uid())
        result = await r.tool(aid, 'job', {'id':job['job_id'], 'operation':'wait'}, uid())
        assert result['exit_code'] == 0 and 'independent validation passed' in result['output']
        messages = [m for m in r.store.chat_messages(pid) if m['sender']==aid]
        report = {'general_message_resumed_waiter':True, 'independent_code_check':True,
                  'original_dependency_preserved':True, 'human_followups':0,
                  'messages':[m['text'] for m in messages], 'cost_usd':r.cost(r.store.get(pid)),
                  'usage':r.store.get(pid)['usage'], 'project':pid}
        (root/'result.json').write_text(json.dumps(report, indent=2))
        print(json.dumps(report, indent=2))
    finally:
        await r.project_action(pid, 'pause')
        await r.sandbox.remove(pid)
        await r.close()


asyncio.run(main())
