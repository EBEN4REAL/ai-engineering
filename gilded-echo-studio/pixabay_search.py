"""Search Pixabay (images or videos) and save a numbered contact sheet of results for curation.

Usage: python pixabay_search.py "query" [--video] [--out /tmp/pix] [--n 12]
Prints one line per result (id, size, tags) and writes <out>/<query>.jpg.
The API key is read from .env (PIXABAY_API_KEY) and never printed.
"""
import argparse
import io
import re
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont, ImageOps

import cinematic_v2 as cv


def main():
    from compliance.registry import check_retrieval
    check_retrieval('Pixabay')
    parser = argparse.ArgumentParser()
    parser.add_argument('queries', nargs='+')
    parser.add_argument('--video', action='store_true')
    parser.add_argument('--out', default='/tmp/pix')
    parser.add_argument('--n', type=int, default=12)
    args = parser.parse_args()
    key = cv.key_from_env()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    cache=out/'api_cache';cache.mkdir(exist_ok=True)
    font = ImageFont.truetype('/System/Library/Fonts/Supplemental/Arial Bold.ttf', 22)
    for query in args.queries:
        params = {'key': key, 'q': query[:100], 'safesearch': 'true', 'per_page': max(args.n, 3)}
        if args.video:
            url = 'https://pixabay.com/api/videos/'
        else:
            url = 'https://pixabay.com/api/'
            params.update(orientation='horizontal', min_width=1600, image_type='photo')
        hits = cv.get_json(url,params,cache).get('hits', [])[:args.n]
        sheet = Image.new('RGB', (4 * 400, 3 * 240), 'black')
        components=[]
        print(f'== {query} ({len(hits)})')
        for k, hit in enumerate(hits):
            if args.video:
                big = max(hit['videos'].values(), key=lambda v: v.get('width', 0))
                print(f"  video:{hit['id']}  {big['width']}x{big['height']} {hit['duration']}s  {hit['tags']}")
                thumb = hit['videos'].get('small', {}).get('thumbnail') or hit['videos']['tiny'].get('thumbnail')
            else:
                print(f"  image:{hit['id']}  {hit['imageWidth']}x{hit['imageHeight']}  {hit['tags']}")
                thumb = hit['webformatURL']
            try:
                data = requests.get(thumb, timeout=30, headers={'User-Agent': 'GildedEchoStudio/3.0'}).content
                with Image.open(io.BytesIO(data)) as im:
                    tile = ImageOps.fit(im.convert('RGB'), (396, 236))
                import datetime,hashlib
                from compliance.provenance import public_url
                components.append({'id':hit['id'],'source_url':hit.get('pageURL'),'download_url':public_url(thumb),
                    'creator':hit.get('user'),'license':'Pixabay Content License','license_url':'https://pixabay.com/service/terms/',
                    'retrieved_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'source_sha256':hashlib.sha256(data).hexdigest(),
                    'modifications':['RGB conversion','thumbnail crop/scale','numbered private contact sheet'],
                    'commercial_approval_status':'pending_review'})
            except Exception:
                continue
            x, y = k % 4 * 400, k // 4 * 240
            sheet.paste(tile, (x + 2, y + 2))
            ImageDraw.Draw(sheet).text((x + 8, y + 6), str(hit['id']), font=font, fill='yellow',
                                       stroke_width=2, stroke_fill='black')
        target=out / (re.sub(r'\W+', '_', query) + ('_v' if args.video else '') + '.jpg')
        sheet.save(target,quality=80)
        from compliance.provenance import atomic_json,checksum
        atomic_json(target.with_suffix('.curation.json'),{'purpose':'Private curation contact sheet; not customer stock redistribution',
            'sha256':checksum(target),'provider_id':'pixabay','commercial_approval_status':'pending_review',
            'components':components,
            'candidates':[{'id':h['id'],'source_url':h.get('pageURL'),'creator':h.get('user'),
                'license':'Pixabay Content License','license_url':'https://pixabay.com/service/terms/'} for h in hits]})


if __name__ == '__main__':
    main()
