#!/usr/bin/env python3
"""Turn the public PT:R game API into RSS 2.0 feeds.

Feeds: all nations and each nation, as a whole, by category and by type within a
category. site/index.html is the page for choosing among them.

  python3 ptr_rss.py                 write the feeds to ./public once
  python3 ptr_rss.py --serve 8000    also serve them at http://localhost:8000
                                            and refresh every `refresh_minutes`

Needs Python 3.9+ and no other packages. Settings are in config.json.
Requests are made one at a time with a pause between them. The first refused or
failed request ends the run, and the feeds from the previous run stay in place.
After a refusal (403 or 429) no request is made for at least two hours.

Most runs are quick: they read only the newest entries of each nation. Every
`full_read_hours` a full run reads further back, because the API sorts entries by
in-game month, so that a late entry can appear below newer ones.
"""
import argparse, functools, hashlib, html, http.server, json, os, re, sys
import threading, time, unicodedata, urllib.error, urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

API = "https://api.ptr.zanz2.dev/api"
SITE = "https://ptr.zanz2.dev"
HERE = Path(__file__).resolve().parent

# Labels as used by the "recent activity" list on the game site.
LABELS = {
    "bill_passed": "Bill passed", "bill_failed": "Bill failed",
    "bill_second_round": "Bill goes to second round",
    "election": "Election", "assembly_election": "Assembly election",
    "regional_executive_elections": "Regional executive election",
    "regional_executive_runoffs": "Regional executive runoff",
    "regional_executive_by_election_scheduled": "By-election scheduled",
    "government_expulsion": "Expelled from government",
    "government_resignation": "Resigned from government",
    "government_dismissal": "Dismissed from government",
    "government_impeachment": "Impeached",
    "government_appointed": "Government appointed",
    "hos_veto": "Veto", "hos_resigned": "Head of state resigned",
    "hos_deputy_ascended": "Deputy became head of state",
    "hos_acceded": "Ascended the throne", "hos_abdicated": "Abdicated",
    "hos_impeached": "Head of state impeached",
    "hos_deputy_impeached": "Deputy head of state impeached",
    "hos_eo_repealed_by_successor": "Executive order repealed",
    "executive_order_issued": "Executive order issued",
    "regional_decree_issued": "Regional decree issued",
    "formateur_designated": "Formateur designated",
    "formateur_revoked": "Formateur revoked",
    "figure_died": "Died", "figure_retired": "Retired",
    "confidence_partner_withdrew": "Confidence partner withdrew",
    "confidence_partner_expelled": "Confidence partner expelled",
    "confidence_partners_released": "Confidence partners released",
    "confidence_declared": "Matter of confidence declared",
    "confidence_retracted": "Matter of confidence retracted",
    "confidence_tie_voided": "Matter of confidence lapsed",
    "confidence_motion_created": "Early election motion",
    "early_election_called": "Early election called",
    "ministry_offer_accepted": "Took office", "minister_named": "Minister named",
    "deputy_designated": "Deputy designated",
    "deputy_ascended": "Deputy became head of government",
    "regional_executive_resigned": "Regional executive resigned",
    "regional_executive_appointed": "Regional executive appointed",
    "regional_appointment_confirmed": "Regional appointment confirmed",
    "regional_appointment_rejected": "Regional appointment rejected",
    "joint_list_formed": "Joint list formed",
    "joint_list_member_joined": "Joined joint list",
    "joint_list_member_left": "Left joint list",
    "joint_list_dissolved": "Joint list dissolved",
    "party_dissolved": "Party dissolved",
}
FIGURE_TYPES = {"figure_died", "figure_retired", "hos_resigned", "hos_deputy_ascended",
                "hos_impeached", "hos_deputy_impeached", "hos_acceded", "hos_abdicated"}
