#!/usr/bin/env python3
"""Fetch current operating lift, run, and terrain status for all 36 SnowLine resorts.

Parses OnTheSnow's /skireport pages (HTML summary cards + schema.org JSON-LD)
and maps each resort to its official mountain report URL. Zero API keys required.
"""

from __future__ import annotations

import concurrent.futures
import datetime as dt
import html as html_lib
import json
import re
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INDEX_HTML = ROOT / "index.html"
OUT_PATH = ROOT / "terrain.json"

ONTHESNOW_SLUGS: dict[str, str] = {
    "vail": "colorado/vail",
    "breck": "colorado/breckenridge",
    "keystone": "colorado/keystone",
    "beaver": "colorado/beaver-creek",
    "cb": "colorado/crested-butte-mountain-resort",
    "telluride": "colorado/telluride",
    "parkcity": "utah/park-city-mountain-resort",
    "heavenly": "california/heavenly-mountain-resort",
    "whistler": "british-columbia/whistler-blackcomb",
    "stevens": "washington/stevens-pass-resort",
    "stowe": "vermont/stowe-mountain-resort",
    "aspen": "colorado/aspen-snowmass",
    "jackson": "wyoming/jackson-hole",
    "bigsky": "montana/big-sky-resort",
    "alta": "utah/alta-ski-area",
    "snowbird": "utah/snowbird",
    "steamboat": "colorado/steamboat",
    "winterpark": "colorado/winter-park-resort",
    "copper": "colorado/copper-mountain-resort",
    "abasin": "colorado/arapahoe-basin-ski-area",
    "mammoth": "california/mammoth-mountain-ski-area",
    "palisades": "california/palisades-tahoe",
    "taos": "new-mexico/taos-ski-valley",
    "sunvalley": "idaho/sun-valley",
    "crystal": "washington/crystal-mountain-wa",
    "killington": "vermont/killington-resort",
    "sunshine": "alberta/banff-sunshine",
    "louise": "alberta/lake-louise",
    "revelstoke": "british-columbia/revelstoke-mountain",
    "jay": "vermont/jay-peak",
    "bolton": "vermont/bolton-valley",
    "mission": "washington/mission-ridge",
    "whitepass": "washington/white-pass",
    "brundage": "idaho/brundage-mountain-resort",
    "sunlight": "colorado/sunlight-mountain-resort",
    "castle": "alberta/castle-mountain",
}

OFFICIAL_URLS: dict[str, str] = {
    "vail": "https://www.vail.com/the-mountain/mountain-conditions/terrain-and-lift-status.aspx",
    "breck": "https://www.breckenridge.com/the-mountain/mountain-conditions/terrain-and-lift-status.aspx",
    "keystone": "https://www.keystoneresort.com/the-mountain/mountain-conditions/terrain-and-lift-status.aspx",
    "beaver": "https://www.beavercreek.com/the-mountain/mountain-conditions/terrain-and-lift-status.aspx",
    "cb": "https://www.skicb.com/the-mountain/mountain-conditions/terrain-and-lift-status.aspx",
    "telluride": "https://tellurideskiresort.com/snow-report/",
    "parkcity": "https://www.parkcitymountain.com/the-mountain/mountain-conditions/terrain-and-lift-status.aspx",
    "heavenly": "https://www.skiheavenly.com/the-mountain/mountain-conditions/terrain-and-lift-status.aspx",
    "whistler": "https://www.whistlerblackcomb.com/the-mountain/mountain-conditions/terrain-and-lift-status.aspx",
    "stevens": "https://www.stevenspass.com/the-mountain/mountain-conditions/terrain-and-lift-status.aspx",
    "stowe": "https://www.stowe.com/the-mountain/mountain-conditions/terrain-and-lift-status.aspx",
    "aspen": "https://www.aspensnowmass.com/four-mountains/snowmass/mountain-conditions",
    "jackson": "https://www.jacksonhole.com/mountain-report",
    "bigsky": "https://bigskyresort.com/current-conditions",
    "alta": "https://www.alta.com/lift-terrain-status",
    "snowbird": "https://www.snowbird.com/mountain-report/",
    "steamboat": "https://www.steamboat.com/the-mountain/mountain-conditions",
    "winterpark": "https://www.winterparkresort.com/the-mountain/mountain-report",
    "copper": "https://www.coppercolorado.com/the-mountain/conditions-weather/snow-report",
    "abasin": "https://www.arapahoebasin.com/snow-report/",
    "mammoth": "https://www.mammothmountain.com/on-the-mountain/mountain-report",
    "palisades": "https://www.palisadestahoe.com/mountain-information/mountain-report",
    "taos": "https://www.skitaos.com/mountain/weather-snow-report",
    "sunvalley": "https://www.sunvalley.com/mountain-report",
    "crystal": "https://www.crystalmountainresort.com/the-mountain/mountain-report",
    "killington": "https://www.killington.com/the-mountain/conditions-weather/current-conditions-weather",
    "sunshine": "https://www.skibanff.com/conditions",
    "louise": "https://www.skilouise.com/snow-conditions/",
    "revelstoke": "https://www.revelstokemountainresort.com/mountain/conditions/",
    "jay": "https://jaypeakresort.com/skiing-riding/snow-report-maps/snow-report",
    "bolton": "https://www.boltonvalley.com/winter/trail-maps-snow-reports/",
    "mission": "https://www.missionridge.com/mountain-report",
    "whitepass": "https://skiwhitepass.com/snow-report",
    "brundage": "https://brundage.com/on-the-mountain/snow-report/",
    "sunlight": "https://sunlightmtn.com/the-mountain/snow-report",
    "castle": "https://www.skicastle.ca/snow-report/",
}

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"


