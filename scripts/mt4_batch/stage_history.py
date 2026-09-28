"""Copy a bounded, unmodified range of MT4 HST records into a test terminal."""
import argparse
import csv
from datetime import datetime, timezone
import mmap
from pathlib import Path
import struct


def stage(source, destination, pairs, since='2025-01-01'):
    cutoff=int(datetime.strptime(since,'%Y-%m-%d').replace(tzinfo=timezone.utc).timestamp())
    destination.mkdir(parents=True,exist_ok=True)
    results=[]
    for pair in pairs:
        for period in (1,5,15,30):
            name=f'{pair}{period}.hst';src=source/name
            if not src.exists():
                results.append(dict(file=name,status='missing',bars=0,first='',last=''));continue
            before=src.stat()
            with src.open('rb') as f, mmap.mmap(f.fileno(),0,access=mmap.ACCESS_READ) as data:
                version=struct.unpack_from('<i',data)[0]
                if version not in (400,401):raise ValueError(f'Unsupported HST version: {name}')
                size,fmt=(60,'<q') if version==401 else (44,'<I')
                count=(len(data)-148)//size
                if count<=0:raise ValueError(f'Empty HST: {name}')
                def stamp(i):return struct.unpack_from(fmt,data,148+i*size)[0]
                lo,hi=0,count
                while lo<hi:
                    mid=(lo+hi)//2
                    if stamp(mid)<cutoff:lo=mid+1
                    else:hi=mid
                if lo==count:raise ValueError(f'No recent history: {name}')
                target=destination/name
                # Copy bytes exactly; no prices or timestamps are synthesised.
                temporary=target.with_suffix('.hst.tmp')
                with temporary.open('wb') as out:
                    out.write(data[:148]);out.write(data[148+lo*size:148+count*size])
                after=src.stat()
                if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):
                    temporary.unlink();raise RuntimeError(f'Source changed during copy: {name}; close the source chart and retry')
                temporary.replace(target)
                results.append(dict(file=name,status='copied',bars=count-lo,
                    first=datetime.fromtimestamp(stamp(lo),timezone.utc).isoformat(),
                    last=datetime.fromtimestamp(stamp(count-1),timezone.utc).isoformat()))
    return results

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('source',type=Path);p.add_argument('destination',type=Path)
    p.add_argument('--pairs',nargs='+',required=True);p.add_argument('--audit',type=Path,required=True)
    a=p.parse_args();rows=stage(a.source,a.destination,a.pairs)
    with a.audit.open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    for row in rows:print(row)