# Feed name, title, and the activity types it holds (exact, or a prefix ending in *).
# The first match wins. Types that match nothing appear only in the nation feeds.
CATEGORIES = [
    ("elections", "Elections", "election assembly_election regional_executive_elections "
     "regional_executive_runoffs regional_executive_by_election_scheduled hos_direct_* "
     "hos_indirect_* hos_candidate_* early_election_called confidence_motion_created"),
    ("bills", "Bills", "bill_* hos_veto"),
    ("decrees", "Decrees and executive orders",
     "executive_order_issued regional_decree_issued hos_eo_repealed_by_successor"),
    ("government", "Governments and ministers", "government_* ministry_offer_accepted "
     "minister_named deputy_* formateur_* confidence_* regional_executive_resigned "
     "regional_executive_appointed regional_appointment_*"),
    ("head-of-state", "Heads of state", "hos_*"),
    ("parties", "Parties and joint lists", "joint_list_* party_*"),
    ("people", "Deaths and retirements", "figure_*"),
    ("events", "World events", "event"),
]
# Types within a category: name, title, and the entry labels they hold. For bills the
# label is the bill type. An entry that matches nothing appears only under its category.
TYPES = {
    "elections": [
        ("parliament", "Parliament", {"Election"}),
        ("regional-assemblies", "Regional assemblies", {"Assembly election"}),
        ("regional-executives", "Regional executives", {
            "Regional executive election", "Regional executive runoff", "By-election scheduled"}),
        ("head-of-state", "Head of state", {"Head of state election"}),
        ("early", "Early election calls", {"Early election called", "Early election motion"})],
    "bills": [
        ("ordinary", "Ordinary bills", {"standard"}),
        ("constitutional", "Constitutional amendments", {"constitutional"}),
        ("cabinet", "Cabinet proposals", {"cabinet", "regional cabinet"}),
        ("motions", "Early election and impeachment motions", {
            "no confidence", "regional no confidence", "impeachment"}),
        ("vetoes", "Vetoes and overrides", {"Veto", "veto override"})],
    "decrees": [
        ("executive-orders", "Executive orders", {
            "Executive order issued", "Executive order repealed"}),
        ("regional", "Regional decrees", {"Regional decree issued"})],
    "government": [
        ("formation", "Government formation", {
            "Government appointed", "Formateur designated", "Formateur revoked"}),
        ("ministers", "Ministers and deputies taking office", {
            "Took office", "Minister named", "Deputy designated", "Deputy became head of government"}),
        ("departures", "Resignations and dismissals", {
            "Resigned from government", "Dismissed from government",
            "Expelled from government", "Impeached"}),
        ("confidence", "Confidence matters and partners", {
            "Matter of confidence declared", "Matter of confidence retracted",
            "Matter of confidence lapsed", "Confidence partner withdrew",
            "Confidence partner expelled", "Confidence partners released"}),
        ("regional", "Regional executives", {
            "Regional executive resigned", "Regional executive appointed",
            "Regional appointment confirmed", "Regional appointment rejected"})],
    "parties": [
        ("joint-lists", "Joint lists", {"Joint list formed", "Joined joint list",
                                        "Left joint list", "Joint list dissolved"}),
        ("dissolved", "Dissolved parties", {"Party dissolved"})],
    "people": [("deaths", "Deaths", {"Died"}), ("retirements", "Retirements", {"Retired"})],
}
DEFAULTS = {"nations": "all", "category_feeds_for": "all", "include_events": True,
            "items_per_nation": 50, "items_per_feed": 100, "items_in_combined_feed": 200,
            "pause_seconds": 1, "refresh_minutes": 15,
            "full_read_hours": 4, "base_url": ""}
MONTHS = ("January February March April May June July August September "
          "October November December").split()


class Stop(Exception):
    """The API refused or failed; end the run without touching the feeds."""


class Refused(Stop):
    """The API answered 403 or 429; leave it alone until the given time."""
    def __init__(self, message, until):
        super().__init__(message)
        self.until = until


