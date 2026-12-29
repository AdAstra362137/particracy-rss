# PT:R feeds

RSS feeds of political events in PT:R, with a page for choosing countries and topics. Unofficial. The data comes from the public API of the game site, https://ptr.zanz2.dev.

A GitHub workflow reads the API about every 15 minutes and publishes the page and the feeds with GitHub Pages. Visitors read only the published files, so the number of visitors does not affect the load on the game site.

## Publishing

1. Make the repository public (Settings, General, Change repository visibility).
2. In Settings, Pages, set Source to "GitHub Actions".
3. In Actions, "Update feeds", press "Run workflow".

The page is then at `https://<owner>.github.io/<repository>/`.

## Feeds

| File | Contents |
|---|---|
| `all.xml` | Everything, all nations |
| `global-<category>.xml` | One category, all nations |
| `<nation>-<category>.xml` | One category in one nation, for example `yerrawa-bills.xml` |
| `<nation>-<category>-<type>.xml`, `global-<category>-<type>.xml` | One type within a category, for example `yerrawa-elections-parliament.xml`. The types are listed under `TYPES` in the script |
| `<nation>.xml` | Everything in one nation, for example `yerrawa.xml` |

| Category | Contents |
|---|---|
| `elections` | Parliament, assembly, regional executive and head-of-state elections; early elections |
| `bills` | Bills passed or failed, vetoes. Cabinet proposals are bills too |
| `decrees` | Executive orders and regional decrees |
| `government` | Governments, ministers, deputies, formateurs, confidence matters, regional executives |
| `head-of-state` | Resignation, succession, accession, abdication, impeachment |
| `parties` | Joint lists, dissolved parties |
| `people` | Deaths and retirements |
| `events` | World events |

## Running it locally

Needs Python 3.9 or newer and nothing else.

    python3 ptr_rss.py --serve 8000

The page is then at http://localhost:8000/.

## Settings (config.json)

- `nations`: `"all"`, or a list such as `["Yerrawa", "Luthori"]`. A listed nation that is not in the API is skipped until it appears.
- `category_feeds_for`: `"all"`, or a list of the nations that get a feed per category and appear on the page.
- `include_events`: include world events.
- `items_per_nation`: activity entries read per nation in a full run.
- `items_per_feed`, `items_in_combined_feed`: feed length.
- `pause_seconds`: pause between requests, at least 1.
- `refresh_minutes`: used only with `--serve`. On GitHub, the schedule is in `.github/workflows/feeds.yml`.
- `full_read_hours`: how often a run reads further back than the newest 10 entries per nation.
- `base_url`: public address of the feeds, if they are hosted elsewhere.

## Limits

- One run makes about 20 requests, one at a time. It stops at the first refusal or error, and the previous feeds stay in place. After a refusal (403 or 429) no request is made for at least two hours.
- GitHub often starts scheduled runs late, so the interval is not exact.
- Older entries are kept in `archive.json`, next to the script. Deleting it only shortens the feeds.
- World events, and a few activity entries, have no real date in the API. Their date is counted back from the game clock and is approximate.
- An entry's text can change after publication (for example when a party is renamed); most readers keep it as the same entry.
