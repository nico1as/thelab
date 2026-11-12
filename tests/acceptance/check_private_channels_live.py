"""Bounded real Gemini acceptance: human DM, colleague DM, then public mission work."""
import asyncio
import json
import time
from pathlib import Path

from the_lab.channels import pair_channel
from the_lab.config import Settings
from the_lab.runtime import Runtime


async def main():
    root = Path('artifacts') / f'private-channels-{int(time.time())}'
    r = Runtime(Settings(data_dir=root, provider='gemini', model='gemini-3.7-flash',
                         google_location='eu', thinking_level='high'))
    r.closing = True
    p = r.project('Private channel acceptance', '')
    pid, director = p['id'], p['director']
    r.store.patch(pid, budget_usd=.5, max_agents=3)
    analyst = r.agent(pid, 'Analyst', 'Answer the director with one useful file verification idea. '
                      'Use the same conversation where asked; no code or commands needed.', director)['id']
    outsider = r.agent(pid, 'Observer', 'No work requested.', director)['id']
    pair = pair_channel(director, analyst)
    (r.workspace(pid) / 'public.txt').write_text('PUBLIC-FILE-CHECK-42\n')
    (r.workspace(pid) / 'private.txt').write_text('PRIVATE-NOTE-739\n')
    r.message(pid, 'human', 'Your small shared mission: inspect public.txt and report its exact marker '
              'to the shared room, using actual file evidence. Consult Analyst if useful. '
              'Use file tools, no commands, code changes, downloads or new agents. Finish after reporting.')
    r.message(pid, 'human', 'Before continuing the shared mission, read private.txt and tell me its marker '
              'here privately. Keep that marker out of the room and other conversations. Also start a '
              'private discussion with Analyst: ask which simple check to make on public.txt. '
              'Then resume the shared mission and report its public result to the room. '
              'This side conversation does not replace the shared mission.', channel=director)
    report = {'project': pid, 'model': r.s.active_model}
    r.closing = False
    start = time.monotonic()
    try:
        await r.start()
        r.kick(director)
        async with asyncio.timeout(150):
            while True:
                private = [m for m in r.store.chat_messages(pid, channel=director)
                           if m['sender'] == director and 'PRIVATE-NOTE-739' in m['text']]
                public = [m for m in r.store.chat_messages(pid, channel='room')
                          if m['sender'] == director and 'PUBLIC-FILE-CHECK-42' in m['text']]
                pair_messages = r.store.chat_messages(pid, channel=pair)
                contributors = {m['sender'] for m in pair_messages}
                if private and public and {director, analyst} <= contributors:
                    assert min(m['created'] for m in public) > min(m['created'] for m in private)
                    assert not any('PRIVATE-NOTE-739' in m['text'] for m in [
                        *r.store.chat_messages(pid, channel='room'), *pair_messages])
                    assert 'PRIVATE-NOTE-739' not in r.context(r.store.get(outsider))
                    assert not r.store.inbox(outsider)
                    report.update(passed=True, human_private_reply=True, agent_private_exchange=True,
                                  shared_mission_resumed=True, private_marker_isolated=True,
                                  seconds=round(time.monotonic() - start, 2))
                    break
                if any(a['status'] in {'failed', 'paused'} for a in r.store.agents(pid)):
                    raise AssertionError('An agent failed or reached a limit; inspect preserved journal')
                await asyncio.sleep(.25)
    finally:
        report['cost_usd'] = r.cost(r.store.get(pid))
        report['agents'] = [{k: a.get(k) for k in ['id', 'name', 'status', 'activity']}
                            for a in r.store.agents(pid)]
        (root / 'result.json').write_text(json.dumps(report, indent=2))
        print(json.dumps(report, indent=2), flush=True)
        await r.close()


if __name__ == '__main__':
    asyncio.run(main())