class Api:
    def __init__(self, pause):
        self.pause, self.count = pause, 0

    def get(self, path):
        if self.count:
            time.sleep(self.pause)
        self.count += 1
        request = urllib.request.Request(API + path, headers={
            "User-Agent": "ptr-rss/1.0", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=30) as reply:
                return json.load(reply)
        except urllib.error.HTTPError as e:
            if e.code in (403, 429):
                after = e.headers.get("Retry-After") or ""
                wait = max(7200, int(after) if after.isdigit() else 0)
                raise Refused(f"{path} answered {e.code}",
                              datetime.now(timezone.utc) + timedelta(seconds=wait))
            raise Stop(f"{path} answered {e.code}")
        except (OSError, ValueError) as e:
            raise Stop(f"{path} failed: {e}")


def section_of(kind):
    for name, _, patterns in CATEGORIES:
        for p in patterns.split():
            if kind == p or (p.endswith("*") and kind.startswith(p[:-1])):
                return name
    return "other"


def type_of(entry):
    label = entry["category"]
    if label.startswith("Bill "):
        label = next((x[11:] for x in entry["lines"] if x.startswith("Bill type: ")), "standard")
    for name, _, labels in TYPES.get(entry["section"], []):
        if label in labels:
            return name
    return ""


def slug(name):
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")


def game_date(month):
    m = re.fullmatch(r"(\d+)-(\d\d)", month or "")
    return f"{MONTHS[int(m[2]) - 1]} {m[1]}" if m else (month or "")


def link_for(nation_id, item):
    """Same targets as the links in the site's own activity list."""
    kind, target, extra = item["event_type"], item.get("link_id"), item.get("extra") or {}
    base, region = f"{SITE}/nation/{nation_id}", extra.get("territory_id")
    if kind in FIGURE_TYPES:
        return f"{base}/political-figure/{target}"
    if kind == "assembly_election":
        return f"{base}/elections/{target}/assemblies"
    if kind in ("regional_executive_elections", "regional_executive_runoffs"):
        return f"{base}/elections/{target}/executives"
    if kind == "election" or kind.startswith(("hos_direct_", "hos_indirect_", "hos_candidate_")):
        return f"{base}/elections/{target}"
    if kind == "early_election_called" and not region:
        return f"{base}/legislature"
    if kind in ("early_election_called", "regional_executive_by_election_scheduled"):
        return f"{base}/regions/{target}/politics"
    if kind in ("regional_executive_resigned", "regional_executive_appointed"):
        return f"{base}/government?region={target}"
    if (kind.startswith(("government_", "confidence_partner", "deputy_"))
            or kind in ("ministry_offer_accepted", "minister_named")):
        if region and not kind.startswith("deputy_"):
            return f"{base}/government?region={region}&cabinet={target}"
        return f"{base}/government/{target}"
    if kind.startswith("formateur_") and extra.get("party_id"):
        return f"{base}/party/{extra['party_id']}"
    if kind.startswith("joint_list_"):
        return f"{base}/list/{target}"
    if kind == "party_dissolved":
        return f"{base}/party/{target}"
    return f"{base}/legislature/{target}"


def guid(*parts):
    return "ptr-" + hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:24]


def real_date(month, clock):
    """Count back from the game clock to the real date of an in-game month
    (approximate if the game was ever paused). Used where the API has no timestamp."""
    year, number = map(int, month.split("-"))
    ago = (clock["year"] - year) * 12 + clock["month"] - number
    tick = datetime.fromisoformat(clock["last_tick_at"].replace("Z", "+00:00"))
    return tick - timedelta(seconds=ago * clock["cadence_seconds"])


RESULTS = ("Largest party: ", "Winner: ")


def result_lines(row):
    """Winner of an election, from the world election results."""
    top, head = row.get("largest_competitor"), row.get("head_of_state")
    if top:
        text = f"Largest party: {top['name']}, {top['seats']} of {row['total_seats']} seats"
        if top.get("short_by"):
            text += f" ({top['short_by']} short of a majority)"
        return [text]
    if head and head.get("winner_figure_name"):
        text = f"Winner: {head['winner_figure_name']}"
        if head.get("winner_party_name"):
            text += f" ({head['winner_party_name']})"
        if head.get("winner_vote_pct") is not None:
            text += f", {head['winner_vote_pct']}% of the vote"
        return [text]
    return []


