import csv

from scripts.mt4_batch.prepare import PAIRS, prepare


def test_prepare_generates_jobs_for_fourteen_pairs(tmp_path):
    destination = tmp_path / 'fx-batch'

    prepare(destination)

    with (destination / 'manifest.csv').open(newline='') as manifest_file:
        jobs = list(csv.DictReader(manifest_file))

    assert len(PAIRS) == 14
    assert len(jobs) == 14 * 3 * 3
    assert PAIRS == [
        'GBPUSD', 'AUDUSD', 'USDCAD', 'EURUSD', 'EURGBP.s', 'EURAUD.s', 'GBPAUD.s',
        'EURNZD.s', 'AUDNZD.s', 'USDCHF', 'USDJPY', 'CADCHF.s', 'AUDCAD.s', 'AUDJPY.s',
    ]
    assert {job['symbol'] for job in jobs} == set(PAIRS)
    assert sum(job['symbol'] == 'EURGBP.s' for job in jobs) == 9


def test_prepare_accepts_custom_pair_list(tmp_path):
    destination = tmp_path / 'custom-batch'

    prepare(destination, spreads={'EURUSD': 22, 'GBPUSD': 24}, pairs=['EURUSD', 'GBPUSD.s'])

    with (destination / 'manifest.csv').open(newline='') as manifest_file:
        jobs = list(csv.DictReader(manifest_file))

    assert len(jobs) == 2 * 3 * 3
    assert {job['symbol'] for job in jobs} == {'EURUSD', 'GBPUSD.s'}
    assert {job['spread_points'] for job in jobs if job['symbol'] == 'GBPUSD.s'} == {'24'}