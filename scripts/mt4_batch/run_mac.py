"""Run prepared MT4 tests with the official macOS Wine installation."""
import argparse
import csv
import os
import re
from datetime import datetime
from pathlib import Path
import shutil
import subprocess
import time

WINE = Path('/Applications/MetaTrader 4.app/Contents/SharedSupport/wine/bin/wine64')
PREFIX = Path.home() / 'Library/Application Support/net.metaquotes.wine.metatrader4'


def windows_path(path):
    # Official Wine prefixes expose the host filesystem as Z:.
    return 'Z:' + str(Path(path).resolve()).replace('/', '\\')


def run(batch, terminal, start=0, limit=1, timeout=3600):
    batch, terminal = Path(batch).resolve(), Path(terminal).resolve()
    root = terminal.parent
    if not WINE.is_file() or not terminal.is_file():
        raise ValueError('Wine or terminal.exe is missing')
    if not (root / 'BATCH_TEST_ONLY.txt').is_file():
        raise ValueError('Use a dedicated portable test installation with BATCH_TEST_ONLY.txt; see README.')
    if not (PREFIX / 'dosdevices/z:').exists():
        raise ValueError('Wine Z: mapping is missing')
    if start < 0 or limit < 1 or timeout <= 0:
        raise ValueError('Invalid start, limit or timeout')
    with (batch / 'manifest.csv').open(newline='') as f:
        jobs = list(csv.DictReader(f))
    if start >= len(jobs):
        raise ValueError('Start index outside manifest')
    for job in jobs:
        if not job['spread_points'].isdigit() or int(job['spread_points']) <= 0:
            raise ValueError('Draft batch: configure fixed spreads first')
        if not (root / 'MQL4/Experts' / (job['ea'] + '.ex4')).is_file():
            raise ValueError('Compile source snapshots in the test installation first: ' + job['ea'])
    # Refuse terminal reuse, which can redirect a launch into an existing session.
    processes = subprocess.run(['pgrep', '-ifl', 'terminal.exe'], capture_output=True, text=True)
    if processes.returncode == 0 and any(
        str(terminal).lower() in line.lower() or windows_path(terminal).lower() in line.lower()
        for line in processes.stdout.splitlines()
    ):
        raise ValueError('Close the dedicated test terminal before starting the batch')
    if processes.returncode not in (0, 1):
        raise RuntimeError('Could not check running terminals: ' + processes.stderr)
    env = dict(os.environ, WINEPREFIX=str(PREFIX), WINEDEBUG='-all')
    for directory in (root/'tester', root/'batch_reports', batch/'reports'):
        directory.mkdir(parents=True, exist_ok=True)
    for job in jobs[start:start+limit]:
        name = job['name']
        report = root/'batch_reports'/(name+'.htm')
        if report.exists():
            raise ValueError('Existing report; resume at next index or use a fresh batch: ' + str(report))
        shutil.copy2(batch/'presets'/(name+'.set'), root/'tester'/(name+'.set'))
        print('Testing ' + name, flush=True)
        with (batch/'reports'/(name+'_launcher.log')).open('w') as log:
            process = subprocess.Popen([str(WINE), str(terminal), '/portable', windows_path(batch/'configs'/(name+'.ini'))],
                                       cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT)
            try:
                code = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                raise RuntimeError('Timed out; MT4 left running for inspection. Batch stopped.') from None
        if code != 0 or not report.is_file():
            raise RuntimeError('Test failed or no report; inspect launcher and tester logs: ' + name)
        raw = report.read_bytes()
        text = raw.decode('utf-16' if raw.startswith((b'\xff\xfe', b'\xfe\xff')) else 'cp1252', errors='replace')
        if 'Total net profit' not in text or job['symbol'] not in text:
            raise RuntimeError('Unexpected report; use English MT4 and inspect ' + name)
        shutil.copy2(report, batch/'reports'/report.name)
        graph=report.with_suffix('.gif')
        if graph.exists():
            shutil.copy2(graph,batch/'reports'/graph.name)
        if (root/'tester/logs').exists():
            shutil.copytree(root/'tester/logs',batch/'reports'/(name+'_logs'))
        period = re.search(r'>Period</td>\s*<td[^>]*>(.*?)</td>', text, re.S)
        actual = re.search(r'(\d{4}\.\d{2}\.\d{2}) \d{2}:\d{2}\s*-\s*(\d{4}\.\d{2}\.\d{2}) \d{2}:\d{2}', period[1] if period else '')
        if not actual:
            raise RuntimeError('Cannot verify actual report dates; report retained for review')
        config = (batch/'configs'/(name+'.ini')).read_text()
        requested = [re.search(r'^'+key+r'=(.*)$',config,re.M)[1].strip() for key in ('TestFromDate','TestToDate')]
        actual_dates = [datetime.strptime(x,'%Y.%m.%d') for x in actual.groups()]
        requested_dates = [datetime.strptime(x,'%Y.%m.%d') for x in requested]
        # Allow weekend boundaries, but never silently rank a truncated annual test.
        if any(abs((a-b).days)>3 for a,b in zip(actual_dates,requested_dates)):
            (batch/'reports'/(name+'_INVALID.txt')).write_text('Incomplete date coverage: '+period[1]+'\n')
            raise RuntimeError('Incomplete date coverage; batch stopped. Report retained for diagnosis: '+period[1])
        def metric(label):
            match=re.search('>'+re.escape(label)+r'</td>\s*<td[^>]*>(.*?)</td>',text,re.S)
            return re.sub('<[^>]+>','',match[1]).strip() if match else ''
        if metric('Mismatched charts errors') != '0' or metric('Modelling quality') in ('','n/a'):
            raise RuntimeError('Data-quality validation failed; report retained for review: '+name)
        completed=batch/'completed.csv'
        exists=completed.exists()
        with completed.open('a',newline='') as f:
            writer=csv.writer(f)
            if not exists:
                writer.writerow(['name','finished_utc','status'])
            writer.writerow([name,time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),'report_created_review_required'])


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('batch',type=Path)
    parser.add_argument('--terminal',required=True,type=Path)
    parser.add_argument('--start',type=int,default=0)
    parser.add_argument('--limit',type=int,default=1)
    parser.add_argument('--timeout',type=int,default=3600)
    args=parser.parse_args()
    run(args.batch,args.terminal,args.start,args.limit,args.timeout)
