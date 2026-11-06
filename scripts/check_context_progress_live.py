"""Real Gemini incident replay without executing proposed tools, plus live room fairness."""
import asyncio
import json
import shutil
import sqlite3
import time
from pathlib import Path

from the_lab.config import Settings
from the_lab.model import Gemini
from the_lab.runtime import Runtime


async def main():
    root = Path('artifacts') / f'context-progress-{int(time.time())}'
    root.mkdir(parents=True)
    pid, aid = '7385f804792c4b9c', '10fb1a68023d4134'
    settings = Settings(**json.loads(Path('data/inference.json').read_text()), data_dir=root / 'replay')
    r = Runtime(settings)
    r.closing = True
    source = sqlite3.connect('file:data/control.sqlite?mode=ro', uri=True)
    source.execute('BEGIN')
    for row in source.execute('SELECT * FROM records WHERE project=?', (pid,)):
        r.store.db.execute('INSERT INTO records VALUES (?,?,?,?,?)', row)
    for row in source.execute("SELECT * FROM agent_payloads WHERE agent IN "
                              "(SELECT id FROM records WHERE project=? AND kind='agent')", (pid,)):
        r.store.db.execute('INSERT INTO agent_payloads VALUES (?,?)', row)
    source.close()
    workspace = r.workspace(pid)
    workspace.mkdir(parents=True)
    for path in ['OBJECTIVE.md', 'STATE.md', 'DECISIONS.md', 'notes']:
        src = Path('data/projects') / pid / path
        if src.is_dir():
            shutil.copytree(src, workspace / path)
        elif src.exists():
            shutil.copyfile(src, workspace / path)
    report = {}
    try:
        before = r.store.get(aid)
        original = before['history']
        protected = original[max(i for i, t in enumerate(original) if t['role'] == 'model'):]
        context = await r.compact(aid)
        after = r.store.get(aid)
        assert after['context_usage']['fits']
        assert after['history'][-len(protected):] == protected
        diagnostics = []
        async def record(d):
            diagnostics.append(d)
        response, usage = await r.model.generate(after['history'], context, on_response=record,
                                                output_capacity=after['context_usage']['output_capacity'])
        assert response['parts'] and diagnostics[-1]['accepted']
        report['incident'] = {'before': before['context_usage'], 'after': after['context_usage'],
                              'latest_evidence_preserved': True, 'real_response_accepted': True,
                              'proposed_tools_executed': False, 'generation_usage': usage}
        print(json.dumps(report['incident']), flush=True)
    finally:
        await r.close()

    live = Runtime(Settings(**json.loads(Path('data/inference.json').read_text()), data_dir=root / 'fairness'))
    live.closing = True
    p = live.project('Context fairness', '')
    director = p['director']
    peer = live.agent(p['id'], 'Peer', 'Publish evidence only', director)['id']
    live.store.patch(p['id'], budget_usd=.30)
    checks = 0

    class ArrivalDuringRealCount(Gemini):
        async def context_usage(self, history, context):
            nonlocal checks
            usage = await super().context_usage(history, context)
            checks += 1
            # Genuine journal arrival after every real countTokens request. No model outputs are replaced.
            live.message(p['id'], peer, f'Independent observation {checks}', delivery='inform')
            return usage

    live.model = ArrivalDuringRealCount(live.s)
    live.message(p['id'], 'human', 'Reply with FAIRNESS-OK in plain text. This is a tiny harness check; '
                 'no files, commands, delegation or research are needed.')
    live.closing = False
    try:
        await asyncio.wait_for(live.run(director), 60)
        assert any('FAIRNESS-OK' in m['text'] and m['sender'] == director
                   for m in live.store.chat_messages(p['id']))
        assert checks <= 3, checks
        assert live.store.room_delta(live.store.get(director))['messages']
        report['fairness'] = {'real_context_checks': checks, 'real_answer': True,
                              'new_observations_remain_retrievable': True}
        (root / 'result.json').write_text(json.dumps(report, indent=2))
        print(json.dumps(report['fairness']), flush=True)
    finally:
        await live.close()


if __name__ == '__main__':
    asyncio.run(main())
