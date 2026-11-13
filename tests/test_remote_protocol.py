"""Native wire-format fixtures, not substitute model outputs or integration tests."""

import json

import pytest

from the_lab.agent_inference import summary_chunks
from the_lab.config import Settings
from the_lab.provider_loop import decode_reply
from the_lab.remote_model import RemoteModel, normalize_reply, replay


@pytest.mark.parametrize('provider', ['openai', 'anthropic', 'anthropic_vertex'])
def test_tool_ids_native_reasoning_and_results_survive_exact_replay(provider):
    if provider == 'openai':
        items = [{'type': 'reasoning', 'id': 'rs_1', 'summary': [], 'encrypted_content': 'opaque-state'},
                 {'type': 'function_call', 'id': 'fc_1', 'call_id': 'call_1',
                  'name': 'files', 'arguments': '{"operation":"list"}'}]
        wire = {'status': 'completed', 'output': items, 'usage': {'input_tokens': 40, 'output_tokens': 10}}
    else:
        items = [{'type': 'thinking', 'thinking': 'opaque-state', 'signature': 'native-signature'},
                 {'type': 'tool_use', 'id': 'call_1', 'name': 'files', 'input': {'operation': 'list'}}]
        wire = {'stop_reason': 'tool_use', 'content': items,
                'usage': {'input_tokens': 20, 'cache_read_input_tokens': 20, 'output_tokens': 10}}
    normalized = normalize_reply(wire, provider, 'chosen-model')
    turn, diagnostic = decode_reply(normalized, 1, 4096)
    assert diagnostic['accepted'] and diagnostic['usage'] == {'input': 40, 'output': 10}
    turn['parts'].append({'_provider_state': normalized['_provider_state']})
    history = [{'role': 'user', 'parts': [{'text': 'List files.'}]}, turn,
               {'role': 'user', 'parts': [{'function_response': {
                   'name': 'files', 'id': 'call_1', 'response': {'files': ['main.py']}}}]}]
    result = replay(history, provider, 'chosen-model')
    if provider == 'openai':
        assert result[1:3] == items
        assert result[-1]['call_id'] == 'call_1'
    else:
        assert result[1]['content'] == items
        assert result[-1]['content'][0]['tool_use_id'] == 'call_1'
    assert 'main.py' in json.dumps(result)
    portable = json.dumps(list(summary_chunks(history, 5000)))
    assert 'opaque-state' not in portable and 'native-signature' not in portable
    assert 'main.py' in portable and 'files' in portable
    with pytest.raises(ValueError, match='handoff'):
        replay(history, provider, 'different-model')
    with pytest.raises(ValueError, match='Pending tools'):
        replay(history[:-1], provider, 'chosen-model')


@pytest.mark.parametrize('provider', ['openai', 'anthropic', 'anthropic_vertex'])
@pytest.mark.parametrize('wire', [None, [], 'bad', {}, {'output': [None], 'content': [None]},
    {'output': [{'type': 'message', 'content': 123}]},
    {'content': [{'type': 'text', 'text': {'wrong': 'shape'}}]}])
def test_malformed_native_responses_follow_bounded_failure_without_crashing(provider, wire):
    _, diagnostic = decode_reply(normalize_reply(wire, provider, 'model'), 1, 1024)
    assert not diagnostic['accepted']
    assert diagnostic['retryable']


def test_partial_and_invalid_tool_batches_are_never_accepted():
    wire = {'status': 'incomplete', 'incomplete_details': {'reason': 'max_output_tokens'},
            'output': [{'type': 'function_call', 'call_id': 'call_1', 'name': 'files',
                        'arguments': '{"operation":"list"}'}]}
    _, diagnostic = decode_reply(normalize_reply(wire, 'openai', 'model'), 1, 1024)
    assert not diagnostic['accepted'] and diagnostic['failure_kind'] == 'output_limit'
    wire['status'] = 'completed'
    wire['output'].append({'type': 'function_call', 'call_id': 'call_2', 'name': 'command',
                           'arguments': 'PRIVATE INVALID VALUE'})
    _, diagnostic = decode_reply(normalize_reply(wire, 'openai', 'model'), 1, 1024)
    assert not diagnostic['accepted'] and diagnostic['failure_kind'] == 'invalid_tool_call'
    assert 'PRIVATE INVALID VALUE' not in json.dumps(diagnostic)


@pytest.mark.parametrize('provider', ['openai', 'anthropic'])
def test_requests_keep_execution_in_the_controller_and_use_native_api_schema(provider):
    model = RemoteModel(Settings(_env_file=None, provider=provider,
                        model='gpt-5.4-mini' if provider == 'openai' else 'claude-sonnet-5-5',
                        thinking_level='high'))
    body = model.request_body(model.messages([{'role': 'user', 'parts': [{'text': 'Inspect files.'}]}],
                                             'project state'), tools=True)
    assert body['tools'] and 'search_web' not in json.dumps(body['tools'])
    assert 'project state' in json.dumps(body)
    if provider == 'openai':
        assert body['store'] is False
        assert body['include'] == ['reasoning.encrypted_content']
        assert body['reasoning'] == {'effort': 'high'}
    else:
        assert body['thinking'] == {'type': 'adaptive'}
        assert body['output_config'] == {'effort': 'high'}
        assert all('input_schema' in tool for tool in body['tools'])