def activity_entry(nation, item, clock):
    kind, extra = item["event_type"], item.get("extra") or {}
    label = LABELS.get(kind)
    if not label:
        label = ("Head of state election" if kind.startswith("hos_")
                 else kind.replace("_", " ").capitalize())
    title = item.get("title") or ""
    detail = item.get("detail") or ""
    if label.startswith("Head of state election") and title.startswith("Head of state election"):
        headline = f"{title}: {detail}" if detail else title
    elif kind in ("ministry_offer_accepted", "minister_named", "government_dismissal",
                  "government_resignation", "government_expulsion", "government_impeachment",
                  "deputy_designated", "deputy_ascended") and detail:
        headline = detail                       # already a full sentence
    elif title.lower().startswith(label.lower()):
        headline = title
    else:
        headline = f"{label}: {title}"
    lines = [f"In-game date: {game_date(item.get('game_month'))}"]
    if detail and detail not in headline:
        lines.append(detail)
    if title and title not in headline:
        lines.append(title)
    if kind.startswith("bill_"):
        lines.append("Seats: {} yes, {} no, {} abstaining".format(
            *(extra.get(k) or "0" for k in ("yes", "no", "abstain"))))
        if extra.get("bill_type") not in (None, "standard"):
            lines.append("Bill type: " + extra["bill_type"].replace("_", " "))
    for key, name in (("turnout", "Turnout"), ("parties", "Parties"), ("candidates", "Candidates"),
                      ("party_name", "Party"), ("cause_of_death", "Cause of death"),
                      ("territory_name", "Region"), ("confidence_partners", "Confidence partners")):
        if extra.get(key) and str(extra[key]) not in detail:
            lines.append(f"{name}: {extra[key]}")
    if extra.get("is_roleplay") == "true":
        lines.append("Roleplay")
    # Names can be edited later, so the identity rests on ids wherever they exist.
    identity = [nation["id"], kind, item.get("link_id"), item.get("game_month")]
    identity += [extra.get(k) for k in ("figure_id", "party_id", "round_number", "territory_id")]
    if kind in ("ministry_offer_accepted", "minister_named", "government_impeachment"):
        identity.append(title if kind != "government_impeachment" else detail)
    return {"nation": nation["name"], "title": headline, "lines": lines, "category": label,
            "section": section_of(kind),
            "link": link_for(nation["id"], item), "guid": guid(*identity),
            "date": (datetime.fromisoformat(item["timestamp"].replace("Z", "+00:00"))
                     if item.get("timestamp") else real_date(item["game_month"], clock))}


def event_entry(event, clock):
    lines = [f"In-game date: {game_date(event['fired_at_game_month'])}"]
    if event.get("type_name"):
        lines.append(f"Type: {event['type_name']}")
    lines += [p for p in (event.get("story") or "").splitlines() if p.strip()]
    return {"nation": event.get("nation_name") or "World", "title": f"Event: {event['title']}",
            "lines": lines, "category": "Event", "section": "events", "link": f"{SITE}/world/events",
            "guid": guid("event", event["id"]),
            "date": real_date(event["fired_at_game_month"], clock)}


def clean(text):
    """Drop characters that XML 1.0 does not allow."""
    return re.sub("[^\t\n\r\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "", text)


def rss(title, link, description, entries, show_nation, self_url):
    entries = sorted(entries, key=lambda e: (e["date"], e["guid"]), reverse=True)
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">', "<channel>",
           f"<title>{escape(title)}</title>", f"<link>{escape(link)}</link>",
           f"<description>{escape(description)}</description>", "<language>en</language>"]
    if self_url:
        out.append(f'<atom:link href={quoteattr(self_url)} rel="self" type="application/rss+xml"/>')
    if entries:   # newest entry, not "now", so that an unchanged feed is an unchanged file
        out.append(f"<lastBuildDate>{format_datetime(entries[0]['date'])}</lastBuildDate>")
    for e in entries:
        headline = f"{e['nation']}: {e['title']}" if show_nation else e["title"]
        body = "".join(f"<p>{html.escape(line)}</p>" for line in e["lines"])
        out += ["<item>", f"<title>{escape(clean(headline))}</title>",
                f"<link>{escape(e['link'])}</link>",
                f'<guid isPermaLink="false">{e["guid"]}</guid>',
                f"<pubDate>{format_datetime(e['date'])}</pubDate>",
                f"<category>{escape(e['category'])}</category>",
                f"<description>{escape(clean(body))}</description>", "</item>"]
    return "\n".join(out + ["</channel>", "</rss>", ""])


def newest(entries, limit=None):
    return sorted(entries, key=lambda e: (e["date"], e["guid"]), reverse=True)[:limit]


def load_archive(path):
    """Entries by guid, and the state kept between runs."""
    saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    state = saved if isinstance(saved, dict) else {"entries": saved}
    entries = state.pop("entries", [])
    for e in entries:
        e["date"] = datetime.fromisoformat(e["date"])
    return {e["guid"]: e for e in entries}, state


def save_archive(path, entries, state):
    entries = [{**e, "date": e["date"].isoformat()} for e in newest(entries)]
    write_file(path, json.dumps({**state, "entries": entries}, ensure_ascii=False, indent=0) + "\n")


