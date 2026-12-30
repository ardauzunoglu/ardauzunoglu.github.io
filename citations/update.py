#!/usr/bin/env python3
"""Refresh the citation data behind pubs/index.html.

  python3 citations/update.py            look for new citations, then rebuild the page
  python3 citations/update.py --offline  only rebuild the page from the saved files

Uses the standard library only. If a source fails, nothing is written. See README.md.
"""
import csv
import datetime
import difflib
import html
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
PAPERS = HERE / 'papers.json'
CITATIONS = HERE / 'citations.csv'
REVIEW = HERE / 'review.csv'
PAGE = HERE.parent / 'pubs' / 'index.html'

CITATION_FIELDS = ['cites', 'title', 'year', 'link', 'also']
REVIEW_FIELDS = ['cites', 'title', 'year', 'link', 'looks_like', 'decision', 'also']
DECISIONS = {'', 'new', 'same', 'ignore'}
SIMILAR = 0.85
RETRY_WAITS = [5, 15, 30, 60, 90]


class UpdateError(Exception):
    pass


# --- Matching ----------------------------------------------------------------

def normalize(title):
    text = unicodedata.normalize('NFKD', title).lower()
    return ' '.join(re.sub(r'[^\w\s]|_', ' ', text).split())


def arxiv_id(text):
    match = re.search(r'(?:arxiv\.org/(?:abs|pdf|html)/|10\.48550/arxiv\.)(\d{4}\.\d{4,5})', text or '', re.I)
    return match.group(1) if match else None


def link_key(link):
    if arxiv_id(link):
        return 'arxiv:' + arxiv_id(link)
    match = re.match(r'https?://(?:dx\.)?doi\.org/(.+)', link or '', re.I)
    if match:
        return 'doi:' + match.group(1).lower()
    return 'url:' + link if link else None


def keys_of(row):
    keys = {'title:' + normalize(row['title'])}
    keys.update(key for key in row['also'].split('|') if key)
    if link_key(row['link']):
        keys.add(link_key(row['link']))
    return keys


def arxiv_keys(row):
    return {key for key in keys_of(row) if key.startswith('arxiv:')}


def looks_alike(one, two):
    """Similar titles that are not provably different papers."""
    ids_one, ids_two = arxiv_keys(one), arxiv_keys(two)
    if ids_one and ids_two and not ids_one & ids_two:
        return False
    a, b = sorted((normalize(one['title']), normalize(two['title'])), key=len)
    if len(a.split()) >= 4 and b.startswith(a + ' '):
        return True
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= SIMILAR


def absorb(row, other):
    """Remember every ID and title the other record uses, and fill blanks."""
    row['link'] = row['link'] or other['link']
    row['year'] = row['year'] or other['year']
    known = {'title:' + normalize(row['title']), link_key(row['link'])}
    row['also'] = '|'.join(sorted((keys_of(row) | keys_of(other)) - known))


def make_record(cites, title, year, arxiv=None, doi=None, url=''):
    title = ' '.join(html.unescape(re.sub(r'<[^>]+>', '', title or '')).split())
    if not normalize(title):
        return None
    doi = re.sub(r'^https?://(dx\.)?doi\.org/', '', doi or '', flags=re.I).lower()
    arxiv = arxiv or arxiv_id(doi)
    if arxiv_id(doi):
        doi = ''
    if arxiv:
        link, year = 'https://arxiv.org/abs/' + arxiv, '20' + arxiv[:2]
    elif doi:
        link = 'https://doi.org/' + doi
    else:
        link = url if url.startswith('https://') else ''
    row = {'cites': cites, 'title': title, 'year': str(year or ''), 'link': link, 'also': ''}
    if arxiv and doi:
        row['also'] = 'doi:' + doi
    return row


# --- Sources -----------------------------------------------------------------

def request_json(name, url, body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    headers = {'Content-Type': 'application/json', 'User-Agent': 'citation-updater', **(headers or {})}
    problem = ''
    for wait in [0] + RETRY_WAITS:
        time.sleep(wait)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=60) as reply:
                return json.load(reply)
        except urllib.error.HTTPError as error:
            problem = f'HTTP {error.code}'
            if error.code != 429 and error.code < 500:
                break
        except (OSError, ValueError) as error:
            problem = type(error).__name__
        print(f'{name}: {problem}')
    raise UpdateError(f'{name} failed ({problem})')


