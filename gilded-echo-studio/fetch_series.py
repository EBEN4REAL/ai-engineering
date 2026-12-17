"""Download official data series with source receipts -> data/series/<name>.csv (date,value).

  unemployment   U.S. unemployment rate, seasonally adjusted (BLS series LNS14000000)
  house_prices   FHFA purchase-only house price index, USA, seasonally adjusted (Jan 1991 = 100)

Usage: python fetch_series.py [--start 2000] [--end 2012]
"""
import argparse
import csv
import datetime
import io
import hashlib
import re
import zipfile
from pathlib import Path

import requests

OUT = Path('data/series')
UA = {'User-Agent': 'GildedEchoStudio/3.0'}


def source_receipt(response,url):
    return {'url':url,'retrieved_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),
            'sha256':hashlib.sha256(response.content).hexdigest()}


def unemployment(start, end,evidence=None):
    from compliance.registry import check_retrieval
    check_retrieval('bls-data')
    rows = []
    for year in range(start, end + 1, 10):           # the keyless BLS API allows 10 years per request
        response = requests.post('https://api.bls.gov/publicAPI/v1/timeseries/data/', headers=UA, timeout=60,
                                 json={'seriesid': ['LNS14000000'], 'startyear': str(year),
                                       'endyear': str(min(year + 9, end))})
        response.raise_for_status()
        if evidence is not None:evidence.append(source_receipt(response,'https://api.bls.gov/publicAPI/v1/timeseries/data/'))
        body = response.json()
        if body.get('status') != 'REQUEST_SUCCEEDED':
            raise RuntimeError(f"BLS: {body.get('message')}")
        rows += [(f"{r['year']}-{r['period'][1:]}-01", float(r['value']))
                 for r in body['Results']['series'][0]['data'] if r['period'].startswith('M') and r['period'] != 'M13']
    return sorted(rows)


def house_prices(start, end,evidence=None):
    from compliance.registry import check_retrieval
    check_retrieval('fhfa-hpi')
    response = requests.get('https://www.fhfa.gov/hpi/download/monthly/hpi_po_monthly_hist.xls', headers=UA, timeout=120)
    response.raise_for_status()
    if evidence is not None:evidence.append(source_receipt(response,'https://www.fhfa.gov/hpi/download/monthly/hpi_po_monthly_hist.xls'))
    book = zipfile.ZipFile(io.BytesIO(response.content))   # the .xls is really an .xlsx
    strings = [re.sub(r'<[^>]+>', '', s) for s in
               re.findall(r'<si>(.*?)</si>', book.read('xl/sharedStrings.xml').decode(), re.S)]
    sheet = book.read('xl/worksheets/sheet1.xml').decode()
    column = None
    rows = []
    for row in re.findall(r'<row[^>]*>(.*?)</row>', sheet, re.S):
        cells = {c: (strings[int(v)] if 't="s"' in attrs else v) for c, attrs, v in
                 re.findall(r'<c r="([A-Z]+)\d+"([^>]*)><v>([^<]*)</v>', row)}
        if column is None:
            column = next((c for c, v in cells.items() if v.startswith('USA') and '(SA)' in v), None)
            continue
        if 'A' in cells and column in cells and cells[column]:
            day = datetime.date(1899, 12, 30) + datetime.timedelta(days=int(float(cells['A'])))
            if start <= day.year <= end:
                rows.append((day.isoformat(), float(cells[column])))
    if not rows:
        raise RuntimeError('FHFA: USA (SA) column not found')
    return rows


def write_series(name,rows,evidence,start,end):
    from compliance.provenance import atomic_json,checksum,digest,sidecar
    from compliance.registry import Registry
    path=OUT/(name+'.csv')
    with open(path,'w',newline='') as handle:
        writer=csv.writer(handle);writer.writerow(['date','value']);writer.writerows(rows)
    provider='bls-data' if name=='unemployment' else 'fhfa-hpi'
    row=Registry().get(provider)
    atomic_json(sidecar(path),{'retrieved_at':evidence[-1]['retrieved_at'],'source_sha256':digest(evidence),
        'source_checksum_basis':'SHA-256 of the ordered source-response receipt list, not the extracted CSV',
        'downloaded_file_sha256':checksum(path),'source_responses':evidence,
        'dataset':{'provider_id':provider,'source_url':row['source_url'],'creator':row['name'],'license':'Public domain',
            'license_url':row['terms_url'],'credit':row['attribution_requirements'],
            'rights_metadata':{'source_responses':evidence,'requested_years':[start,end],'commercial_approval_status':'pending_review'}}})


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--start', type=int, default=2000)
    parser.add_argument('--end', type=int, default=2012)
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    for name, fetch in (('unemployment', unemployment), ('house_prices', house_prices)):
        evidence=[]
        rows = fetch(args.start, args.end,evidence)
        write_series(name,rows,evidence,args.start,args.end)
        print(f'{name}: {len(rows)} months, {rows[0]} .. {rows[-1]}, max {max(rows, key=lambda r: r[1])}')


if __name__ == '__main__':
    main()
