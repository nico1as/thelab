"""A projection of explicit requests and replies, not a semantic task tracker.

Original messages remain authoritative. Only an author's/human's explicit closure
is persisted, on the root message; a linked reply is never proof of resolution.
"""

import json
import time

from .channels import can_read


def root_message(store, pid, mid, actor=None):
    message = store.get(mid, 'message')
    if message['project_id'] != pid or actor and actor != 'human' and not can_read(message['channel'], actor):
        raise ValueError('Discussion is outside this conversation')
    seen = set()
    while message.get('reply_to') and message['id'] not in seen:
        seen.add(message['id'])
        try:
            parent = store.get(message['reply_to'], 'message')
        except KeyError:
            break
        if parent['project_id'] != pid or parent['channel'] != message['channel']:
            break
        message = parent
    if message.get('purpose') == 'progress' or message['kind'] in {'update', 'job', 'event', 'question', 'answer'}:
        raise ValueError('Use the original discussion or the dedicated human question controls')
    return message


def set_state(store, pid, mid, actor, status, resolution=None):
    if status not in {'open', 'resolved'}:
        raise ValueError('Discussion state must be open or resolved')
    with store.transaction():
        root = root_message(store, pid, mid, actor)
        if actor not in {'human', root['sender']}:
            raise ValueError('Only the human or the discussion author can close or reopen it')
        if resolution and root_message(store, pid, resolution, actor)['id'] != root['id']:
            raise ValueError('Resolution must belong to this discussion')
        state = {'status': status, 'by': actor, 'at': time.time(), 'message': resolution}
        store.patch(root['id'], discussion=state)
        store.event(pid, 'discussion.updated', {'id': root['id'], 'channel': root['channel'], **state})
    return state


def listing(store, pid, channel='room', status='open', offset=0, limit=30, thread=None):
    """Page all history using explicit reply links, excluding human-facing progress.

    A target has replied if it authored a descendant of that particular request.
    Follow-up requests are evaluated separately. No delivery/read receipt counts
    as an answer; no wording/punctuation is used to infer a question or decision.
    """
    if status not in {'all', 'open', 'pending', 'resolved', 'decisions'}:
        raise ValueError('Unknown discussion filter')
    args = [pid, channel]
    clause = {
        'all': '1', 'open': "state!='resolved'", 'resolved': "state='resolved'",
        'pending': "state!='resolved' AND pending_count>0", 'decisions': 'decisions_count>0',
    }[status]
    if thread:
        root = root_message(store, pid, thread)
        if root['channel'] != channel:
            raise ValueError('Discussion belongs to another conversation')
        clause += ' AND root=?'
        args.append(root['id'])
    else:
        clause += " AND (message_count>1 OR requests_count>0 OR decisions_count>0 " \
                  "OR json_extract(r.data,'$.kind')='idea' OR json_type(r.data,'$.discussion') IS NOT NULL)"
    limit, offset = min(100, max(1, limit)), max(0, offset)
    with store.lock:
        rows = store.db.execute("""
            WITH RECURSIVE m AS MATERIALIZED (
                SELECT id,created,json_extract(data,'$.sender') sender,
                    json_extract(data,'$.reply_to') reply,
                    json_extract(data,'$.targets') targets,
                    json_extract(data,'$.delivery') delivery,
                    json_extract(data,'$.kind') kind,
                    COALESCE(json_extract(data,'$.discussion.status'),'open') state
                FROM records WHERE project=? AND kind='message'
                    AND json_extract(data,'$.channel')=?
                    AND COALESCE(json_extract(data,'$.purpose'),'conversation')!='progress'
                    AND json_extract(data,'$.progress_ref') IS NULL
                    AND COALESCE(json_extract(data,'$.kind'),'message')
                        NOT IN ('update','job','event','question','answer','memory','control')
            ), tree(root,id) AS (
                SELECT id,id FROM m WHERE reply IS NULL OR NOT EXISTS(SELECT 1 FROM m p WHERE p.id=m.reply)
                UNION SELECT tree.root,m.id FROM tree JOIN m ON m.reply=tree.id
            ), descendants(origin,id,sender) AS (
                SELECT id,id,sender FROM m
                UNION SELECT d.origin,m.id,m.sender FROM descendants d JOIN m ON m.reply=d.id
            ), pending AS (
                SELECT m.id,j.value target FROM m JOIN json_each(m.targets) j
                WHERE m.delivery='request' AND j.value!=m.sender AND NOT EXISTS(
                    SELECT 1 FROM descendants d WHERE d.origin=m.id AND d.id!=m.id AND d.sender=j.value
                )
            ), summary AS (
                SELECT t.root,MAX(m.created) updated,COUNT(*) message_count,
                    SUM(m.kind='decision') decisions_count,
                    SUM(m.delivery='request') requests_count,
                    (SELECT COUNT(*) FROM pending p JOIN tree t2 ON t2.id=p.id WHERE t2.root=t.root) pending_count,
                    (SELECT state FROM m r WHERE r.id=t.root) state
                FROM tree t JOIN m ON m.id=t.id GROUP BY t.root
            ) SELECT s.*,r.data,
                (SELECT json_group_array(json_object('message',p.id,'target',p.target))
                 FROM pending p JOIN tree t ON t.id=p.id WHERE t.root=s.root) pending,
                (SELECT json_group_array(m.id) FROM m JOIN tree t ON t.id=m.id
                 WHERE t.root=s.root AND m.kind='decision') decisions
            FROM summary s JOIN records r ON r.id=s.root
            WHERE """ + clause + " ORDER BY updated DESC,root DESC LIMIT ? OFFSET ?",
            (*args, limit + 1, offset),
        ).fetchall()
    items = []
    for row in rows[:limit]:
        item = dict(row)
        item['message'] = json.loads(item.pop('data'))
        item['pending'] = json.loads(item['pending'])
        item['decisions'] = json.loads(item['decisions'])
        items.append(item)
    return {'items': items, 'has_more': len(rows) > limit, 'offset': offset, 'channel': channel,
            'notice': 'Pending means no linked reply from a requested recipient. Replies do not prove resolution. '
                      'Close/reopen is explicit. Unlinked answers remain in the original conversation.'}
