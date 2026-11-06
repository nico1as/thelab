"""Human project replay from recorded relationships, not reconstructed reasoning."""

import base64
import json

EVENT_TYPES = {'file.changed': 'file', 'agent.inference_changed': 'model_change',
               'agent.inference_requested': 'model_change', 'agent.inference_failed': 'model_change',
               'budget.updated': 'budget'}

KINDS = ('message', 'agent', 'call', 'job', 'question', 'asset', 'workbench_run', 'workbench_approval', 'workbench_entrypoint')


def links(kind, value):
    target = value['id'] if value['id'].startswith('event:') else 'record:' + value['id']
    edges = []

    def add(source, relation, prefix='record:'):
        if source and source not in {'human', 'system'}:
            edges.append({'source': prefix + str(source), 'target': target, 'relation': relation, 'recorded': True})

    if kind == 'agent':
        add(value.get('parent'), 'spawned')
    elif kind == 'message':
        add(value.get('sender'), 'said')
        add(value.get('reply_to'), 'reply')
        add(value.get('action_call'), 'action update')
        for ident in value.get('attachments', []):
            add(ident if isinstance(ident, str) else ident['id'], 'attached')
    else:
        add(value.get('agent_id') or value.get('author'), 'performed')
    for ident in value.get('source_message_ids', []):
        add(ident, 'in context')
    add(value.get('source_call'), 'produced')
    add(value.get('approval_id'), 'approved execution')
    if kind == 'call':
        result = value.get('result') or {}
        if isinstance(result, dict):
            ident = result.get('job_id') or (result.get('id') if value.get('name') in {'command', 'job'} else None)
            if ident:
                edges.append({'source': target, 'target': 'record:' + ident,
                              'relation': 'job', 'recorded': True})
    return edges


def node(kind, value):
    label = (value.get('text') or value.get('label') or value.get('command') or value.get('name')
             or value.get('question') or value.get('summary') or value.get('path') or value.get('event_kind') or kind)
    return {'id': value['id'] if value['id'].startswith('event:') else 'record:' + value['id'], 'kind': kind, 'created': value['created'],
            'actor': value.get('sender') or value.get('agent_id') or value.get('author') or value.get('actor') or value.get('parent'),
            'label': str(label)[:240], 'status': value.get('status'),
            'channel': value.get('channel'), 'source': {'type': kind, 'id': value['id']},
            'detail': {k: value[k] for k in ('exit_code', 'path', 'mime_type', 'size', 'immutable', 'parent', 'targets') if k in value}}


def page(store, pid, before=None, agent=None, kind=None, limit=100):
    store.get(pid, 'project')
    if kind and kind not in {*KINDS, *EVENT_TYPES.values()}:
        raise ValueError('Unknown history type')
    args = [pid, *KINDS, pid, *EVENT_TYPES]
    cases = ' '.join("WHEN '" + event + "' THEN '" + label + "'" for event, label in EVENT_TYPES.items())
    union = ("SELECT kind,data,created,id FROM records WHERE project=? AND kind IN ("
             + ','.join('?' for _ in KINDS) + ") UNION ALL SELECT CASE kind " + cases
             + " END AS kind,json_set(data,'$.id','event:'||seq,'$.created',created,'$.event_kind',kind) "
             "AS data,created,'event:'||seq AS id FROM events WHERE project=? AND kind IN ("
             + ','.join('?' for _ in EVENT_TYPES) + ')')
    query = '1=1'
    if kind:
        query += ' AND kind=?'
        args.append(kind)
    if agent:
        query += " AND (json_extract(data,'$.agent_id')=? OR json_extract(data,'$.sender')=? OR json_extract(data,'$.author')=? OR id=?)"
        args += [agent] * 4
    if before:
        try:
            created, ident = json.loads(base64.urlsafe_b64decode(before.encode()))
            created = float(created)
        except (ValueError, TypeError):
            raise ValueError('Invalid history cursor') from None
        query += ' AND (created,id)<(?,?)'
        args += [created, ident]
    limit = min(200, max(1, limit))
    # histories/baselines are in agent_payloads; omit large tool bodies/results
    # from list rows while preserving the exact records for the detail endpoint.
    with store.lock:
        rows = store.db.execute(
            "SELECT kind,json_remove(data,'$.history','$.baseline','$.pending','$.args.content',"
            "'$.args.edits','$.result.output','$.result.content','$.changes') AS data "
            'FROM (' + union + ') WHERE ' + query + ' ORDER BY created DESC,id DESC LIMIT ?', (*args, limit + 1)
        ).fetchall()
    selected = [(r['kind'], json.loads(r['data'])) for r in rows[:limit]]
    nodes = [node(k, v) for k, v in selected]
    edges = [edge for k, v in selected for edge in links(k, v)]
    cursor = None
    if len(rows) > limit and selected:
        last = selected[-1][1]
        cursor = base64.urlsafe_b64encode(json.dumps([last['created'], last['id']]).encode()).decode()
    return {'nodes': nodes, 'edges': edges, 'next_before': cursor,
            'notice': 'Recorded links only. “In context” means available information, not proof of causality. Older records may lack links or file snapshots.'}


def detail(store, pid, ident):
    if ident.startswith('event:'):
        try:
            seq = int(ident.removeprefix('event:'))
        except ValueError:
            raise ValueError('Invalid event reference') from None
        with store.lock:
            row = store.db.execute('SELECT kind,data,created FROM events WHERE project=? AND seq=?', (pid, seq)).fetchone()
        if not row or row['kind'] not in EVENT_TYPES:
            raise KeyError(ident)
        value = {**json.loads(row['data']), 'id': ident, 'created': row['created'], 'event_kind': row['kind']}
        kind = EVENT_TYPES[row['kind']]
        return {**node(kind, value), 'detail': value, 'edges': links(kind, value)}
    if not ident.startswith('record:'):
        raise ValueError('Unknown history source')
    ident = ident.removeprefix('record:')
    with store.lock:
        row = store.db.execute('SELECT kind,data FROM records WHERE project=? AND id=?', (pid, ident)).fetchone()
    if not row or row['kind'] not in KINDS:
        raise KeyError(ident)
    kind, value = row['kind'], json.loads(row['data'])
    # Agent history contains provider signatures/internal working context, not
    # public explanations. Replay exposes observed work and public speech only.
    value = {k: v for k, v in value.items() if k not in {'history', 'baseline', 'pending'}}
    return {**node(kind, value), 'detail': value, 'edges': links(kind, value)}


def install_history(app, runtime):
    import asyncio

    @app.get('/api/projects/{pid}/history')
    async def history(pid: str, before: str | None = None, agent: str | None = None,
                      kind: str | None = None, limit: int = 100):
        return await asyncio.to_thread(page, runtime.store, pid, before, agent, kind, limit)

    @app.get('/api/projects/{pid}/history/{ident}')
    async def history_detail(pid: str, ident: str):
        return await asyncio.to_thread(detail, runtime.store, pid, ident)
