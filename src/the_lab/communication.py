"""Public communication carried by native action calls, not a second model loop."""
from copy import deepcopy

from pydantic import BaseModel, ConfigDict, Field, StrictStr, ValidationError, field_validator


class SharedMessage(BaseModel):
    model_config = ConfigDict(extra='forbid')
    text: StrictStr = Field(min_length=1)
    notify: list[StrictStr]
    reply_to: StrictStr = ''

    @field_validator('text')
    @classmethod
    def nonempty_message(cls, value):
        if not value.strip():
            raise ValueError('A shared message cannot be blank')
        return value


class Communication(BaseModel):
    model_config = ConfigDict(extra='forbid')
    channel: StrictStr = Field(min_length=1, description=(
        'Stable chat tag: room for shared project work, your agent ID for your private chat '
        'with the human, or a dm:ID:ID tag from your conversation list for a private colleague chat. '
        'Choose per action; a private exchange does not move your whole mission. '
        'Never move private content to the room.'
    ))
    natural_speech: StrictStr = ''
    # Read old signed tool calls without requiring new calls to produce them.
    strategy: StrictStr = ''
    share: list[SharedMessage] = Field(default_factory=list)

    @field_validator('channel')
    @classmethod
    def explicit_channel(cls, value):
        if not value.strip():
            raise ValueError('channel must name an explicit conversation')
        return value

    @field_validator('strategy')
    @classmethod
    def substantive_intention(cls, value):
        if value and not value.strip():
            raise ValueError('strategy must contain a brief public intention')
        return value


CONVERSATION_TOOLS = {'chat', 'ask_human', 'yield_work'}


class ToolArgumentsError(ValueError):
    """A correction containing schema identifiers, never argument values."""

    def __init__(self, tool, field, error):
        self.issues = [{'tool': tool, 'field': field, 'error': error}]
        detail = 'missing required arguments' if error == 'missing' else error
        super().__init__(f'{tool}.{field}: {detail}')


def validation_issues(error):
    """Field locations and error types only; never copy private argument values."""
    if isinstance(error, ToolArgumentsError):
        return error.issues
    if isinstance(error, ValidationError):
        tool = getattr(error, 'tool_name', None)
        return [{**({'tool': tool} if tool else {}),
                 'field': '.'.join(map(str, e['loc'])), 'error': e['type']}
                for e in error.errors(include_input=False, include_url=False)]
    return [{'error': type(error).__name__}]


def action_tools(tools):
    """Optional progress is presentation metadata, not a prerequisite for work."""
    schema = {
        'type': 'object',
        'description': 'Optional progress before this action. Use chat for team discussion.',
        'properties': {
            'channel': {'type': 'string', 'minLength': 1,
                        'description': 'Explicit conversation tag from conversation.available.'},
            'natural_speech': {'type': 'string'},
        },
        'required': ['channel'],
    }
    result = deepcopy(tools)
    for tool in result:
        if tool['name'] not in CONVERSATION_TOOLS:
            params = tool['parameters_json_schema']
            params['properties']['communication'] = deepcopy(schema)
    return result


def validate_communication(parts):
    """Validate the entire proposed response before any messages or tools run."""
    for part in parts:
        call = part.get('function_call')
        if call and call['name'] not in CONVERSATION_TOOLS and 'communication' in call.get('args', {}):
            try:
                Communication.model_validate(call['args']['communication'])
            except ValidationError as exc:
                exc.tool_name = call['name']
                raise


def validate_tool_arguments(parts, tools):
    """Validate native arguments for both providers before accepting a response."""
    specs = {t['name']: t['parameters_json_schema'] for t in tools}
    kinds = {'string': str, 'integer': int, 'number': (int, float),
             'boolean': bool, 'array': list, 'object': dict}

    def check(value, schema, tool, path):
        kind = schema.get('type')
        if kind in kinds and (not isinstance(value, kinds[kind]) or
                             kind in {'integer', 'number'} and isinstance(value, bool)):
            raise ToolArgumentsError(tool, path, 'invalid_type')
        if 'enum' in schema and value not in schema['enum']:
            raise ToolArgumentsError(tool, path, 'invalid_value')
        if kind == 'object':
            for key in schema.get('required', []):
                if key not in value:
                    raise ToolArgumentsError(tool, f'{path}.{key}' if path else key, 'missing')
            for key, rule in schema.get('properties', {}).items():
                if key in value:
                    check(value[key], rule, tool, f'{path}.{key}' if path else key)
        elif kind == 'array':
            for item in value:
                check(item, schema.get('items', {}), tool, path + '[]')

    for part in parts:
        call = part.get('function_call')
        if call:
            if call.get('name') not in specs:
                raise ToolArgumentsError('<unknown>', 'name', 'unknown_tool')
            check(call.get('args'), specs[call['name']], call['name'], '')
            if call['name'] == 'edit_file':
                args = call['args']
                if 'edits' in args:
                    if not args['edits'] or 'old' in args or 'new' in args:
                        raise ToolArgumentsError('edit_file', 'edits', 'use_nonempty_edits_or_old_new')
                elif 'old' not in args or 'new' not in args:
                    raise ToolArgumentsError('edit_file', 'edits', 'supply_edits_or_old_new')
