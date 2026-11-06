"""Real coordination state, filesystem observations and opt-in container checks."""

import asyncio
import json
import os
import shlex
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from the_lab.api import create_app
from the_lab.config import Settings
from the_lab.runtime import Runtime
from the_lab.store import Store, uid


@pytest.fixture
def team(tmp_path):
    r = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    r.closing = True
    p = r.project('Shared resources', '')
    a = r.agent(p['id'], 'Collector', 'Find the data', p['director'])
    b = r.agent(p['id'], 'Builder', 'Build', p['director'])
    yield r, p, a, b
    r.store.close()


def test_simultaneous_claims_have_one_winner_and_survive_restart(team):
    r, p, a, b = team
    def claim(actor):
        return r.resources.update(p['id'], actor, 'claim', 'data', note='Download shared data', source='dataset:v1')
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(claim, (a['id'], b['id'])))
    assert sorted(result['acquired'] for result in results) == [False, True]
    winner = next(result['resource']['active_claim']['owner'] for result in results if result['acquired'])
    loser = b['id'] if winner == a['id'] else a['id']
    for path, source in (('/project/data/train.csv', ''), ('other-data', 'dataset:v1')):
        result = r.resources.update(p['id'], loser, 'claim', path, source=source, note='Check reuse')
        assert not result['acquired'] and result['conflicts'][0]['active_claim']['owner'] == winner
    restored = Runtime(r.s)
    try:
        assert restored.resources.summary(p['id'])['entries'][0]['claim']['owner'] == winner
    finally:
        restored.store.close()
    root = r.workspace(p['id'])
    (root/'data').mkdir()
    (root/'data'/'actual.txt').write_text('Peers still share the filesystem')
    assert r.resources.inspect(p['id'])['items'][0]['observed']['type'] == 'directory'
    with pytest.raises(ValueError, match='owner'):
        r.resources.update(p['id'], loser, 'release', 'data')
    record = r.resources.records(p['id'])[0]
    r.resources.update(p['id'], 'human', 'release', 'data', revision=record['revision'])
    with pytest.raises(ValueError, match='changed'):
        r.resources.update(p['id'], 'human', 'claim', 'data', note='A stale UI draft', revision=record['revision'])
    assert r.resources.update(p['id'], loser, 'claim', 'data', note='Agreed handoff')['acquired']


@pytest.mark.asyncio
async def test_publication_presence_owner_lifecycle_context_and_scope(team):
    r, p, a, b = team
    with pytest.raises(ValueError, match='missing'):
        r.resources.update(p['id'], a['id'], 'publish', 'data.csv')
    (r.workspace(p['id'])/'data.csv').write_text('x,y\n1,2\n')
    published = r.resources.update(p['id'], a['id'], 'publish', 'data.csv', note='Check schema before use', source='dataset:v1')
    assert published['resource']['status'] == 'published'
    assert r.resources.update(p['id'], b['id'], 'claim', 'other.csv', note='Consider same input', source='dataset:v1')['same_source'][0]['path'] == 'data.csv'
    assert 'other.csv' in r.context(r.store.get(a['id']))
    await r.finish(b['id'], 'idle', 'Done', '')
    assert not r.resources.current_claim(r.resources.records(p['id'])[-1])
    r.resources.update(p['id'], b['id'], 'claim', 'partial', note='Doing work')
    r.update_agent(b['id'], status='failed')
    assert r.resources.update(p['id'], a['id'], 'claim', 'partial', note='Recovering it')['acquired']
    (r.workspace(p['id'])/'data.csv').unlink()
    assert next(x for x in r.resources.inspect(p['id'])['items'] if x['path']=='data.csv')['status']=='missing'
    for path in ('../outside', '/etc', '.thelab/home', '.git/config'):
        with pytest.raises(ValueError):
            r.resources.update(p['id'], a['id'], 'claim', path, note='Invalid scope')
    other = r.project('Other', '')
    with pytest.raises(ValueError, match='another project'):
        r.resources.update(other['id'], a['id'], 'claim', 'data', note='Wrong project')
    outside = r.root/'outside'
    outside.mkdir()
    (r.workspace(p['id'])/'escape').symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError):
        r.resources.update(p['id'], a['id'], 'claim', 'escape', note='Outside')