def write_file(path, text):
    part = path.with_name(path.name + ".part")
    part.write_text(text, encoding="utf-8")
    os.replace(part, path)


def read_api(api, config, archive, state, now):
    """Read what is new into `archive`; return the followed nations and the game clock."""
    full = (not state.get("full_read") or now - datetime.fromisoformat(state["full_read"])
            >= timedelta(hours=config["full_read_hours"]))
    if full:
        state["nations"] = [{k: n.get(k) for k in ("id", "name", "continent")}
                            for n in sorted(api.get("/nations"), key=lambda n: n["name"])]
        state["full_read"] = now.isoformat(timespec="seconds")
    nations = state["nations"]
    known = {n["name"].lower() for n in nations}
    wanted = known if config["nations"] == "all" else {w.lower() for w in config["nations"]}
    for name in sorted(wanted - known):
        print(f"note: '{name}' is not in the game API yet, skipped", file=sys.stderr)
    nations = [n for n in nations if n["name"].lower() in wanted]
    clock = api.get("/game-time")

    new_votes = []
    for n in nations:
        seen = any(e["nation"] == n["name"] for e in archive.values())
        size = config["items_per_nation"] if full or not seen else 10
        for page in range(4):                       # stops at the first page with a known entry
            reply = api.get(f"/nations/{n['id']}/recent-activity?limit={size}&offset={page * size}")
            entries = [activity_entry(n, item, clock) for item in reply["items"]]
            old = [archive.get(e["guid"]) for e in entries]
            for entry, before in zip(entries, old):
                if before:                          # keep a result found earlier
                    entry["lines"] += [x for x in before["lines"] if x.startswith(RESULTS)
                                       and x not in entry["lines"]]
                elif entry["category"] in ("Election", "Head of state election"):
                    new_votes.append(entry)
                archive[entry["guid"]] = entry
            if any(old) or (page + 1) * size >= reply["total"]:
                break

    if full or new_votes:
        found = {}                                  # page 0 holds the newest two game years
        for row in api.get("/world/elections/results?page=0")["rows"]:
            election = row.get("election") or row.get("head_of_state") or {}
            found[f"/elections/{election.get('election_id')}"] = result_lines(row)
        for entry in archive.values():
            if entry["category"] == "Election" or "elected in" in entry["title"] \
                    or entry["title"].endswith(" elected"):
                lines = found.get("/elections/" + entry["link"].rsplit("/", 1)[-1], [])
                if entry["section"] == "elections" and lines:
                    entry["lines"] = [x for x in entry["lines"] if not x.startswith(RESULTS)] + lines
    if config["include_events"]:
        names = {n["name"] for n in nations} | {"World"}
        for event in api.get(f"/events/firings?limit={50 if full else 5}"):
            entry = event_entry(event, clock)
            if entry["nation"] in names:
                archive.setdefault(entry["guid"], entry)
    return nations, clock


