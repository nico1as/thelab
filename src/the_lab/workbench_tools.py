"""Small tool adapters; the agent's model and mission remain owned by Runtime."""

import asyncio

from .assets import history_parts

NAMES = {'attachment', 'host_command', 'publish_entrypoint'}


async def execute(runtime, aid, name, args, key):
    agent = runtime.store.get(aid, 'agent')
    pid = agent['project_id']
    if name == 'attachment':
        operation = args['operation']
        if operation == 'list':
            return {'items': runtime.assets.listing(pid)}
        if operation == 'publish':
            item = await runtime.assets.publish(pid, aid, args['path'], key)
            caption = args.get('caption')
            if caption:
                runtime.message(pid, aid, caption, channel=args.get('channel') or agent.get('reply_channel', 'room'),
                                attachments=[item['id']])
            return item
        if operation == 'read':
            item = runtime.assets.get(pid, args['id'])
            additions = history_parts(runtime, [{'project_id': pid, 'attachments': [item['id']]}],
                                      runtime.agent_settings(aid))
            # Runtime appends these after the complete function-response round,
            # so Gemini never sees a user media part between call and response.
            runtime.store.patch(aid, pending_media=agent.get('pending_media', []) + additions)
            return {**item, 'notice': 'Content or an explicit capability limitation is appended after this tool round.'}
        raise ValueError('Unknown attachment operation')
    if name == 'publish_entrypoint':
        return runtime.workbench.entrypoint(pid, actor=aid, **args)
    if name == 'host_command':
        if args['operation'] == 'request':
            approval = await runtime.workbench.request_host(aid, args['command'], args.get('cwd', '.'),
                                                             request_id=key, label=args.get('reason', ''))
            return {**approval, 'next': 'Continue independent work, or wait_for(approvals=[id], reason=...). The human decision wakes you without polling.'}
        if args['operation'] == 'inspect':
            item = runtime.workbench.get(pid, args['id'], 'workbench_approval')
            if item['agent_id'] != aid:
                raise ValueError('Inspect only your own host command approvals')
            if item.get('run_id'):
                run = await runtime.workbench.sync(runtime.workbench.get(pid, item['run_id']))
                output = await asyncio.to_thread(runtime.workbench.output, pid, run['id'], args.get('output_offset', 0))
                return {**item, 'run': run, 'output_page': output}
            return item
        raise ValueError('Unknown host command operation')
    raise ValueError('Unknown workbench tool')


async def inspect_run(runtime, aid, args):
    """Read a human terminal only after its ID was shared in an accessible message."""
    import json
    import time

    from .channels import can_read
    agent = runtime.store.get(aid, 'agent', metadata_only=True)
    pid = agent['project_id']
    run = runtime.workbench.get(pid, args['id'])
    allowed = run.get('actor') == aid
    if not allowed:
        with runtime.store.lock:
            rows = runtime.store.db.execute(
                "SELECT data FROM records WHERE project=? AND kind='message' "
                "AND json_extract(data,'$.sender')='human' AND instr(json_extract(data,'$.text'),?)>0",
                (pid, run['id']),
            ).fetchall()
        allowed = any(can_read(json.loads(row[0]).get('channel', 'room'), aid) for row in rows)
    if not allowed:
        raise ValueError('This operator terminal has not been shared with you. Ask the human to share its run ID in your conversation.')
    if args['operation'] not in {'inspect', 'wait'}:
        raise ValueError('Workbench terminals are controlled by the human. Request a new exact host command instead.')
    deadline = time.monotonic() + args['wait_seconds'] if args.get('wait_seconds') else None
    while True:
        state = await runtime.workbench.sync(run)
        if (args['operation'] != 'wait' or state['status'] not in {'starting', 'running'}
                or runtime.has_conversation(aid) or deadline is not None and time.monotonic() >= deadline):
            break
        await asyncio.sleep(.5)
    output = await asyncio.to_thread(runtime.workbench.backend(run).output, pid, run['id'],
                                    args.get('output_offset', -16000), 16000)
    return {**state, 'output': output.pop('text'), 'output_page': output,
            'notice': 'Real workbench output. Follow next_offset for more; exit zero alone does not prove correctness.'}