@pytest.mark.asyncio
async def test_resource_paging_api_and_invalid_command_binding_are_non_destructive(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    r = app.state.runtime
    r.closing = True
    p = r.project('API', '')
    try:
        for i in range(36):
            r.resources.update(p['id'], p['director'], 'claim', f'dataset-{i}', note='Plan')
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1') as c:
            page = (await c.get(f'/api/projects/{p["id"]}/resources')).json()
            assert page['has_more'] and len(page['items']) == 30 and page['total'] == 36
            tail = (await c.get(f'/api/projects/{p["id"]}/resources?offset=30')).json()
            assert not tail['has_more'] and len(tail['items']) == 6
            assert page['environments'][0]['not_created']
            result = await c.post(f'/api/projects/{p["id"]}/resources', json={'operation':'claim','path':'dataset-0','note':'Human work'})
            assert not result.json()['acquired']
        before = r.resources.records(p['id'])
        with pytest.raises(ValueError, match='Claim the resource'):
            await r.tool(p['director'], 'command', {'command':'true', 'resource_paths':['dataset-0','not-claimed']}, uid())
        assert r.resources.records(p['id']) == before
        assert not r.store.list('job', p['id'])  # No phantom job, no partially linked claims.
    finally:
        r.store.close()


container = pytest.mark.skipif(os.getenv('LAB_CONTAINER_TESTS') != '1', reason='Real container opt-in')


@container
@pytest.mark.integration
@pytest.mark.asyncio
async def test_real_job_failure_releases_claim_without_publishing_partial_download(tmp_path):
    r = Runtime(Settings(data_dir=tmp_path, command_wait_seconds=0))
    r.closing = True
    p = r.project('Real resource lifecycle', '')
    a = r.agent(p['id'], 'Collector', 'Get input', p['director'])
    try:
        r.resources.update(p['id'], a['id'], 'claim', 'data.csv', note='Create data')
        job = await r.tool(a['id'], 'command', {'command':'printf partial > data.csv; sleep 1; exit 8',
                           'resource_paths':['data.csv']}, uid())
        conflict = r.resources.update(p['id'], p['director'], 'claim', 'data.csv', note='Other download')
        assert not conflict['acquired'] and conflict['conflicts'][0]['active_claim']['job_id'] == job['job_id']
        with pytest.raises(ValueError, match='still active'):
            r.resources.update(p['id'], 'human', 'release', 'data.csv')
        final = await r.tool(a['id'], 'job', {'operation':'wait','id':job['job_id']}, uid())
        assert final['exit_code'] == 8
        data = r.resources.inspect(p['id'])
        assert data['items'][0]['status'] == 'unverified' and not data['items'][0]['active_claim']
        assert (r.workspace(p['id'])/'data.csv').read_text() == 'partial'
        assert r.resources.update(p['id'], p['director'], 'claim', 'data.csv', note='Repair incomplete data')['acquired']
        packages = r.resources.packages(p['id'])
        assert any(x['name']=='pip' for x in packages['packages'])
        assert packages['includes_system_site_packages'] and 'Inherited' in packages['notice']
        reopened = Store(r.root/'control.sqlite')
        try:
            assert reopened.get(job['job_id'])['resource_paths'] == ['data.csv']
        finally:
            reopened.close()
    finally:
        await r.sandbox.remove(p['id'])
        r.store.close()


@container
@pytest.mark.integration
@pytest.mark.asyncio
async def test_real_environment_changes_serialize_and_preserve_shell_arguments(tmp_path):
    r = Runtime(Settings(data_dir=tmp_path, command_wait_seconds=0))
    r.closing = True
    p = r.project('Install lock', '')
    peer = r.agent(p['id'], 'Installer', 'Install', p['director'])
    try:
        # Independent commands really enter the same container. Their critical sections must not overlap.
        jobs = []
        for aid, label in ((p['director'],'one'), (peer['id'],'two')):
            code = f'import time; f=open("intervals.log","a",buffering=1); f.write("{label}:start\\n"); time.sleep(.5); f.write("{label}:end\\n")'
            jobs.append(await r.tool(aid, 'command', {'command':'python -c '+shlex.quote(code), 'environment_change':True}, uid()))
        results = await asyncio.gather(*(r.tool(p['director'],'job',{'operation':'wait','id':j['job_id']},uid()) for j in jobs))
        assert all(j['exit_code']==0 for j in results)
        lines = (r.workspace(p['id'])/'intervals.log').read_text().splitlines()
        assert lines in (['one:start','one:end','two:start','two:end'], ['two:start','two:end','one:start','one:end'])
        literal = "space ' quote $HOME `touch should-not-exist`"
        command = 'python -c ' + shlex.quote('import pathlib,sys; pathlib.Path("literal.txt").write_text(sys.argv[1])') + ' ' + shlex.quote(literal)
        job = await r.tool(p['director'], 'command', {'command':command, 'environment_change':True}, uid())
        assert (await r.tool(p['director'],'job',{'operation':'wait','id':job['job_id']},uid()))['exit_code']==0
        assert (r.workspace(p['id'])/'literal.txt').read_text() == literal
        assert not (r.workspace(p['id'])/'should-not-exist').exists()
        print(json.dumps({'real_serialized_commands':len(jobs), 'argument_integrity':True}))
    finally:
        await r.sandbox.remove(p['id'])
        r.store.close()