def from_openalex(papers):
    records = []
    for paper in papers:
        if not paper['openalex']:
            continue
        cursor = '*'
        while cursor:
            query = {'filter': 'cites:' + '|'.join(paper['openalex']), 'per-page': 200, 'cursor': cursor,
                     'select': 'id,title,publication_year,doi,locations'}
            if os.environ.get('OPENALEX_API_KEY'):
                query['api_key'] = os.environ['OPENALEX_API_KEY']
            reply = request_json('OpenAlex', 'https://api.openalex.org/works?' + urllib.parse.urlencode(query))
            for work in reply['results']:
                urls = [place.get('landing_page_url') or '' for place in work.get('locations') or []]
                arxiv = next((arxiv_id(url) for url in urls if arxiv_id(url)), None)
                records.append(make_record(paper['arxiv'], work['title'], work['publication_year'], arxiv,
                                           work['doi'], next((url for url in urls if url), '')))
            cursor = reply['meta'].get('next_cursor') if reply['results'] else None
    return records


def from_semantic_scholar(papers):
    wanted = [(paper, key) for paper in papers for key in paper['semantic_scholar']]
    headers = {}
    if os.environ.get('SEMANTIC_SCHOLAR_API_KEY'):
        headers['x-api-key'] = os.environ['SEMANTIC_SCHOLAR_API_KEY']
    reply = request_json(
        'Semantic Scholar',
        'https://api.semanticscholar.org/graph/v1/paper/batch'
        '?fields=citations.title,citations.year,citations.externalIds,citations.url',
        {'ids': [key for _, key in wanted]}, headers)
    if len(reply) != len(wanted):
        raise UpdateError('Semantic Scholar returned an unexpected reply')
    records = []
    for (paper, key), result in zip(wanted, reply):
        if result is None:
            print(f'Semantic Scholar: no record for {key}')
            continue
        for work in result['citations'] or []:
            ids = work.get('externalIds') or {}
            records.append(make_record(paper['arxiv'], work['title'], work['year'], ids.get('ArXiv'),
                                       ids.get('DOI'), work.get('url') or ''))
    return records


# --- Merging -----------------------------------------------------------------

def apply_decisions(citations, review):
    waiting = []
    for row in review:
        decision = row['decision'].strip().lower()
        if decision not in DECISIONS:
            raise UpdateError(f'review.csv: unknown decision "{decision}"')
        if decision == 'new':
            citations.append({field: row[field] for field in CITATION_FIELDS})
        elif decision == 'same':
            match = next((c for c in citations if c['cites'] == row['cites'] and c['title'] == row['looks_like']), None)
            if not match:
                raise UpdateError(f'review.csv: no saved citation is titled "{row["looks_like"]}"')
            absorb(match, row)
        else:
            waiting.append(row)
    return waiting


def merge(citations, review, records):
    added, flagged = 0, 0
    for record in records:
        if record is None or 'arxiv:' + record['cites'] in keys_of(record):
            continue
        keys = keys_of(record)
        group = [row for row in citations if row['cites'] == record['cites']]
        match = next((row for row in group if keys & keys_of(row)), None)
        if match:
            absorb(match, record)
            continue
        held = next((row for row in review if row['cites'] == record['cites'] and keys & keys_of(row)), None)
        if held:
            absorb(held, record)
            continue
        similar = next((row for row in group if looks_alike(record, row)), None)
        if similar:
            review.append({**record, 'looks_like': similar['title'], 'decision': ''})
            flagged += 1
        else:
            citations.append(record)
            added += 1
    return added, flagged


# --- Page --------------------------------------------------------------------

def replace_block(page, name, content):
    pattern = re.compile(rf'(<!-- {name}_START -->\n).*?([ \t]*<!-- {name}_END -->)', re.S)
    page, count = pattern.subn(lambda match: match.group(1) + content + match.group(2), page)
    if count != 1:
        raise UpdateError(f'pubs/index.html: {name} markers not found')
    return page


def render_tracker(counts, years):
    h_index = sum(count > rank for rank, count in enumerate(sorted(counts, reverse=True)))
    lines = ['          <dl class="cite-stats">']
    for label, value in (('citations', sum(counts)), ('h-index', h_index), ('i10-index', sum(c >= 10 for c in counts))):
        lines.append(f'            <div><dt>{label}</dt><dd>{value}</dd></div>')
    lines += ['          </dl>', '          <ol class="cite-years" aria-label="Citations per year">']
    for year in range(min(years), max(years) + 1) if years else []:
        height = max(2, round(72 * years[year] / max(years.values()))) if years[year] else 0
        lines.append(f'            <li><span class="cite-bar-value">{years[year]}</span>'
                     f'<span class="cite-bar" style="height: {height}px"></span>'
                     f'<span class="cite-bar-year">{year}</span></li>')
    return '\n'.join(lines + ['          </ol>']) + '\n'


