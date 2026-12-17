"""List Wikimedia Commons metadata matching the initial licence filter for curation.
Matching metadata is not commercial approval or historical verification.

Usage: python commons_search.py --contact EMAIL "query one" "query two" [--limit 12]
Prints: [licence] WxH  File:title  | artist
"""
import argparse
import re

import requests

import manifests

API = 'https://commons.wikimedia.org/w/api.php'


def usable(licence: str) -> bool:
    """The studio's one licence policy (manifests.licence_status): public domain, CC0 and plain CC BY only.
    (This helper used its own pattern before, which wrongly listed CC BY-NC and CC BY-ND files as usable.)"""
    return manifests.licence_status(licence) != 'review'


def search(session, query, limit):
    from compliance.registry import check_retrieval
    check_retrieval('Wikimedia')
    response = session.get(API, timeout=40, params={
        'action': 'query', 'format': 'json', 'formatversion': 2, 'generator': 'search', 'gsrsearch': query,
        'gsrnamespace': 6, 'gsrlimit': limit, 'prop': 'imageinfo', 'iiprop': 'size|mime|extmetadata'})
    response.raise_for_status()
    rows = []
    for page in response.json().get('query', {}).get('pages', []):
        info = (page.get('imageinfo') or [{}])[0]
        if info.get('mime') not in ('image/jpeg', 'image/png', 'image/tiff'):
            continue
        meta = info.get('extmetadata', {})
        licence = re.sub(r'<[^>]+>', '', meta.get('LicenseShortName', {}).get('value', ''))
        artist = re.sub(r'<[^>]+>', '', meta.get('Artist', {}).get('value', ''))[:50]
        rows.append((page.get('index', 0), licence, info.get('width', 0), info.get('height', 0), page['title'], artist))
    return sorted(rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('queries', nargs='+')
    parser.add_argument('--contact', required=True)
    parser.add_argument('--limit', type=int, default=12)
    parser.add_argument('--all', action='store_true', help='also show licences the studio rejects')
    args = parser.parse_args()
    session = requests.Session()
    session.headers['User-Agent'] = f'GildedEchoStudio/3.0 ({args.contact})'
    for query in args.queries:
        print(f'== {query}')
        for _, licence, w, h, title, artist in search(session, query, args.limit):
            if args.all or usable(licence):
                print(f'  [{licence}] {w}x{h}  {title}  | {artist.strip()}')


if __name__ == '__main__':
    main()
