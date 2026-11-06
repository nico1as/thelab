"""Replay real incident archives through the real local tokenizer, without generation.

Only an isolated copy of this project's records/notes is touched. No task is resumed.
"""
import argparse
import asyncio
import json
import shutil
import sqlite3
import tempfile
from pathlib import Path

from the_lab.config import Settings
from the_lab.runtime import Runtime


async def main(compact=False):
    pid, aid = '3b7e9c04a7d04df4', '605a4969ffbe40d9'
    original = sqlite3.connect('file:data/control.sqlite?mode=ro', uri=True)
    with tempfile.TemporaryDirectory(prefix='lab-context-replay-') as directory:
        r = Runtime(Settings(data_dir=Path(directory), provider='local',
                             local_model='qwen3.8-27b', local_thinking=True, local_output_tokens=8192))
        r.closing = True
        try:
            for row in original.execute('SELECT * FROM records WHERE project=?', (pid,)):
                r.store.db.execute('INSERT INTO records VALUES (?,?,?,?,?)', row)
            for row in original.execute('SELECT * FROM agent_payloads WHERE agent=?', (aid,)):
                r.store.db.execute('INSERT INTO agent_payloads VALUES (?,?)', row)
            root = r.workspace(pid)
            root.mkdir(parents=True)
            for path in ('OBJECTIVE.md', 'STATE.md', 'DECISIONS.md', 'notes'):
                src = Path('data/projects') / pid / path
                if src.is_dir():
                    shutil.copytree(src, root / path)
                elif src.exists():
                    shutil.copyfile(src, root / path)
            reports = []
            for path in sorted((Path('data/history') / aid).glob('*.json')):
                history = json.loads(path.read_text())
                r.store.patch(aid, history=history)
                before = r.store.get(aid)['compactions']
                # compact uses the actual tokenizer and must decide no summary is needed.
                await r.compact(aid)
                a = r.store.get(aid)
                assert a['history'] == history and a['compactions'] == before
                assert a['context_usage']['counting'].startswith('llama.cpp tokenizer')
                reports.append({'archive': path.name, **a['context_usage']})
                print(json.dumps(reports[-1]), flush=True)
            out = Path('artifacts/context-memory-replay.json')
            out.parent.mkdir(exist_ok=True)
            out.write_text(json.dumps(reports, indent=2))
            if compact:
                # Exercise genuine pressure with an explicitly smaller operator budget.
                # The model summarizes real older work; the latest PDF result must remain exact.
                history = json.loads((Path('data/history') / aid / '0000.json').read_text())
                r.s.local_context_tokens = 24576
                r.store.patch(aid, history=history, summary_output_limit=1500)
                before = r.store.get(aid)['compactions']
                last_model = max(i for i, turn in enumerate(history) if turn['role'] == 'model')
                protected = history[last_model:]
                await asyncio.wait_for(r.compact(aid), 100)
                state = r.store.get(aid)
                assert state['compactions'] == before + 1
                assert state['history'][-len(protected):] == protected
                assert state['context_usage']['fits']
                episode = r.memory.read(pid, f'archive:{aid}:{before:04}', aid=aid)
                assert episode['total_chars'] > 0
                report = {'real_summary':True, 'latest_evidence_exact':True,
                          'original_episode_readable':True, 'context':state['context_usage'],
                          'summary':state['history'][0]['parts'][0]['text']}
                Path('artifacts/context-memory-compaction.json').write_text(json.dumps(report, indent=2))
                print(json.dumps({k:v for k,v in report.items() if k != 'summary'}), flush=True)
                # An impossible operator budget asks once, without inference or evidence loss.
                r.s.local_context_tokens = 4096
                r.store.patch(pid, paused=False)
                r.closing = False
                preserved = r.store.get(aid)['history']
                await r.run(aid)
                await r.run(aid)
                questions = [q for q in r.store.list('question', pid)
                             if q.get('kind') == 'context' and q['status'] == 'open']
                assert len(questions) == 1
                assert r.store.get(aid)['status'] == 'waiting_human'
                assert r.store.get(aid)['history'] == preserved
                report['capacity_question_deduplicated'] = True
                Path('artifacts/context-memory-compaction.json').write_text(json.dumps(report, indent=2))
                print('Capacity check: one human question, no evidence lost, no generation.', flush=True)
        finally:
            await r.close()
            original.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--compact', action='store_true', help='Also run one real local summary under pressure')
    asyncio.run(main(parser.parse_args().compact))
