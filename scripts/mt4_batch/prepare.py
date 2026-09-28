"""Generate a self-contained MT4 batch; uses only Python's standard library."""
import argparse
import csv
import hashlib
import json
import re
import shutil
from pathlib import Path

PAIRS = 'AUDCAD AUDNZD AUDUSD CADCHF CHFJPY EURAUD EURGBP EURNZD GBPAUD GBPJPY GBPUSD USDCAD USDCHF'.split()
EAS = ['PB_EMA_MT4_EA', 'PB_EMA_MT4_EA_Grid', 'PB_EMA_MT4_EA_Grid_Forex']


def prepare(destination, spreads=None, suffix='', fixed_lot='0.30'):
    destination = Path(destination)
    if destination.exists():
        raise ValueError('Use a new destination to preserve previous runs.')
    if not re.fullmatch(r'[A-Za-z0-9._-]*', suffix):
        raise ValueError('Unsupported symbol suffix')
    if not re.fullmatch(r'\d+(\.\d+)?', fixed_lot) or float(fixed_lot) <= 0:
        raise ValueError('Fixed lot must be positive')
    if spreads is not None:
        for pair in PAIRS:
            value = spreads.get(pair)
            if type(value) is not int or value <= 0:
                raise ValueError(f'{pair}: spread must be a positive integer in broker points')
    sources = Path(__file__).resolve().parents[1]
    defaults = {}
    for ea in EAS:
        source = sources / (ea + '.mq4')
        defaults[ea] = dict(re.findall(r'^input\s+\w+\s+(\w+)\s*=\s*([^;]+);', source.read_text(), re.M))
        if not {'SpecPipSize', 'FixedLot'} <= defaults[ea].keys():
            raise ValueError(f'Missing required inputs: {ea}')
    for folder in ['experts', 'presets', 'configs', 'reports']:
        (destination / folder).mkdir(parents=True, exist_ok=True)
    jobs = []
    for ea in EAS:
        source = sources / (ea + '.mq4')
        shutil.copy2(source, destination / 'experts' / source.name)
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        for pair in PAIRS:
            for tf in ['M5', 'M15', 'M30']:
                name = f'{ea}__{pair}__{tf}'
                inputs = {k: v.strip() for k, v in defaults[ea].items()}
                inputs.update(SpecPipSize='0.01' if pair.endswith('JPY') else '0.0001', FixedLot=fixed_lot)
                (destination / 'presets' / (name + '.set')).write_text(''.join(f'{k}={v}\n' for k, v in inputs.items()), encoding='ascii')
                spread = spreads[pair] if spreads else 'REQUIRED'
                config = dict(ExpertsEnable='false', ExpertsTrades='false', ExpertsDllImport='false', TestExpert=ea,
                    TestExpertParameters=name+'.set', TestSymbol=pair+suffix, TestPeriod=tf, TestModel=0,
                    TestSpread=spread, TestOptimization='false', TestDateEnable='true',
                    TestFromDate='2025.09.27', TestToDate='2026.09.27', TestVisualEnable='false',
                    TestReport='batch_reports\\'+name+'.htm', TestReplaceReport='true', TestShutdownTerminal='true')
                (destination/'configs'/(name+'.ini')).write_text(''.join(f'{k}={v}\n' for k,v in config.items()), encoding='ascii')
                jobs.append(dict(name=name,ea=ea,symbol=pair+suffix,timeframe=tf,spread_points=spread,source_sha256=digest))
    with (destination/'manifest.csv').open('w', newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(jobs[0]));w.writeheader();w.writerows(jobs)
    for filename in ['run.ps1', 'run_mac.py', 'README.md']:
        shutil.copy2(Path(__file__).with_name(filename), destination/filename)
    print(f'Prepared {len(jobs)} jobs in {destination}; '+('spreads configured' if spreads else 'DRAFT: broker spreads still required'))


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination',type=Path)
    parser.add_argument('--spreads',type=Path,help='JSON mapping base pair to fixed spread in broker points')
    parser.add_argument('--suffix',default='')
    parser.add_argument('--fixed-lot',default='0.30')
    args=parser.parse_args()
    prepare(args.destination,json.loads(args.spreads.read_text()) if args.spreads else None,args.suffix,args.fixed_lot)