def render_citation(row):
    title = html.escape(row['title'], quote=False)
    if row['link'].startswith('https://'):
        title = f'<a href="{html.escape(row["link"])}" target="_blank" rel="noreferrer">{title}</a>'
    year = f' <span>{html.escape(row["year"])}</span>' if row['year'] else ''
    return f'              <li>{title}{year}</li>\n'


def render_paper(paper, rows):
    rows = sorted(rows, key=lambda row: (-int(row['year'] or 0), row['title'].lower()))
    list_id = 'cites-' + paper['arxiv'].replace('.', '-')
    authors = ', '.join(f'<strong>{name}</strong>' if name == 'Arda Uzunoglu' else html.escape(name, quote=False)
                        for name in paper['authors'])
    note = f' ({paper["note"]})' if paper['note'] else ''
    return f'''          <article class="pub-entry" data-citations="{len(rows)}">
            <a class="paper-title" href="https://arxiv.org/abs/{paper['arxiv']}" target="_blank" rel="noreferrer">{paper['title_html']}</a>
            <p class="paper-authors">{authors}</p>
            <p class="paper-venue"><em>{paper['venue']}</em>{note}<span class="sep">/</span><button class="cite-toggle" type="button" aria-expanded="false" aria-controls="{list_id}">cit: {len(rows)}</button></p>
            <ul class="cite-list" id="{list_id}" aria-label="Papers citing this work" hidden>
{''.join(map(render_citation, rows))}            </ul>
          </article>
'''


def render_page(page, papers, citations, today):
    groups = [[row for row in citations if row['cites'] == paper['arxiv']] for paper in papers]
    years = Counter(int(row['year']) for row in citations if row['year'])
    page = replace_block(page, 'TRACKER', render_tracker([len(group) for group in groups], years))
    page = replace_block(page, 'PUBS', ''.join(map(render_paper, papers, groups)))
    if today:
        stamp = f'<time datetime="{today.isoformat()}">{today:%B} {today.day}, {today.year}</time>'
        page, count = re.subn(r'(Last updated on )<time .*?</time>', lambda m: m.group(1) + stamp, page)
        if count != 1:
            raise UpdateError('pubs/index.html: "Last updated on" not found')
    return page


# --- Main --------------------------------------------------------------------

def read_csv(path):
    with path.open(encoding='utf-8-sig', newline='') as file:
        return [{key: value or '' for key, value in row.items()} for row in csv.DictReader(file)]


def write_csv(path, fields, rows):
    with path.open('w', encoding='utf-8', newline='') as file:
        writer = csv.DictWriter(file, fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def main():
    offline = '--offline' in sys.argv[1:]
    papers = json.loads(PAPERS.read_text(encoding='utf-8'))
    citations, review = read_csv(CITATIONS), read_csv(REVIEW)
    unknown = {row['cites'] for row in citations + review} - {paper['arxiv'] for paper in papers}
    if unknown:
        raise UpdateError(f'not in papers.json: {", ".join(sorted(unknown))}')

    review = apply_decisions(citations, review)
    today = None
    if not offline:
        # Both sources must answer before anything is saved.
        found = {'OpenAlex': from_openalex(papers), 'Semantic Scholar': from_semantic_scholar(papers)}
        for name, records in found.items():
            if not records:
                raise UpdateError(f'{name} returned no citations at all')
            print(f'{name}: {len(records)} citations listed')
        added, flagged = merge(citations, review, [record for records in found.values() for record in records])
        print(f'{added} new, {flagged} put aside in review.csv')
        today = datetime.datetime.now(datetime.timezone.utc).date()

    page = render_page(PAGE.read_text(encoding='utf-8'), papers, citations, today)
    write_csv(CITATIONS, CITATION_FIELDS, citations)
    write_csv(REVIEW, REVIEW_FIELDS, review)
    PAGE.write_text(page, encoding='utf-8')
    print(f'{len(citations)} citations in total')


if __name__ == '__main__':
    try:
        main()
    except UpdateError as error:
        sys.exit(f'Nothing was changed: {error}')
