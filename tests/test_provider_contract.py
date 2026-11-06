"""Provider protocol validation; these fixtures do not simulate model execution."""
import json

import pytest
from google.genai import types
from pydantic import ValidationError

from the_lab.communication import (
    Communication,
    action_tools,
    validate_communication,
    validate_tool_arguments,
    validation_issues,
)
from the_lab.local_model import decode_reply, local_tools
from the_lab.model import TOOLS, recovery_contents, response_status


def native(name, **args):
    return [{'function_call': {'name': name, 'args': args}}]


def test_action_can_work_silently_or_publish_explicit_progress():
    for metadata in [{}, {'communication': {'channel': 'room'}},
                     {'communication': {'channel': 'private-agent', 'natural_speech': 'Checking.'}}]:
        parts = native('command', command='python -m pytest', **metadata)
        validate_tool_arguments(parts, TOOLS)
        validate_communication(parts)
    assert Communication.model_validate({'channel': 'room'}).model_dump() == {
        'channel': 'room', 'natural_speech': '', 'strategy': '', 'share': []}


@pytest.mark.parametrize('metadata', [None, {}, {'natural_speech': 'Private answer'},
                                      {'channel': ''}, {'channel': ' '}, {'channel': 3}])
def test_optional_metadata_never_falls_back_from_invalid_explicit_routing(metadata):
    with pytest.raises(ValidationError):
        validate_communication(native('files', operation='list', communication=metadata))


def test_legacy_signed_action_metadata_is_accepted_without_rewriting():
    parts = native('files', operation='read', path='main.py', communication={
        'channel': 'room', 'natural_speech': 'Opening the implementation.',
        'strategy': 'Check the failing branch.', 'share': [{'text': 'The failure is reproducible.', 'notify': []}]})
    before = json.dumps(parts)
    validate_communication(parts)
    assert json.dumps(parts) == before
    for schema in action_tools(TOOLS):
        if 'communication' in schema['parameters_json_schema']['properties']:
            assert 'strategy' not in schema['parameters_json_schema']['properties']['communication']['properties']
    assert all('strategy' not in t['function']['parameters']['properties'].get('communication', {}).get('properties', {})
               for t in local_tools())


@pytest.mark.parametrize(('parts', 'issue'), [
    (native('command', purpose='PRIVATE VALUE'), {'tool': 'command', 'field': 'command', 'error': 'missing'}),
    (native('files', operation='PRIVATE VALUE'), {'tool': 'files', 'field': 'operation', 'error': 'invalid_value'}),
    (native('chat', text='PRIVATE VALUE', notify='PRIVATE RECIPIENT'),
     {'tool': 'chat', 'field': 'notify', 'error': 'invalid_type'}),
    (native('edit_file', path='PRIVATE PATH', edits=[{'old': 'PRIVATE SOURCE'}]),
     {'tool': 'edit_file', 'field': 'edits[].new', 'error': 'missing'}),
    (native('PRIVATE TOOL'), {'tool': '<unknown>', 'field': 'name', 'error': 'unknown_tool'}),
])
def test_argument_corrections_identify_the_field_without_values(parts, issue):
    with pytest.raises(ValueError) as rejected:
        validate_tool_arguments(parts, TOOLS)
    assert validation_issues(rejected.value) == [issue]
    repair = json.dumps(recovery_contents([], validation_issues(rejected.value)))
    assert 'PRIVATE' not in repair
    assert issue['field'] in repair


def test_local_provider_reports_precise_missing_field_and_discards_whole_invalid_batch():
    reply = {'choices': [{'finish_reason': 'tool_calls', 'message': {
        'content': 'A proposed action, not a completed result.',
        'tool_calls': [
            {'id': 'ok', 'function': {'name': 'files', 'arguments': '{"operation":"list"}'}},
            {'id': 'bad', 'function': {'name': 'command', 'arguments': '{"purpose":"PRIVATE VALUE"}'}},
        ]}}]}
    _, diagnostic = decode_reply(reply, 1, 4096)
    assert not diagnostic['accepted']
    assert diagnostic['failure_kind'] == 'invalid_tool_call'
    assert diagnostic['validation_issues'] == [{'tool': 'command', 'field': 'command', 'error': 'missing'}]
    assert 'PRIVATE' not in json.dumps(diagnostic)


def test_local_provider_malformed_arguments_do_not_leak_json_content():
    reply = {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [
        {'id': 'bad', 'function': {'name': 'command', 'arguments': 'PRIVATE malformed {'}},
    ]}}]}
    _, diagnostic = decode_reply(reply, 1, 4096)
    assert diagnostic['validation_issues'] == [{'tool': 'command', 'field': 'arguments', 'error': 'invalid_json'}]
    assert 'PRIVATE' not in json.dumps(diagnostic)


def test_tool_response_is_recoverable_invalid_summary_not_a_provider_refusal():
    native_reply = types.GenerateContentResponse.model_validate({'candidates': [{
        'finish_reason': 'STOP', 'content': {'parts': [
            {'text': 'Proposed summary'},
            {'function_call': {'name': 'files', 'args': {'operation': 'list'}}},
        ]}}]})
    gemini = response_status(native_reply, 1, 2048, text_only=True)
    _, local = decode_reply({'choices': [{'finish_reason': 'tool_calls', 'message': {
        'content': 'Proposed summary', 'tool_calls': [
            {'id': 'call', 'function': {'name': 'files', 'arguments': '{"operation":"list"}'}},
        ]}}]}, 1, 2048, text_only=True)
    for diagnostic in (gemini, local):
        assert not diagnostic['accepted'] and diagnostic['retryable']
        assert diagnostic['failure_kind'] == 'invalid_summary'
    refusal = response_status(types.GenerateContentResponse.model_validate({
        'candidates': [{'finish_reason': 'SAFETY'}]}), 1, 2048, text_only=True)
    assert not refusal['accepted'] and not refusal['retryable']
