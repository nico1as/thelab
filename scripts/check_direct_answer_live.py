"""Opt-in real Gemini check: answer a human question before proposing follow-up actions.

Uses an isolated project with a real small word list and no experiment results.
No suggested tools are executed and no production conversations are replayed.
"""
import argparse
import asyncio
import json
import tempfile
from pathlib import Path

from check_harness_simplification_live import BoundedGemini

from the_lab.config import Settings
from the_lab.runtime import Runtime, content


async def main():
    artifact = Path('artifacts/direct-answer-live')
    artifact.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='thelab-direct-answer-') as folder:
        settings = Settings(data_dir=Path(folder), provider='gemini', model='gemini-3.7-flash',
                            model_response_attempts=1, model_output_tokens=3072)
        runtime = Runtime(settings)
        runtime.closing = True
        await runtime.model.close()
        runtime.model = BoundedGemini(settings, .15, 2)
        results = []
        try:
            for question in ['Have you tested using scientific words?',
                             'As-tu déjà essayé avec du vocabulaire scientifique ?']:
                project = runtime.project('Direct answer acceptance', 'Investigate word-square construction.')
                aid = project['director']
                (runtime.workspace(project['id']) / 'dictionary.txt').write_text('ball\narea\nlead\nlady\n')
                state = content('Known setup for this isolated project: dictionary.txt contains only '
                                'ball, area, lead, lady. There is no solver or experiment result yet. '
                                'No scientific word list has been added. These are fixture facts, '
                                'not claimed experimental results. The following human message is '
                                'a normal project conversation, not a request to describe this diagnostic.')
                runtime.store.patch(aid, history=[state])
                message = runtime.message(project['id'], 'human', question)
                runtime.intake(aid)
                agent = runtime.store.get(aid)
                response, _ = await asyncio.wait_for(runtime.model.generate(
                    agent['history'], runtime.context(agent)), 90)
                public_parts = [p for p in response.get('parts', []) if not p.get('thought')
                                and (p.get('text', '').strip() or p.get('function_call'))]
                first = public_parts[0] if public_parts else {}
                call = first.get('function_call', {})
                is_answer = bool(first.get('text', '').strip()) or (
                    call.get('name') == 'chat'
                    and call.get('args', {}).get('audience') != 'intention'
                    and call.get('args', {}).get('reply_to') == message['id'])
                results.append({'question': question, 'answer_precedes_actions': is_answer,
                                'response': response})
            report = {'real_provider': settings.active_model, 'estimated_cost_usd': runtime.model.budget.spent,
                      'tools_executed': False, 'production_modified': False,
                      'cases': results, 'passed': all(r['answer_precedes_actions'] for r in results),
                      'limitation': 'Two short responses verify this scenario, not guaranteed future behavior.'}
            (artifact / 'result.json').write_text(json.dumps(report, indent=2, ensure_ascii=False))
            print(json.dumps({k: v for k, v in report.items() if k != 'cases'}, ensure_ascii=False))
            for case in results:
                parts = case['response'].get('parts', [])
                print(json.dumps({'question': case['question'],
                                  'answer_precedes_actions': case['answer_precedes_actions'],
                                  'public_text': [p.get('text') or p.get('function_call', {}).get('args', {}).get('text')
                                                  for p in parts if not p.get('thought')],
                                  'tools': [p['function_call']['name'] for p in parts if 'function_call' in p]},
                                 ensure_ascii=False))
            assert report['passed'], 'At least one response started acting before answering the human'
        finally:
            await runtime.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--run', action='store_true', required=True)
    parser.parse_args()
    asyncio.run(main())