def load_resorts() -> list[dict]:
    html = INDEX_HTML.read_text(encoding="utf-8")
    m = re.search(r"const\s+RESORT_ROWS\s*=\s*(\[\[.*?\]\]);", html, re.S)
    if not m:
        raise RuntimeError("Could not find RESORT_ROWS in index.html")
    rows = json.loads(m.group(1))
    return [{"id": r[0], "name": r[1], "region": r[2]} for r in rows]


def fetch_html(url: str, timeout: int = 12, retries: int = 2) -> str:
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", "replace")
        except Exception as exc:
            last = exc
            if attempt < retries:
                time.sleep(0.5 * (attempt + 1))
    raise last  # type: ignore[misc]


def parse_pair(html: str, label: str) -> tuple[int | None, int | None]:
    # Matches HTML card like >Lifts Open</div><div ...><span>7 / 33</span>
    m = re.search(rf">{re.escape(label)}</div>\s*<div[^>]*>\s*<span>([^<]+)</span>", html, re.I)
    if not m:
        return None, None
    txt = html_lib.unescape(m.group(1)).replace(",", "").strip()
    pm = re.match(r"(\d+)\s*/\s*(\d+)", txt)
    if pm:
        return int(pm.group(1)), int(pm.group(2))
    sm = re.match(r"(\d+)", txt)
    if sm:
        return int(sm.group(1)), None
    return None, None


def parse_single_int(html: str, label: str) -> int | None:
    m = re.search(rf">{re.escape(label)}</div>\s*<div[^>]*>\s*<span>([^<]+)</span>", html, re.I)
    if not m:
        return None
    txt = html_lib.unescape(m.group(1)).replace(",", "").strip()
    sm = re.match(r"(\d+)", txt)
    return int(sm.group(1)) if sm else None


