import json

import pytest
from integ_operator_web.arm.poses import PoseError, PoseStore


def test_legacy_poses_require_review_and_migration_keeps_exact_backup(tmp_path):
    path = tmp_path / 'poses.json'
    original = json.dumps({'schema_version': 1, 'poses': {'home': {'joints': {'lift': .1}}}})
    path.write_text(original)
    store = PoseStore(path, ['lift'], {'robot_id': 'one', 'model_sha256': 'model'})
    assert not store.list()[0]['compatible']
    with pytest.raises(PoseError, match='核对'):
        store.get('home')
    assert path.read_text() == original
    store.review('home')
    assert store.get('home') == (.1,)
    assert path.with_name('poses.json.schema1.bak').read_text() == original
    other = PoseStore(path, ['lift'], {'robot_id': 'two', 'model_sha256': 'model'})
    with pytest.raises(PoseError):
        other.get('home')
    assert not other.list()[0]['compatible']


def test_same_names_with_changed_model_are_not_automatically_compatible(tmp_path):
    path = tmp_path / 'poses.json'
    PoseStore(path, ['a'], {'model_sha256': 'old'}).save('home', [.2])
    changed = PoseStore(path, ['a'], {'model_sha256': 'new'})
    assert changed.get('home', allow_unreviewed=True) == (.2,)
    with pytest.raises(PoseError):
        changed.get('home')
