import json
import os

import pytest

from the_lab.config import Settings
from the_lab.resources import Resources
from the_lab.store import Store
from the_lab.workspace_storage import check_shared_projects, copy_unique, migrate_files, publish_tree


def layout(tmp_path):
    source, target = tmp_path / 'volume/projects/p', tmp_path / 'host/p'
    environment, receipt = tmp_path / 'volume/runtime/p/environment', tmp_path / 'receipts/p.json'
    (source / '.thelab/venv').mkdir(parents=True)
    (source / 'main.py').write_text('original\n')
    (source / '.thelab/venv/pyvenv.cfg').write_text('include-system-site-packages = true\n')
    (source / 'link.py').symlink_to('main.py')
    target.parent.mkdir()
    return source, target, environment, receipt


def test_migration_preserves_originals_and_does_not_overwrite_later_host_edits(tmp_path):
    source, target, environment, receipt = layout(tmp_path)
    migrate_files(source, target, environment, receipt)
    assert (target / 'main.py').read_text() == 'original\n'
    assert (target / 'link.py').is_symlink()
    assert not (target / '.thelab').exists()
    assert (environment / 'venv/pyvenv.cfg').is_file()
    assert (source / '.thelab/venv/pyvenv.cfg').is_file()
    (target / 'main.py').write_text('edited on host\n')
    migrate_files(source, target, environment, receipt)
    assert (target / 'main.py').read_text() == 'edited on host\n'
    assert (source / 'main.py').read_text() == 'original\n'


def test_existing_destination_is_never_merged_or_overwritten(tmp_path):
    source, target, environment, receipt = layout(tmp_path)
    target.mkdir()
    (target / 'main.py').write_text('my local changes')
    with pytest.raises(ValueError, match='already exists'):
        migrate_files(source, target, environment, receipt)
    assert (target / 'main.py').read_text() == 'my local changes'
    assert not receipt.exists()


@pytest.mark.parametrize('published', [True, False])
def test_restart_after_copy_or_rename_finishes_without_recopy(tmp_path, published):
    source, target, environment, receipt = layout(tmp_path)
    stage = target.parent / '.thelab-migrate-test'
    publish_tree(source, stage, exclude_internal=True)
    publish_tree(source / '.thelab', environment)
    receipt.parent.mkdir()
    receipt.write_text(json.dumps({'destination': str(target), 'stage': stage.name, 'phase': 'prepared'}))
    if published:
        stage.rename(target)
        (target / 'main.py').write_text('host change after publication')
    migrate_files(source, target, environment, receipt)
    assert json.loads(receipt.read_text())['phase'] == 'done'
    assert not stage.exists()
    assert (target / 'main.py').read_text() == ('host change after publication' if published else 'original\n')


def test_copy_refuses_colliding_filename(tmp_path):
    source, target = tmp_path / 'source', tmp_path / 'target'
    source.write_text('source')
    target.write_text('existing')
    with pytest.raises(FileExistsError):
        copy_unique(source, target)
    assert target.read_text() == 'existing'


def test_special_files_fail_without_hanging_or_publishing_partial_workspace(tmp_path):
    source, target, environment, receipt = layout(tmp_path)
    os.mkfifo(source / 'pipe')
    with pytest.raises(ValueError, match='special file'):
        migrate_files(source, target, environment, receipt)
    assert not target.exists()
    assert not list(target.parent.iterdir())
    assert (source / 'main.py').is_file()


def test_missing_shared_project_blocks_startup_and_private_packages_remain_visible(tmp_path):
    store = Store(tmp_path / 'control.sqlite')
    pid = '0123456789abcdef'
    store.put('project', pid, {'name': 'Host files'}, key=pid)
    settings = Settings(_env_file=None, data_dir=tmp_path, shared_projects=True)
    try:
        with pytest.raises(ValueError, match='migrate-projects'):
            check_shared_projects(settings)
        (tmp_path / 'projects' / pid).mkdir(parents=True)
        check_shared_projects(settings)
        environment = tmp_path / 'runtime' / pid / 'environment/venv'
        metadata = environment / 'lib/python3.13/site-packages/demo-1.dist-info'
        metadata.mkdir(parents=True)
        (environment / 'pyvenv.cfg').write_text('include-system-site-packages = true')
        (metadata / 'METADATA').write_text('Name: demo\nVersion: 1.0\n')
        resources = Resources(store, tmp_path, shared_projects=True)
        assert resources.path(pid, '/project/.thelab/venv') == ('.thelab/venv', environment)
        assert resources.packages(pid)['packages'] == [{'name': 'demo', 'version': '1.0'}]
        environment.rename(environment.with_name('saved'))
        environment.symlink_to(tmp_path)
        with pytest.raises(ValueError, match='runtime storage'):
            resources.path(pid, '.thelab/venv')
    finally:
        store.db.close()
