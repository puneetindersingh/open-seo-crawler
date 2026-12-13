#!/usr/bin/env python3
"""Saved crawls (list, load, delete) and the sitemap analysis route.

The list reads only the head of each saved file and the loader streams the file
as it is, so both are checked against what the save actually wrote. The sitemap
route is here because nothing called it, and it once answered 500 to every
request without a test noticing.

    python3 tests/test_saved_crawls.py

No network: the fixture site is served from 127.0.0.1. Takes a few seconds.
"""
import gzip
import json
import os
import shutil
import socket
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(HERE, 'fixture_site'))

PASS = 0
FAILURES = []


def check(name, cond):
    global PASS
    if cond:
        PASS += 1
    else:
        FAILURES.append(name)


import build as fixture_build  # noqa: E402
import serve as fixture_serve  # noqa: E402
import app as crawler          # noqa: E402

TMP = tempfile.mkdtemp(prefix='osc-saved-')
crawler._CRAWL_FOLDER = TMP
crawler._CRAWL_FOLDERS_RO = []
crawler._CRAWL_TITLE_HISTORY_PATH = os.path.join(TMP, 'crawl-titles.jsonl')
client = crawler.app.test_client()

# ── save, then list and load ─────────────────────────────────────────────────
rows = [{'url': f'https://example.com/p{i}/', 'status_code': 200, 'title': 'T "results": café',
         'body_text': 'x' * 400, 'issues': []} for i in range(400)]
saved = client.post('/crawl/save', json={'name': 'big "results": one', 'results': rows,
                                         'inlinks': {'a': ['b']}, 'reports': {'r': 1}}).get_json()
check('save succeeds', saved.get('ok'))
fn = saved['file']

listed = client.get('/crawl/list').get_json()['crawls']
check('the saved crawl is listed once', [c['file'] for c in listed] == [fn])
check('list carries name, pages and seed',
      listed and listed[0]['name'] == 'big "results": one' and listed[0]['pages'] == 400
      and listed[0]['seed'] == 'https://example.com/p0/')
check('the list does not need the rows', 'results' not in crawler._crawl_meta(os.path.join(TMP, fn)))

local = client.get('/crawl/load?file=' + fn)
d = local.get_json()
check('load returns every row', local.status_code == 200 and d['results'] == rows)
check('load returns inlinks and reports', d['inlinks'] == {'a': ['b']} and d['reports'] == {'r': 1})
check('no compression for this machine', local.headers.get('Content-Encoding') is None
      and int(local.headers['Content-Length']) == os.path.getsize(os.path.join(TMP, fn)))

remote = client.get('/crawl/load?file=' + fn, headers={'Accept-Encoding': 'gzip, br'},
                    environ_base={'REMOTE_ADDR': '203.0.113.20'})
body = remote.data
check('gzip over the network', remote.headers.get('Content-Encoding') == 'gzip'
      and len(body) < os.path.getsize(os.path.join(TMP, fn)) / 2)
check('gzipped load is the same crawl', json.loads(gzip.decompress(body))['results'] == rows)

# A file another tool wrote, with its owner after the rows.
other = f'{int(time.time())}_other.json'
with open(os.path.join(TMP, other), 'w') as f:
    json.dump({'results': rows[:2], 'name': 'other order', 'saved_at': int(time.time()), 'pages': 2}, f)
# A save cut short by a full disk or a killed process.
broken = f'{int(time.time())}_broken.json'
with open(os.path.join(TMP, broken), 'w') as f:
    f.write('{"name": "cut", "saved_at": %d, "pages": 9, "saved_by": "x", "results": [{"url": ' % time.time())
names = {c['name']: c['pages'] for c in client.get('/crawl/list').get_json()['crawls']}
check('a file in another key order is still listed', names.get('other order') == 2)
check('a truncated file is not listed', 'cut' not in names)
resp = client.get('/crawl/load?file=' + broken)
check('a truncated file reports an error', resp.status_code == 500 and 'damaged' in resp.get_json()['error'])
check('path traversal is refused', client.get('/crawl/load?file=../app.json').status_code == 400)
check('delete works', client.post('/crawl/delete', json={'file': fn}).get_json().get('ok'))

# ── sitemap analysis ─────────────────────────────────────────────────────────
s = socket.socket()
s.bind(('127.0.0.1', 0))
port = s.getsockname()[1]
s.close()
base = f'http://127.0.0.1:{port}'
fixture_build.build(base)
httpd, _ = fixture_serve.start(port)
for label, extra in (('discovered', {}), ('given by hand', {'sitemap_url': base + '/sitemap.xml'})):
    resp = client.post('/sitemap-analyse', json={'domain': base, 'results': [], 'inlinks': {}, **extra})
    out = resp.get_json() or {}
    check(f'sitemap {label} answers 200', resp.status_code == 200)
    check(f'sitemap {label} is found and diffed', bool(out.get('sitemaps_found')) and 'reports' in out)
resp = client.post('/sitemap-analyse', json={'domain': base, 'sitemap_url': base + '/no-such.xml', 'results': []})
check('a missing sitemap is not a server error', resp.status_code == 200)

httpd.shutdown()
shutil.rmtree(TMP, ignore_errors=True)
if FAILURES:
    for f in FAILURES:
        print('FAIL: ' + f)
    print(f'{PASS}/{PASS + len(FAILURES)} saved crawl checks passed')
    sys.exit(1)
print(f'{PASS}/{PASS} saved crawl checks passed')
