"""Continuity contracts against real journals/files; no replacement model responses."""
import json

import pytest

from the_lab.config import Settings
from the_lab.context_window import ContextUsage, complete_suffix
from the_lab.runtime import Runtime, content
from the_lab.store import uid


def test_large_latest_round_and_following_human_input_are_never_summarized():
    history = [content('Old objective'), {'role': 'model', 'parts': [{'text': 'Old progress'}]},
               content('Older evidence'),
               {'role': 'model', 'parts': [
                   {'function_call': {'name': 'files', 'args': {'path': 'rules.txt'}}},
                   {'function_call': {'name': 'files', 'args': {'path': 'data.txt'}}}]},
               {'role': 'user', 'parts': [
                   {'function_response': {'name': 'files', 'response': {'text': 'Exact evidence ' * 3000}}},
                   {'function_response': {'name': 'files', 'response': {'text': 'Second result'}}}]},
               content('Human correction that must stay verbatim')]
    prefix, recent = complete_suffix(history, 700)
    assert prefix == history[:3] and recent == history[3:]
    assert prefix + recent == history
    assert complete_suffix([content('Only a first request')], 1) == ([], [content('Only a first request')])
    assert complete_suffix(history[3:], 1) == ([], history[3:])


def test_pressure_reserves_generation_and_margin_in_tokens():
    count = ContextUsage(18000, 32768, 8192, 'actual tokenizer')
    assert count.fits and not count.pressure and count.input_limit == 23552
    assert ContextUsage(22000, 32768, 8192, 'actual tokenizer').pressure
    assert not ContextUsage(25000, 32768, 8192, 'actual tokenizer').fits
    assert not ContextUsage(1, 4096, 8192, 'actual tokenizer').fits
    # Real incident: a 16K response fits; reserving a hypothetical 64K retry blocked it.
    incident = ContextUsage(102390, 131072, 16384, 'Vertex countTokens')
    assert incident.fits and incident.input_limit == 113664
    assert incident.output_capacity == 27658
    assert incident.public()['output_capacity'] == 27658


def test_accepted_summary_under_pressure_has_room_for_new_work_before_recompacting():
    # A summary that fits but only saves a little must not be regenerated at every turn.
    after = ContextUsage(22000, 32768, 8192, 'actual tokenizer')
    assert after.pressure and after.fits
    assert after.input_tokens < after.next_compaction_tokens <= after.input_limit
    assert after.next_compaction_tokens - after.input_tokens >= 1024
    near_full = ContextUsage(23500, 32768, 8192, 'actual tokenizer')
    assert near_full.next_compaction_tokens == near_full.input_limit


@pytest.mark.asyncio
async def test_large_tool_result_is_paged_and_exact_original_survives_restart(tmp_path):
    r = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    r.closing = True
    p = r.project('Result continuity', '')
    aid = p['director']
    sibling = r.agent(p['id'], 'Reader', 'Read independently', aid)
    r.intake(aid)
    text = 'évidence ' * 2200 + 'FINAL ASSERTION: score is 42'
    (r.workspace(p['id']) / 'rules.txt').write_text(text)
    call = {'name': 'files', 'args': {'operation': 'read', 'path': 'rules.txt', 'limit':24000}, 'key': uid()}
    round_ = {'role':'model', 'parts':[{'function_call':{'name':call['name'], 'args':call['args']}}]}
    r.store.patch(aid, history=[round_], pending=[call])
    await r.execute_pending(aid)
    a = r.store.get(aid)
    projected = a['history'][-1]['parts'][0]['function_response']['response']
    assert projected['next_offset'] == 12000 and 'FINAL ASSERTION' not in projected['excerpt']
    source = projected['source']
    full = projected['excerpt']
    offset = projected['next_offset']
    while offset is not None:
        page = r.memory.read(p['id'], source, aid=aid, offset=offset)
        full += page['content']
        offset = page['next_offset']
    assert json.loads(full)['text'] == text
    hits = r.memory.search(p['id'], 'FINAL ASSERTION', aid=aid, kind='tool')
    assert [h['source'] for h in hits] == [source]
    assert not r.memory.search(p['id'], 'FINAL ASSERTION', aid=sibling['id'], kind='tool')
    with r.store.lock:
        r.store.db.execute("DELETE FROM memory_documents WHERE project=? AND kind='tool'", (p['id'],))
    assert r.memory.search(p['id'], 'FINAL ASSERTION', aid=aid)[0]['source'] == source
    with pytest.raises(KeyError):
        r.memory.read(p['id'], source, aid=sibling['id'])
    other = r.project('Other', '')
    with pytest.raises(KeyError):
        r.memory.read(other['id'], source)
    await r.close()
    restored = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    try:
        assert restored.memory.read(p['id'], source)['total_chars'] == len(full)
        # Persisted action replay keeps the same page contract; it never reexecutes the read.
        (restored.workspace(p['id']) / 'rules.txt').unlink()
        restored.store.patch(aid, history=[round_], pending=[call])
        await restored.execute_pending(aid)
        assert restored.store.get(aid)['history'][-1]['parts'][0]['function_response']['response'] == projected
    finally:
        await restored.close()


