"""Sequential Mac batch with report validation and bounded tick-cache disk use."""
import argparse,csv,re,shutil
from pathlib import Path
from stage_history import stage
from aggregate_history import aggregate, normalize
from run_mac import run

LABELS=['Period','Modelling quality','Mismatched charts errors','Initial deposit','Spread','Total net profit','Profit factor','Maximal drawdown','Relative drawdown','Total trades']

def metrics(path):
    text=path.read_text(encoding='cp1252')
    result={}
    for label in LABELS:
        m=re.search('>'+re.escape(label)+r'</td>\s*<td[^>]*>(.*?)</td>',text,re.S)
        result[label]=re.sub('<[^>]+>','',m[1]).strip() if m else ''
    return result

def main(a):
    with (a.batch/'manifest.csv').open() as f:jobs=list(csv.DictReader(f))
    results=[]
    for pair in a.pairs:
        source=a.source/(pair+'1.hst')
        if not source.exists():raise ValueError('Missing M1 history: '+pair)
        audit=a.batch/(pair+'_history_audit.csv')
        if not audit.exists():
            rows=stage(a.source,a.terminal.parent/'history/VantageMarkets-Demo 2',[pair])
            with audit.open('w',newline='') as f:
                w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
        m1=a.terminal.parent/'history/VantageMarkets-Demo 2'/(pair+'1.hst')
        print('M1 duplicate records resolved (last stored wins):',pair,normalize(m1),flush=True)
        shutil.copy2(m1.with_suffix('.normalization.json'),a.batch/(pair+'_normalization.json'))
        for period in (5,15,30):aggregate(a.terminal.parent/'history/VantageMarkets-Demo 2'/(pair+'1.hst'),period)
        for tf in a.timeframes:
            desired=f'{pair}{tf[1:]}_0.fxt'
            # Only generated tester caches are removed, never downloaded HST history.
            for cache in (a.terminal.parent/'tester/history').glob('*_0.fxt'):
                if cache.name!=desired:cache.unlink()
            if not (a.terminal.parent/'tester/history'/desired).exists() and shutil.disk_usage(a.terminal.parent).free<2*1024**3:
                raise RuntimeError('Less than 2 GiB free for next tick cache; free disk space before resuming')
            for index,job in enumerate(jobs):
                if job['symbol']!=pair or job['timeframe']!=tf:continue
                report=a.batch/'reports'/(job['name']+'.htm')
                for attempt in range(2):
                    try:
                        if not report.exists():run(a.batch,a.terminal,start=index,limit=1,timeout=1200)
                        if metrics(report)['Mismatched charts errors']!='0':
                            raise RuntimeError('Data-quality validation failed')
                        break
                    except RuntimeError as error:
                        if 'Data-quality validation failed' not in str(error) or attempt==1:raise
                        # MT4 can refresh recent broker bars at startup. Rebuild from
                        # that now-synchronised M1 snapshot, then retry once.
                        import time
                        archive=a.batch/'reports'/('refresh_'+job['name']+'_'+str(time.time_ns()))
                        archive.mkdir()
                        for f in list((a.batch/'reports').glob(job['name']+'*')):
                            shutil.move(str(f),str(archive/f.name))
                        for f in (a.terminal.parent/'batch_reports').glob(job['name']+'.*'):
                            f.unlink()
                        cache=a.terminal.parent/'tester/history'/desired
                        if cache.exists():cache.unlink()
                        normalize(m1)
                        for period in (5,15,30):aggregate(m1,period)
                        shutil.copy2(m1.with_suffix('.normalization.json'),archive/'post_broker_refresh_normalization.json')
                        print('Retrying after broker history refresh:',job['name'],flush=True)

                values=metrics(report)
                if values['Mismatched charts errors']!='0' or values['Modelling quality']!='90.00%':
                    raise RuntimeError('Report quality needs review: '+job['name'])
                if '(2025.09.27 - 2026.09.27)' not in values['Period']:raise RuntimeError('Unexpected requested dates')
                dates=re.findall(r'(\d{4}\.\d{2}\.\d{2}) \d{2}:\d{2}',values['Period'])
                if len(dates)!=2 or dates[0]>'2025.09.30' or dates[1]<'2026.09.24':raise RuntimeError('Truncated dates')
                if values['Spread']!='30' or values['Initial deposit']!='10000.00':raise RuntimeError('Inconsistent test settings')
                results.append(dict(ea=job['ea'],pair=pair,timeframe=tf,**values))
                with (a.batch/'validated_results.csv').open('w',newline='') as f:
                    w=csv.DictWriter(f,fieldnames=list(results[0]));w.writeheader();w.writerows(results)
                print('VALIDATED',job['name'],values['Total net profit'],values['Total trades'],flush=True)
        # Keep history but release the last large generated FXT before the next pair.
        for cache in (a.terminal.parent/'tester/history').glob(f'{pair}*_0.fxt'):cache.unlink()

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('batch',type=Path);p.add_argument('--terminal',required=True,type=Path)
    p.add_argument('--source',required=True,type=Path);p.add_argument('--pairs',nargs='+',required=True)
    p.add_argument('--timeframes',nargs='+',default=['M5','M15','M30'])
    main(p.parse_args())
