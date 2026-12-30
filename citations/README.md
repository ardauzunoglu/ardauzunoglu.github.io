# Citation updates

Every Monday, `.github/workflows/citations.yml` runs `update.py`. It asks OpenAlex and Semantic Scholar who cites the papers in `papers.json`, adds new citations to `citations.csv`, and rebuilds the lists, totals, chart and date in `pubs/index.html`. If either source fails, nothing changes and the run is marked as failed.

To run it now: GitHub > Actions > Update citations > Run workflow.

Don't edit between the `TRACKER` and `PUBS` markers in `pubs/index.html`: that part is overwritten.

## By hand
- **Citation only on Google Scholar:** Scholar can't be checked automatically. Add a row to `citations.csv` with `cites` (arXiv ID of the cited paper), `title`, `year` and `link`. Leave `also` empty.
- **Possible duplicates:** new titles that resemble a saved one wait in `review.csv` and are not counted. Fill in `decision`, and the next run applies it:
  - `same`: it is the paper in `looks_like`
  - `new`: it is a different paper, so count it
  - `ignore`: never count it
- **Removing a wrong citation:** move its row from `citations.csv` to `review.csv` with `ignore`. If you only delete it, the next run may add it again.
- **New paper of yours:** add it to `papers.json`, newest first. `openalex` takes its OpenAlex work IDs (may be empty), `semantic_scholar` its IDs there, such as `ARXIV:2611.03617`.

`python3 citations/update.py --offline` rebuilds the page after hand edits without looking for new citations.

## API keys (optional)
Free keys make failed runs less likely. Save them under Settings > Secrets and variables > Actions as `OPENALEX_API_KEY` and `SEMANTIC_SCHOLAR_API_KEY`.