def parse_resort(resort: dict) -> tuple[str, dict]:
    rid = resort["id"]
    slug = ONTHESNOW_SLUGS[rid]
    report_url = f"https://www.onthesnow.com/{slug}/skireport"
    official_url = OFFICIAL_URLS.get(rid, report_url)

    html = fetch_html(report_url)

    # Extract JSON-LD PropertyValue pairs
    props: dict[str, object] = {}
    for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
        try:
            data = json.loads(block)
        except Exception:
            continue
        if isinstance(data, dict):
            for pv in data.get("additionalProperty") or []:
                if isinstance(pv, dict) and pv.get("name"):
                    props[str(pv["name"])] = pv.get("value")

    # Parse Next.js RSC JSON payload first (unescape \" -> ")
    unesc = html.replace('\\"', '"')
    rsc_int = lambda val: int(val) if val and val != "null" else None

    lifts_open = lifts_total = None
    runs_open = pct_open = runs_total = None
    acres_open = None

    lm_rsc = re.search(r'"lifts":\{"open":(\d+|null),"total":(\d+|null)', unesc)
    if lm_rsc:
        lifts_open, lifts_total = rsc_int(lm_rsc.group(1)), rsc_int(lm_rsc.group(2))

    rm_rsc = re.search(r'"runs":\{"open":(\d+|null),"openPercent":(\d+|null),"total":(\d+|null)', unesc)
    if rm_rsc:
        runs_open, pct_open, runs_total = rsc_int(rm_rsc.group(1)), rsc_int(rm_rsc.group(2)), rsc_int(rm_rsc.group(3))

    am_rsc = re.search(r'"acres":\{"open":(\d+|null),"total":(\d+|null)', unesc)
    if am_rsc:
        acres_open = rsc_int(am_rsc.group(1))

    # Fall back to HTML summary cards if RSC fields are missing
    if lifts_open is None or lifts_total is None:
        h_lo, h_lt = parse_pair(html, "Lifts Open")
        if lifts_open is None:
            lifts_open = h_lo
        if lifts_total is None:
            lifts_total = h_lt
    if runs_open is None or runs_total is None:
        h_ro, h_rt = parse_pair(html, "Runs Open")
        if runs_open is None:
            runs_open = h_ro
        if runs_total is None:
            runs_total = h_rt
    if acres_open is None:
        acres_open = parse_single_int(html, "Acres Open")
    if pct_open is None:
        pct_open = parse_single_int(html, "Percent open")

    # Fill missing counts from JSON-LD or fallback total counts in page summary
    if lifts_open is None and isinstance(props.get("Open lifts"), (int, float)):
        lifts_open = int(props["Open lifts"])
    if runs_open is None and isinstance(props.get("Open trails"), (int, float)):
        runs_open = int(props["Open trails"])

    if lifts_total is None:
        lm = re.search(r"(\d+)\s+lifts\b", html, re.I)
        if lm:
            lifts_total = int(lm.group(1))
    if runs_total is None:
        rm = re.search(r"(\d+)\s+trails\b", html, re.I)
        if rm:
            runs_total = int(rm.group(1))

    if pct_open is None and runs_open is not None and runs_total and runs_total > 0:
        pct_open = int(round(100.0 * runs_open / runs_total))

    raw_status = str(props.get("Resort status") or "").strip()
    if not raw_status:
        raw_status = "Open" if ((lifts_open or 0) > 0 or (runs_open or 0) > 0) else "Closed"
    if (lifts_open or 0) == 0 and (runs_open or 0) == 0:
        status = "Closed"
    else:
        status = raw_status if raw_status else "Open"

    entry = {
        "status": status,
        "liftsOpen": lifts_open if lifts_open is not None else 0,
        "liftsTotal": lifts_total,
        "runsOpen": runs_open if runs_open is not None else 0,
        "runsTotal": runs_total,
        "acresOpen": acres_open,
        "percentOpen": pct_open,
        "openingDate": props.get("Projected season opening date") or None,
        "closingDate": props.get("Projected season closing date") or None,
        "updated": props.get("Last snow report update") or None,
        "officialUrl": official_url,
        "reportUrl": report_url,
    }
    return rid, entry


def main() -> None:
    t0 = time.time()
    resorts = load_resorts()
    print(f"Fetching live lift/run terrain status for {len(resorts)} resorts...", flush=True)

    out_resorts: dict[str, dict] = {}
    errors: list[tuple[str, str]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        futs = {pool.submit(parse_resort, r): r for r in resorts}
        for fut in concurrent.futures.as_completed(futs):
            r = futs[fut]
            try:
                rid, entry = fut.result()
                out_resorts[rid] = entry
                print(
                    f"  {rid:11s}: {entry['status']:6s} | lifts {entry['liftsOpen']}/{entry['liftsTotal']} | runs {entry['runsOpen']}/{entry['runsTotal']} ({entry['percentOpen']}%)",
                    flush=True,
                )
            except Exception as exc:
                errors.append((r["id"], str(exc)))
                print(f"  {r['id']:11s}: ERROR {exc}", flush=True)

    if errors:
        raise RuntimeError(f"Failed to fetch terrain for {len(errors)} resort(s): {errors}")

    ordered = {r["id"]: out_resorts[r["id"]] for r in resorts}
    payload = {
        "updatedAt": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "resorts": ordered,
    }
    OUT_PATH.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    print(f"Done in {time.time() - t0:.1f}s! Wrote {OUT_PATH} ({OUT_PATH.stat().st_size / 1024.0:.1f} KB) for {len(ordered)} resorts.", flush=True)


if __name__ == "__main__":
    main()
