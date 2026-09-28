"""Derive consistent HST401 timeframes from recorded M1 bars (no tick invention)."""
from pathlib import Path
import argparse
import struct
RECORD=struct.Struct('<qddddqiq')

def normalize(source):
    """Sort M1 and keep the last stored record for duplicate timestamps; audit it."""
    import json
    raw=source.read_bytes()
    if struct.unpack_from('<i',raw)[0]!=401 or (len(raw)-148)%60:raise ValueError('Expected HST401')
    rows={};duplicates=[]
    for row in RECORD.iter_unpack(raw[148:]):
        if row[0] in rows:
            duplicates.append({'timestamp':row[0],'discarded':rows[row[0]],'kept':row})
        rows[row[0]]=row
    temporary=source.with_suffix('.normalized.tmp')
    with temporary.open('wb') as f:
        f.write(raw[:148])
        for stamp in sorted(rows):f.write(RECORD.pack(*rows[stamp]))
    temporary.replace(source)
    source.with_suffix('.normalization.json').write_text(json.dumps({'policy':'last stored record wins for duplicate timestamp; sorted ascending','duplicate_count':len(duplicates),'duplicates':duplicates},indent=2))
    return len(duplicates)


def aggregate(source,period):
    raw=source.read_bytes()
    if struct.unpack_from('<i',raw)[0]!=401 or (len(raw)-148)%60:raise ValueError('Expected complete HST401 records')
    header=bytearray(raw[:148]);struct.pack_into('<i',header,80,period)
    symbol=bytes(header[68:80]).split(b'\0')[0].decode('ascii')
    target=source.with_name(f'{symbol}{period}.hst')
    group=None;previous=-1;count=0
    temporary=target.with_suffix('.hst.tmp')
    with temporary.open('wb') as f:
        f.write(header)
        for row in RECORD.iter_unpack(raw[148:]):
            stamp,op,hi,lo,cl,vol,spread,real=row
            if stamp<=previous:raise ValueError('Unsorted or duplicate M1 timestamps')
            previous=stamp;bucket=stamp//(period*60)*(period*60)
            if group is None or bucket!=group[0]:
                if group is not None:f.write(RECORD.pack(*group));count+=1
                group=[bucket,op,hi,lo,cl,vol,spread,real]
            else:
                group[2]=max(group[2],hi);group[3]=min(group[3],lo);group[4]=cl
                group[5]+=vol;group[6]=spread;group[7]+=real
        if group is not None:f.write(RECORD.pack(*group));count+=1
    temporary.replace(target)
    return target,count

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('source',type=Path);a=p.parse_args()
    for period in (5,15,30):print(*aggregate(a.source,period))
