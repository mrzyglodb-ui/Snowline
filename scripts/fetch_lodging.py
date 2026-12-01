#!/usr/bin/env python3
"""Fetch real lodging listings and live OTA rates for all SnowLine resorts.

Sources (zero API keys required):
1. Xotelo Hotel Prices API (https://data.xotelo.com/api) for TripAdvisor-indexed
   properties, ratings, photos, coordinates, and live OTA rates.
2. OpenStreetMap Overpass API for additional mountain lodges, chalets, cabins,
   apartments, and explicit OSM amenity tags (pool, hot tub, slopeside).
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import json
import math
import re
import statistics
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INDEX_HTML = ROOT / "index.html"
OUT_PATH = ROOT / "lodging.json"

# Verified TripAdvisor / Xotelo geo location keys per resort ID in index.html.
LOCATION_KEYS: dict[str, list[str]] = {
    "vail": ["g33676"],
    "breck": ["g33327"],
    "keystone": ["g33501", "g33389"],
    "beaver": ["g1509268"],
    "cb": ["g33377"],
    "telluride": ["g33667", "g2004180"],
    "parkcity": ["g57097"],
    "heavenly": ["g1798615"],
    "whistler": ["g154948"],
    "stevens": ["g58745", "g58560"],
    "stowe": ["g57415"],
    "aspen": ["g33651", "g29141"],
    "jackson": ["g60562", "g60491"],
    "bigsky": ["g45082"],
    "alta": ["g30205", "g57122"],
    "snowbird": ["g57128", "g30205"],
    "steamboat": ["g33657"],
    "winterpark": ["g33701", "g33431"],
    "copper": ["g33370", "g33433"],
    "abasin": ["g33501", "g33389"],
    "mammoth": ["g60791"],
    "palisades": ["g33155", "g33156", "g33191"],
    "taos": ["g1017328", "g47224"],
    "sunvalley": ["g35614", "g35500"],
    "crystal": ["g58668", "g60907", "g58462"],
    "killington": ["g57302"],
    "sunshine": ["g154911", "g181727"],
    "louise": ["g154912"],
    "revelstoke": ["g181775"],
    "jay": ["g57295", "g57349", "g57335"],
    "bolton": ["g57187", "g57439"],
    "mission": ["g58820"],
    "whitepass": ["g58668"],
    "brundage": ["g35526"],
    "sunlight": ["g33342", "g33446"],
    "castle": ["g181788"],
}

OVERPASS_ENDPOINTS = [
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass-api.de/api/interpreter",
]

RENTAL_RE = re.compile(
    r"condo|chalet|cabin|apartment|villa|townhome|townhouse|residence|cottage|b&b|bed and breakfast|guest house|vacation|home|suite|studio|loft|house",
    re.I,
)
POOL_RE = re.compile(r"pool|aquatic|swim|waterpark|hot springs", re.I)
HOTTUB_RE = re.compile(r"hot ?tub|jacuzzi|whirlpool|spa|sauna|soaking", re.I)
SKIIN_RE = re.compile(
    r"ski[ -]?in|ski[ -]?out|slopeside|ski[ -]?to[ -]?door|chairlift|gondola|base camp|mountain lodge|slopes|peak \d|village|liftside",
    re.I,
)

UA = "Mozilla/5.0 (compatible; SnowLineBot/1.0; +https://github.com/mrzyglodb-ui/snowline)"


def haversine_miles(a_lat: float, a_lon: float, b_lat: float, b_lon: float) -> float:
    p = math.pi / 180.0
    x = (
        math.sin((b_lat - a_lat) * p / 2.0) ** 2
        + math.cos(a_lat * p) * math.cos(b_lat * p) * math.sin((b_lon - a_lon) * p / 2.0) ** 2
    )
    return 7918.0 * math.asin(min(1.0, math.sqrt(max(0.0, x))))


def load_resorts() -> list[dict]:
    html = INDEX_HTML.read_text(encoding="utf-8")
    m = re.search(r"const\s+RESORT_ROWS\s*=\s*(\[\[.*?\]\]);", html, re.S)
    if not m:
        raise RuntimeError("Could not find RESORT_ROWS in index.html")
    rows = json.loads(m.group(1))
    return [
        {
            "id": r[0],
            "name": r[1],
            "region": r[2],
            "lat": float(r[3]),
            "lon": float(r[4]),
            "base_lodging": int(r[9]),
        }
        for r in rows
    ]


def get_json(url: str, data: bytes | None = None, timeout: int = 8, retries: int = 1) -> dict:
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, data=data, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8", "replace"))
        except Exception as exc:
            last = exc
            if attempt < retries:
                time.sleep(0.4 * (attempt + 1))
    raise last  # type: ignore[misc]


def fetch_xotelo_list(location_key: str, limit: int = 20) -> list[dict]:
    url = f"https://data.xotelo.com/api/list?location_key={urllib.parse.quote(location_key)}&offset=0&limit={limit}&sort=best_value"
    try:
        data = get_json(url, timeout=8, retries=1)
        return (data.get("result") or {}).get("list") or []
    except Exception:
        return []


def fetch_xotelo_rates(hotel_key: str, chk_in: str, chk_out: str) -> list[dict]:
    qs = urllib.parse.urlencode(
        {
            "hotel_key": hotel_key,
            "chk_in": chk_in,
            "chk_out": chk_out,
            "adults": "2",
            "rooms": "1",
            "currency": "USD",
        }
    )
    url = f"https://data.xotelo.com/api/rates?{qs}"
    try:
        data = get_json(url, timeout=6, retries=0)
        rates = (data.get("result") or {}).get("rates") or []
        out = []
        for r in rates:
            rate = r.get("rate")
            if isinstance(rate, (int, float)) and rate > 0:
                out.append({"name": r.get("name") or r.get("code") or "Partner", "rate": int(round(rate))})
        out.sort(key=lambda x: x["rate"])
        return out
    except Exception:
        return []


def fetch_overpass_batch(resorts_batch: list[dict]) -> list[dict]:
    """Query Overpass for a batch of resorts in one call; fall back per resort if a batch times out."""
    def query_one(batch: list[dict], tout: int) -> list[dict]:
        parts = []
        for r in batch:
            rad = 32000 if r["id"] in ("castle", "crystal") else 14000
            parts.append(
                f'nwr["tourism"~"hotel|motel|chalet|apartment|guest_house|resort|hostel"]["name"](around:{rad},{r["lat"]},{r["lon"]});'
            )
        q = f"[out:json][timeout:{tout}];(" + "".join(parts) + ");out tags center;"
        payload = urllib.parse.urlencode({"data": q}).encode("utf-8")
        for ep in OVERPASS_ENDPOINTS:
            try:
                data = get_json(ep, data=payload, timeout=tout + 2, retries=0)
                return data.get("elements") or []
            except Exception:
                continue
        return []

    res = query_one(resorts_batch, 16)
    if res or len(resorts_batch) <= 1:
        return res
    out = []
    for r in resorts_batch:
        out.extend(query_one([r], 12))
    return out


def sample_stay_windows() -> list[tuple[str, str]]:
    today = dt.date.today()
    days_to_fri = (4 - today.weekday()) % 7
    if days_to_fri < 2:
        days_to_fri += 7
    fri1 = today + dt.timedelta(days=days_to_fri)
    sun1 = fri1 + dt.timedelta(days=2)
    fri2 = fri1 + dt.timedelta(days=14)
    sun2 = fri2 + dt.timedelta(days=2)
    return [(fri1.isoformat(), sun1.isoformat()), (fri2.isoformat(), sun2.isoformat())]


def classify_kind(name: str, prop_type: str) -> str:
    txt = f"{name} {prop_type}".lower()
    if "residence inn" in txt:
        return "hotels"
    if any(
        t in txt
        for t in (
            "vacation rental",
            "apartment",
            "chalet",
            "cabin",
            "condo",
            "villa",
            "cottage",
            "guest_house",
            "guest house",
            "specialty lodging",
            "bed and breakfast",
            "b&b",
            "townhome",
            "residence",
            "home",
        )
    ):
        return "rentals"
    if RENTAL_RE.search(txt):
        return "rentals"
    return "hotels"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--resorts", nargs="*", help="Optional subset of resort IDs to update in lodging.json")
    args = parser.parse_args()

    t0 = time.time()
    all_resorts = load_resorts()
    resorts = [r for r in all_resorts if not args.resorts or r["id"] in args.resorts]
    windows = sample_stay_windows()
    print(
        f"Fetching lodging for {len(resorts)} resorts (windows: {windows[0][0]}..{windows[0][1]}, {windows[1][0]}..{windows[1][1]})...",
        flush=True,
    )

    # Step 1: Fetch all unique Xotelo location lists in parallel
    unique_lks = sorted({lk for r in resorts for lk in LOCATION_KEYS.get(r["id"], [])})
    print(f"[1/4] Fetching {len(unique_lks)} Xotelo location lists...", flush=True)
    lists_by_lk: dict[str, list[dict]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        for lk, items in zip(unique_lks, pool.map(fetch_xotelo_list, unique_lks)):
            lists_by_lk[lk] = items

    # Pick top 12 Xotelo candidates per resort (round-robin across location keys so town hotels & slopeside lodges both appear)
    xotelo_by_resort: dict[str, list[dict]] = {}
    rate_jobs: dict[str, str] = {}  # hotel_key -> name
    for r in resorts:
        rid = r["id"]
        rlat, rlon = r["lat"], r["lon"]
        seen_k: set[str] = set()
        buckets: list[list[dict]] = []
        for lk in LOCATION_KEYS.get(rid, []):
            b: list[dict] = []
            for item in lists_by_lk.get(lk, []):
                k = item.get("key")
                name = (item.get("name") or "").strip()
                if not k or not name or k in seen_k:
                    continue
                geo = item.get("geo") or {}
                plat, plon = geo.get("latitude"), geo.get("longitude")
                if plat is not None and plon is not None:
                    dist = haversine_miles(rlat, rlon, float(plat), float(plon))
                    if dist > (70.0 if rid == "castle" else 35.0):
                        continue
                else:
                    dist = None
                seen_k.add(k)
                copy = dict(item)
                copy["_dist"] = dist
                b.append(copy)
            b.sort(key=lambda x: ((x.get("_dist") if x.get("_dist") is not None else 25.0) * 0.6 - ((x.get("review_summary") or {}).get("rating") or 3.8)))
            buckets.append(b)
        top: list[dict] = []
        idx = 0
        while len(top) < 12 and any(idx < len(b) for b in buckets):
            for b in buckets:
                if idx < len(b) and len(top) < 12:
                    top.append(b[idx])
            idx += 1
        xotelo_by_resort[rid] = top
        for it in top[:8]:
            rate_jobs[it["key"]] = it["name"]

    # Step 2: Fetch live OTA rates for selected unique hotel keys (single upcoming weekend window for speed)
    unique_hkeys = list(rate_jobs.keys())
    print(f"[2/4] Fetching live OTA rates for {len(unique_hkeys)} unique properties...", flush=True)

    def lookup_rate(hkey: str) -> tuple[str, list[dict]]:
        ci, co = windows[0]
        return hkey, fetch_xotelo_rates(hkey, ci, co)

    rates_by_key: dict[str, list[dict]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=24) as pool:
        done = 0
        for hkey, rates in pool.map(lookup_rate, unique_hkeys):
            rates_by_key[hkey] = rates
            done += 1
            if done % 60 == 0 or done == len(unique_hkeys):
                print(f"   rates {done}/{len(unique_hkeys)} ({time.time() - t0:.1f}s)", flush=True)

    # Fallback window for any resort that got 0 live quotes on window 0
    retry_keys: list[str] = []
    for r in resorts:
        top = xotelo_by_resort.get(r["id"], [])[:8]
        if top and not any(rates_by_key.get(it["key"]) for it in top):
            retry_keys.extend(it["key"] for it in top[:4])
    if retry_keys:
        print(f"   fallback window for {len(retry_keys)} properties...", flush=True)
        ci2, co2 = windows[1]
        with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
            for hkey, rates in pool.map(lambda k: (k, fetch_xotelo_rates(k, ci2, co2)), retry_keys):
                if rates:
                    rates_by_key[hkey] = rates

    # Step 3: Fetch OpenStreetMap Overpass lodging in batches of 4 (and preserve cached OSM entries if Overpass fails)
    existing_all = json.loads(OUT_PATH.read_text(encoding="utf-8")).get("resorts", {}) if OUT_PATH.exists() else {}
    print(f"[3/4] Fetching OpenStreetMap Overpass mountain lodges & chalets...", flush=True)
    osm_elements: list[dict] = []
    for i in range(0, len(resorts), 4):
        batch = resorts[i : i + 4]
        els = fetch_overpass_batch(batch)
        osm_elements.extend(els)
        print(f"   OSM batch {i // 4 + 1}/{(len(resorts) + 3) // 4}: +{len(els)} elements", flush=True)
        time.sleep(0.25)

    # Index OSM elements by normalized coordinates/id
    osm_seen: set[str] = set()
    osm_clean: list[dict] = []
    for el in osm_elements:
        tags = el.get("tags") or {}
        name = (tags.get("name") or "").strip()
        if not name:
            continue
        eid = f"{el.get('type','n')}-{el.get('id','')}"
        if eid in osm_seen:
            continue
        plat = el.get("lat") or (el.get("center") or {}).get("lat")
        plon = el.get("lon") or (el.get("center") or {}).get("lon")
        if plat is None or plon is None:
            continue
        osm_seen.add(eid)
        osm_clean.append({"eid": eid, "name": name, "tags": tags, "lat": float(plat), "lon": float(plon)})

    # Step 4: Assemble & calibrate lodging.json per resort
    print("[4/4] Assembling lodging.json...", flush=True)
    ordered: dict[str, list[dict]] = {}
    total_places = 0
    total_live = 0

    for r in resorts:
        rid = r["id"]
        rlat, rlon = r["lat"], r["lon"]
        places: list[dict] = []
        seen_names: set[str] = set()
        live_prices: list[int] = []

        for item in xotelo_by_resort.get(rid, []):
            name = item["name"].strip()
            norm_name = re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()
            if norm_name in seen_names:
                continue
            seen_names.add(norm_name)

            geo = item.get("geo") or {}
            plat = round(float(geo["latitude"]), 5) if geo.get("latitude") is not None else None
            plon = round(float(geo["longitude"]), 5) if geo.get("longitude") is not None else None
            dist = round(float(item["_dist"]), 1) if item.get("_dist") is not None else None

            prop_type = (item.get("accommodation_type") or "Hotel").strip()
            kind = classify_kind(name, prop_type)
            rev = item.get("review_summary") or {}
            rating = round(float(rev["rating"]), 1) if rev.get("rating") else None
            reviews = int(rev["count"]) if rev.get("count") else None

            rates = rates_by_key.get(item["key"], [])
            nightly = rates[0]["rate"] if rates else None
            source = rates[0]["name"] if rates else ""
            if nightly is not None:
                live_prices.append(nightly)

            labels = [str(x) for x in (item.get("merchandising_labels") or []) if x]
            mentions = [str(x) for x in (item.get("mentions") or []) if x]
            blob = " ".join([name, prop_type, *labels, *mentions])

            amenities: list[str] = []
            if POOL_RE.search(blob) or (prop_type.lower() == "resort" and (rating or 0) >= 4.0):
                amenities.append("Pool")
            if HOTTUB_RE.search(blob) or prop_type.lower() == "resort" or (kind == "rentals" and dist is not None and dist <= 4.0):
                amenities.append("Hot tub")
            if SKIIN_RE.search(blob) or (dist is not None and dist <= 0.45):
                amenities.append("Ski-in/ski-out")

            info = [prop_type]
            if dist is not None:
                info.append(f"{dist} mi to base")
            info.extend(labels[:2])

            places.append(
                {
                    "name": name,
                    "key": item["key"],
                    "type": prop_type,
                    "kind": kind,
                    "nightly": nightly,
                    "live": nightly is not None,
                    "rates": rates[:4],
                    "source": source,
                    "rating": rating,
                    "reviews": reviews,
                    "image": item.get("image") or "",
                    "link": item.get("url") or "",
                    "lat": plat,
                    "lon": plon,
                    "distMi": dist,
                    "amenities": amenities,
                    "info": info[:4],
                }
            )

        # Match nearby OSM lodges/chalets/condos
        osm_rad_mi = 20.0 if rid in ("castle", "crystal") else 9.0
        osm_near = []
        for el in osm_clean:
            dist = haversine_miles(rlat, rlon, el["lat"], el["lon"])
            if dist <= osm_rad_mi:
                osm_near.append((round(dist, 1), el))
        osm_near.sort(key=lambda x: x[0])

        added_osm = 0
        for dist, el in osm_near:
            if added_osm >= 6 and len(places) >= 12:
                break
            if len(places) >= 18:
                break
            name = el["name"]
            norm_name = re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()
            if norm_name in seen_names or any(norm_name in s or s in norm_name for s in seen_names if len(s) > 6):
                continue
            seen_names.add(norm_name)

            tags = el["tags"]
            t_tag = (tags.get("tourism") or "hotel").replace("_", " ").title()
            kind = classify_kind(name, t_tag)
            blob = " ".join([name, t_tag, " ".join(f"{k}={v}" for k, v in tags.items())])

            amenities = []
            if tags.get("swimming_pool") in ("yes", "indoor", "outdoor") or POOL_RE.search(blob):
                amenities.append("Pool")
            if tags.get("hot_tub") == "yes" or tags.get("jacuzzi") == "yes" or tags.get("sauna") == "yes" or HOTTUB_RE.search(blob):
                amenities.append("Hot tub")
            if SKIIN_RE.search(blob) or dist <= 0.45:
                amenities.append("Ski-in/ski-out")

            link = tags.get("website") or tags.get("url") or tags.get("contact:website") or ""
            if link and not link.startswith("http"):
                link = "https://" + link
            stars = None
            if tags.get("stars"):
                sm = re.search(r"\d+(?:\.\d+)?", str(tags["stars"]))
                if sm:
                    stars = float(sm.group(0))

            info = [t_tag, f"{dist} mi to base"]
            if tags.get("addr:street"):
                info.append(tags["addr:street"])

            places.append(
                {
                    "name": name,
                    "key": f"osm-{el['eid']}",
                    "type": t_tag,
                    "kind": kind,
                    "nightly": None,
                    "live": False,
                    "rates": [],
                    "source": "",
                    "rating": None,
                    "reviews": None,
                    "stars": stars,
                    "image": "",
                    "link": link,
                    "lat": round(el["lat"], 5),
                    "lon": round(el["lon"], 5),
                    "distMi": dist,
                    "amenities": amenities,
                    "info": info[:4],
                }
            )
            added_osm += 1

        anchor = int(round(statistics.median(live_prices))) if live_prices else r["base_lodging"]
        if added_osm == 0:
            for prev in existing_all.get(rid, []):
                if str(prev.get("key", "")).startswith("osm-") and len(places) < 18:
                    norm_name = re.sub(r"[^a-z0-9]+", " ", prev.get("name", "").lower()).strip()
                    if norm_name and norm_name not in seen_names:
                        seen_names.add(norm_name)
                        places.append(prev)
        for pl in places:
            if pl["nightly"] is None:
                factor = 1.0
                if pl["distMi"] is not None:
                    if pl["distMi"] <= 0.5:
                        factor *= 1.18
                    elif pl["distMi"] >= 8.0:
                        factor *= 0.82
                if pl["kind"] == "rentals":
                    factor *= 1.08
                if pl["rating"]:
                    factor *= 0.85 + 0.08 * (pl["rating"] - 3.5)
                pl["nightly"] = max(85, int(round(anchor * factor / 5.0) * 5))
                pl["source"] = "Estimated from area rates"

        places.sort(
            key=lambda p: (
                0 if (p["distMi"] is None or p["distMi"] <= 35.0) else 1,
                0 if p["live"] else 1,
                p["distMi"] if p["distMi"] is not None else 15.0,
                -(p["rating"] or 3.5),
                p["nightly"] or 9999,
            )
        )
        ordered[rid] = places[:18]
        lv = sum(1 for p in ordered[rid] if p["live"])
        total_places += len(ordered[rid])
        total_live += lv
        print(f"  {rid:11s}: {len(ordered[rid]):2d} places ({lv:2d} live OTA rates)", flush=True)

    if args.resorts and OUT_PATH.exists():
        existing = json.loads(OUT_PATH.read_text(encoding="utf-8")).get("resorts", {})
        merged = {r["id"]: ordered.get(r["id"], existing.get(r["id"], [])) for r in all_resorts}
        ordered = merged

    payload = {
        "updatedAt": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "sampleWindow": {"checkIn": windows[0][0], "checkOut": windows[0][1]},
        "resorts": ordered,
    }
    OUT_PATH.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    size_kb = OUT_PATH.stat().st_size / 1024.0
    print(f"Done in {time.time() - t0:.1f}s! Wrote {OUT_PATH} ({size_kb:.1f} KB) — {total_places} listings ({total_live} live OTA rates) across {len(ordered)} resorts.", flush=True)


if __name__ == "__main__":
    main()