def build(config, out_dir, archive_path):
    config = {**DEFAULTS, **config}
    api = Api(max(1, config["pause_seconds"]))
    archive, state = load_archive(archive_path)
    now = datetime.now(timezone.utc)
    if state.get("wait_until") and now < datetime.fromisoformat(state["wait_until"]):
        print(f"the API refused an earlier run; no requests until {state['wait_until']}")
        return
    try:
        nations, clock = read_api(api, config, archive, state, now)
    except Refused as e:
        archive, state = load_archive(archive_path)     # drop what this run changed
        state["wait_until"] = e.until.isoformat(timespec="seconds")
        save_archive(archive_path, archive.values(), state)
        print(f"stopped: {e}; no requests until {state['wait_until']}")
        return
    state.pop("wait_until", None)
    detailed = ({n["name"].lower() for n in nations} if config["category_feeds_for"] == "all"
                else {name.lower() for name in config["category_feeds_for"]})
    names = {n["name"] for n in nations}

    # Entries are kept between runs, so that a rare type is not pushed out by a busy one.
    keep, groups = [], {}
    for e in archive.values():
        groups.setdefault((e["nation"], e["section"], type_of(e)), []).append(e)
    for group in groups.values():
        keep += newest(group, config["items_per_feed"])
    shown = [e for e in keep if e["nation"] in names | {"World"}
             and (config["include_events"] or e["section"] != "events")]

    base = config["base_url"].rstrip("/")
    files, feeds = {}, []

    def add(name, title, link, description, entries, show_nation, limit, listed=True):
        file = f"{name}.xml"
        url = f"{base}/{file}" if base else ""
        files[file] = rss(title, link, description, newest(entries, limit), show_nation, url)
        if listed:                              # types are left out of feeds.opml
            feeds.append((title, url or file, link))

    def add_categories(prefix, place, link, entries, show_nation):
        for key, title, _ in CATEGORIES:
            own = [e for e in entries if e["section"] == key]
            add(f"{prefix}-{key}", f"PT:R: {place}, {title}", link,
                f"{title}: {place}", own, show_nation, limit)
            for name, sub, _ in TYPES.get(key, []):
                add(f"{prefix}-{key}-{name}", f"PT:R: {place}, {title}: {sub}", link,
                    f"{title}, {sub}: {place}", [e for e in own if type_of(e) == name],
                    show_nation, limit, listed=False)

    limit = config["items_per_feed"]
    add("all", "PT:R: all nations", SITE, "Recent activity in every followed nation",
        shown, True, config["items_in_combined_feed"])
    add_categories("global", "all nations", SITE, shown, True)
    for n in sorted(nations, key=lambda n: n["name"].lower() not in detailed):
        name, link = n["name"], f"{SITE}/nation/{n['id']}"
        own = [e for e in shown if e["nation"] == name]
        add(slug(name), f"PT:R: {name}", link, f"Recent activity in {name}", own, False, limit)
        if name.lower() in detailed:
            add_categories(slug(name), name, link, own, False)
    files["feeds.opml"] = "\n".join(
        ['<?xml version="1.0" encoding="UTF-8"?>', '<opml version="2.0">',
         "<head><title>PT:R feeds</title></head>", "<body>"]
        + [f"<outline type=\"rss\" text={quoteattr(t)} xmlUrl={quoteattr(u)} htmlUrl={quoteattr(l)}/>"
           for t, u, l in feeds] + ["</body>", "</opml>", ""])
    # Data for the page: what can be chosen, and the newest entries of every kind.
    files["feeds.json"] = json.dumps({
        "checked": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "game_month": game_date(clock["month_str"]),
        "nations": [{"name": n["name"], "slug": slug(n["name"]), "continent": n.get("continent") or "Other"}
                    for n in nations if n["name"].lower() in detailed],
        "topics": [{"slug": key, "title": title,
                    "types": [{"slug": name, "title": sub} for name, sub, _ in TYPES.get(key, [])]}
                   for key, title, _ in CATEGORIES],
        "latest": [{"nation": e["nation"], "topic": e["section"], "type": type_of(e), "title": e["title"],
                    "link": e["link"], "date": e["date"].isoformat()}
                   for e in newest([e for g in groups.values() for e in newest(g, 10)])
                   if e["nation"] in names],
    }, ensure_ascii=False)
    files["index.html"] = (HERE / "site" / "index.html").read_text(encoding="utf-8")

    out_dir.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():            # reached only if every request succeeded
        write_file(out_dir / name, text)
    save_archive(archive_path, keep, state)
    print(f"{len(files) - 3} feeds, {len(shown)} entries, {api.count} requests")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", type=Path, default=HERE / "public")
    parser.add_argument("--archive", type=Path, default=HERE / "archive.json")
    parser.add_argument("--serve", type=int, metavar="PORT")
    args = parser.parse_args()
    config = DEFAULTS | json.loads((HERE / "config.json").read_text(encoding="utf-8"))
    config["base_url"] = os.environ.get("FEED_BASE_URL") or config["base_url"]
    if not args.serve:
        try:
            build(config, args.out, args.archive)
        except Stop as e:
            sys.exit(f"stopped: {e}")
        return
    config["base_url"] = config["base_url"] or f"http://localhost:{args.serve}"
    args.out.mkdir(parents=True, exist_ok=True)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(args.out))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", args.serve), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"serving http://localhost:{args.serve}/all.xml, Ctrl+C to stop")
    try:
        while True:
            try:
                build(config, args.out, args.archive)
            except (Stop, OSError) as e:
                print(f"stopped until the next refresh: {e}", file=sys.stderr)
            time.sleep(max(5, config["refresh_minutes"]) * 60)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