def test_human_inspects_working_memory_without_exposing_private_provider_parts(tmp_path):
    r = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    r.closing = True
    try:
        p = r.project('Memory inspection', '')
        a = r.store.get(p['director'])
        other = r.agent(p['id'], 'Other', 'Independent mission', a['id'])
        r.store.patch(a['id'], history=[content('Human context'), {'role':'model', 'parts':[
            {'thought':True, 'text':'PRIVATE_PROVIDER_THOUGHT'},
            {'text':'Public plan', 'thought_signature':'opaque'}]}])
        source = 'working:' + a['id']
        page = r.memory.read(p['id'], source)
        assert 'Public plan' in page['content'] and 'PRIVATE_PROVIDER_THOUGHT' not in page['content']
        assert 'opaque' not in page['content']
        assert r.memory.read(p['id'], source, aid=a['id']) == page
        with pytest.raises(KeyError):
            r.memory.read(p['id'], source, aid=other['id'])
        procedures = r.workspace(p['id']) / 'notes/procedures.md'
        procedures.write_text('Use pytest -k parser on this project. Evidence job j12.')
        r.memory.ensure(p['id'], r.store.agents(p['id']))
        assert 'Evidence job j12' in procedures.read_text()
        assert 'procedures.md' in r.context(a)
    finally:
        r.store.close()


@pytest.mark.asyncio
async def test_context_waiting_is_not_a_fake_answer_and_retry_preserves_history(tmp_path):
    r = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    r.closing = True
    try:
        p = r.project('Context decision', '')
        aid = p['director']
        original = [content('Original mission and evidence')]
        r.store.patch(aid, history=original)
        result = await r.tool(aid, 'ask_human', {
            'question': 'Context capacity', 'options': [], 'blocking': True,
        }, uid())
        qid = result['question_id']
        r.store.patch(qid, kind='context')
        messages = r.store.chat_messages(p['id'])
        await r.answer(qid, 'Keep waiting')
        assert r.store.get(qid)['status'] == 'open'
        assert r.store.get(aid)['status'] == 'waiting_human'
        with pytest.raises(ValueError, match='Retry agent'):
            await r.answer(qid, 'Adjust model or context, then resume')
        assert r.store.chat_messages(p['id']) == messages
        await r.agent_action(aid, 'retry_context')
        assert r.store.get(qid)['status'] == 'answered'
        assert r.store.get(aid)['waiting_for'] is None
        assert r.store.get(aid)['history'] == original
        assert r.store.chat_messages(p['id']) == messages  # No invented human instruction.
    finally:
        r.store.close()


def test_ambient_arrivals_stay_queued_without_invalidating_measured_work(tmp_path):
    r = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    r.closing = True
    try:
        p = r.project('Busy room', '')
        aid = p['director']
        peer = r.agent(p['id'], 'Peer', 'Independent work', aid)
        r.message(p['id'], 'human', 'Continue the mission')
        r.intake(aid)
        snapshot = r.store.get(aid)['history']
        r.message(p['id'], peer['id'], 'New evidence during context preparation', delivery='inform')
        assert not r.has_interrupt(aid)
        assert r.store.get(aid)['history'] == snapshot
        assert r.store.room_delta(r.store.get(aid))['messages']
        r.intake(aid)
        assert 'New evidence during context preparation' in str(r.store.get(aid)['history'])
        r.message(p['id'], 'human', 'Important correction')
        assert r.has_conversation(aid)  # Re-measure with new input before generation.
        assert not r.has_interrupt(aid)  # Its meaning is evaluated by the agent.
    finally:
        r.store.close()
