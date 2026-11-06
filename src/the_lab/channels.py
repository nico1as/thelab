"""Stable conversation tags, shared by routing and memory access controls.

Existing human/agent chats keep the agent ID as their tag. Agent/agent chats
use a canonical pair of IDs. The human operator can inspect all conversations.
"""


def participants(channel):
    if channel == 'room':
        return []
    if channel.startswith('dm:'):
        ids = channel.split(':')[1:]
        if len(ids) != 2 or not all(ids) or ids != sorted(set(ids)) or 'human' in ids:
            raise ValueError('Invalid private conversation tag')
        return ids
    return ['human', channel]


def pair_channel(first, second):
    if first == second or 'human' in {first, second}:
        raise ValueError('An agent conversation needs two different agents')
    return 'dm:' + ':'.join(sorted([first, second]))


def can_read(channel, agent):
    return channel == 'room' or agent in participants(channel)


def access_sql(column, agent):
    # Agent IDs are generated hex identifiers. Delimited matching avoids prefix collisions.
    return (f"({column} IN ('room',?) OR {column} GLOB ? OR {column} GLOB ?)",
            [agent, f'dm:{agent}:*', f'dm:*:{agent}'])
