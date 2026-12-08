from integ_operator_web.status.feed import CpuSampler, Feed, Sample, document
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from integ_operator_web.session import Sessions
from integ_operator_web.status.page import StatusPage
from integ_operator_web.status import model_geometry


def test_cpu_uses_interval_counters_caches_and_handles_counter_reset():
    clock = [1.0]
    rows = [{'id': 0, 'busy': 100, 'total': 1000}]
    sampler = CpuSampler(clock=lambda: clock[0], reader=lambda: (rows, rows[0]))
    first = sampler.sample()
    assert first['usage_pct'] is None
    rows[0] = {'id': 0, 'busy': 180, 'total': 1100}
    assert sampler.sample() is first
    clock[0] = 2.0
    second = sampler.sample()
    assert second['usage_pct'] == 80.0
    assert second['cores'][0]['usage_pct'] == 80.0
    rows[0] = {'id': 0, 'busy': 1, 'total': 10}
    clock[0] = 3.0
    assert sampler.sample()['usage_pct'] is None


def test_missing_optional_data_is_distinct_from_missing_health_sources():
    feed = Feed(clock=lambda: 10)
    feed.joints = Sample({'axis': 0.1}, 10)
    result = document(feed, state_period_s=1, roles={'updown': 'axis'}, now=10)
    assert result['state'] == 'unknown'
    assert result['data_quality']['roles']['updown']['state'] == 'valid'
    assert result['data_quality']['roles']['head_yaw']['state'] == 'unconfigured'
    assert result['data_quality']['sources']['battery1']['state'] == 'missing'
    feed.readiness = Sample({'ready': True}, 10)
    feed.diagnostics = Sample([], 10)
    assert document(feed, state_period_s=1, now=10)['state'] == 'ok'


def test_many_snapshot_readers_share_one_collection_per_period(monkeypatch):
    from integ_operator_web.status import page as module
    calls = []
    original = module.feed_module.document
    def collect(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)
    monkeypatch.setattr(module.feed_module, 'document', collect)
    page = StatusPage(Feed(), Sessions('test'), Path(__file__).resolve().parents[1] / 'web/status')
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: page.snapshot(), range(100)))
    assert len(calls) == 1 and all(result is results[0] for result in results)
    page._snapshot_at -= 2
    assert page.snapshot() is not results[0] and len(calls) == 2


def test_geometry_cache_reuses_model_and_invalidates_when_file_changes(tmp_path, monkeypatch):
    path = tmp_path / 'model.urdf'
    path.write_text('<robot name="a"/>')
    calls = []
    original = model_geometry.frames
    def parse(text):
        calls.append(text)
        return original(text)
    monkeypatch.setattr(model_geometry, 'frames', parse)
    first = model_geometry.parse(str(path))
    assert model_geometry.parse(str(path)) is first and len(calls) == 1
    path.write_text('<robot name="changed"/>')
    assert model_geometry.parse(str(path)) is not first and len(calls) == 2
