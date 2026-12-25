// SnowLine lodging service: a Cloudflare Worker that looks up real places to stay
// through SerpApi's Google Hotels API and returns a trimmed list to the app.
//
// Setup (see worker/README.md): deploy this file as a Worker and add a secret named
// SERPAPI_KEY. Your key stays on Cloudflare; it is never sent to the browser.
//
// GET /?q=Park City, UT&check_in=2027-01-15&check_out=2027-01-17&adults=2&rentals=0&amenities=6

const ALLOWED_ORIGINS = [
  "https://mrzyglodb-ui.github.io",
  "https://raw.githack.com",
  "https://rawcdn.githack.com",
  "null", // the app opened as a local file
];
const CACHE_SECONDS = 6 * 60 * 60; // repeat searches within 6 hours don't use your SerpApi quota

export default {
  async fetch(request, env, ctx) {
    const origin = request.headers.get("Origin") || "";
    const cors = {
      "Access-Control-Allow-Origin": ALLOWED_ORIGINS.includes(origin) ? origin : ALLOWED_ORIGINS[0],
      "Access-Control-Allow-Methods": "GET, OPTIONS",
      "Vary": "Origin",
    };
    const reply = (body, status = 200, extra = {}) =>
      new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", ...cors, ...extra } });

    if (request.method === "OPTIONS") return new Response(null, { headers: cors });
    if (request.method !== "GET") return reply({ error: "Use GET." }, 405);
    if (!ALLOWED_ORIGINS.includes(origin)) return reply({ error: "This service only answers the SnowLine app." }, 403);

    const u = new URL(request.url), p = u.searchParams;
    const cache = caches.default;

    if (p.get("terrain") === "1") {
      const tKey = new Request("https://snowline-cache/?terrain=1");
      const tHit = await cache.match(tKey);
      if (tHit) { const body = await tHit.json(); return reply({ ...body, cached: true }); }
      const slugs = {
        vail: "colorado/vail", breck: "colorado/breckenridge", keystone: "colorado/keystone", beaver: "colorado/beaver-creek",
        cb: "colorado/crested-butte-mountain-resort", telluride: "colorado/telluride", parkcity: "utah/park-city-mountain-resort",
        heavenly: "california/heavenly-mountain-resort", whistler: "british-columbia/whistler-blackcomb", stevens: "washington/stevens-pass-resort",
        stowe: "vermont/stowe-mountain-resort", aspen: "colorado/aspen-snowmass", jackson: "wyoming/jackson-hole",
        bigsky: "montana/big-sky-resort", alta: "utah/alta-ski-area", snowbird: "utah/snowbird", steamboat: "colorado/steamboat",
        winterpark: "colorado/winter-park-resort", copper: "colorado/copper-mountain-resort", abasin: "colorado/arapahoe-basin-ski-area",
        mammoth: "california/mammoth-mountain-ski-area", palisades: "california/palisades-tahoe", taos: "new-mexico/taos-ski-valley",
        sunvalley: "idaho/sun-valley", crystal: "washington/crystal-mountain-wa", killington: "vermont/killington-resort",
        sunshine: "alberta/banff-sunshine", louise: "alberta/lake-louise", revelstoke: "british-columbia/revelstoke-mountain",
        jay: "vermont/jay-peak", bolton: "vermont/bolton-valley", mission: "washington/mission-ridge", whitepass: "washington/white-pass",
        brundage: "idaho/brundage-mountain-resort", sunlight: "colorado/sunlight-mountain-resort", castle: "alberta/castle-mountain",
      };
      const pair = (html, lbl) => {
        const m = html.match(new RegExp(`>${lbl}</div>\\s*<div[^>]*>\\s*<span>([^<]+)</span>`, "i"));
        if (!m) return [null, null];
        const t = m[1].replace(/,/g, "").trim(), pm = t.match(/(\d+)\s*\/\s*(\d+)/);
        if (pm) return [+pm[1], +pm[2]];
        const sm = t.match(/(\d+)/);
        return sm ? [+sm[1], null] : [null, null];
      };
      const one = (html, lbl) => {
        const m = html.match(new RegExp(`>${lbl}</div>\\s*<div[^>]*>\\s*<span>([^<]+)</span>`, "i"));
        const sm = m && m[1].replace(/,/g, "").match(/(\d+)/);
        return sm ? +sm[1] : null;
      };
      const entries = await Promise.all(Object.entries(slugs).map(async ([rid, slug]) => {
        const reportUrl = `https://www.onthesnow.com/${slug}/skireport`;
        try {
          const r = await fetch(reportUrl, { headers: { "User-Agent": "Mozilla/5.0" } });
          const html = await r.text();
          const unesc = html.replace(/\\"/g, '"');
          const rscInt = v => (v && v !== "null" ? +v : null);
          const lm = unesc.match(/"lifts":\{"open":(\d+|null),"total":(\d+|null)/);
          const rm = unesc.match(/"runs":\{"open":(\d+|null),"openPercent":(\d+|null),"total":(\d+|null)/);
          const am = unesc.match(/"acres":\{"open":(\d+|null),"total":(\d+|null)/);
          const [hLo, hLt] = pair(html, "Lifts Open"), [hRo, hRt] = pair(html, "Runs Open");
          const hAo = one(html, "Acres Open"), hPo = one(html, "Percent open");
          const ldLo = html.match(/"name":"Open lifts","value":(\d+)/);
          const ldRo = html.match(/"name":"Open trails","value":(\d+)/);
          const stM = html.match(/"name":"Resort status","value":"([^"]+)"/);
          const opM = html.match(/"name":"Projected season opening date","value":"([^"]+)"/);
          const upM = html.match(/"name":"Last snow report update","value":"([^"]+)"/);
          const lo = lm ? rscInt(lm[1]) : (hLo ?? (ldLo ? +ldLo[1] : null));
          const lt = lm ? rscInt(lm[2]) : hLt;
          const ro = rm ? rscInt(rm[1]) : (hRo ?? (ldRo ? +ldRo[1] : null));
          const rt = rm ? rscInt(rm[3]) : hRt;
          const ao = am ? rscInt(am[1]) : hAo;
          const po = rm ? rscInt(rm[2]) : hPo;
          const liftsOpen = lo ?? 0, runsOpen = ro ?? 0;
          const status = (liftsOpen === 0 && runsOpen === 0) ? "Closed" : ((stM && stM[1]) || "Open");
          const percentOpen = po ?? (rt > 0 ? Math.round(100 * runsOpen / rt) : null);
          return [rid, { status, liftsOpen, liftsTotal: lt, runsOpen, runsTotal: rt, acresOpen: ao, percentOpen, openingDate: opM ? opM[1] : null, updated: upM ? upM[1] : null, reportUrl }];
        } catch (e) { return [rid, null]; }
      }));
      const resorts = Object.fromEntries(entries.filter(([, v]) => v));
      const body = { updatedAt: new Date().toISOString(), resorts };
      ctx.waitUntil(cache.put(tKey, new Response(JSON.stringify(body), { headers: { "Cache-Control": "max-age=1800" } })));
      return reply(body);
    }

    const q = (p.get("q") || "").trim().slice(0, 120);
    const checkIn = p.get("check_in") || "", checkOut = p.get("check_out") || "";
    const adults = Math.min(12, Math.max(1, parseInt(p.get("adults") || "2", 10) || 2));
    const rentals = p.get("rentals") === "1";
    const amenities = (p.get("amenities") || "").replace(/[^0-9,]/g, "").slice(0, 40);
    const locationKey = (p.get("location_key") || "").replace(/[^g0-9,]/g, "").slice(0, 20);
    const date = /^\d{4}-\d{2}-\d{2}$/;
    if ((!q && !locationKey) || !date.test(checkIn) || !date.test(checkOut) || checkOut <= checkIn) return reply({ error: "Missing or invalid place or dates." }, 400);

    // Serve repeat searches from Cloudflare's cache
    const cacheKey = new Request(`https://snowline-cache/?${new URLSearchParams({ q, locationKey, checkIn, checkOut, adults, rentals, amenities })}`);
    const hit = await cache.match(cacheKey);
    if (hit) { const body = await hit.json(); return reply({ ...body, cached: true }); }

    const num = v => (typeof v === "number" && isFinite(v) ? v : null);
    let places = [];

    if (env.SERPAPI_KEY && q) {
      const sp = new URLSearchParams({
        engine: "google_hotels", q, check_in_date: checkIn, check_out_date: checkOut,
        adults: String(adults), currency: "USD", gl: "us", hl: "en", api_key: env.SERPAPI_KEY,
      });
      if (rentals) sp.set("vacation_rentals", "true");
      if (amenities) sp.set("amenities", amenities);

      let data;
      try {
        const res = await fetch("https://serpapi.com/search.json?" + sp);
        data = await res.json();
        if (!res.ok || data.error) return reply({ error: "Lodging search failed: " + (data.error || "HTTP " + res.status) }, 502);
      } catch (e) {
        return reply({ error: "Couldn't reach the lodging search service." }, 502);
      }
      places = (data.properties || []).map(x => ({
        name: x.name || "",
        type: x.type || "",
        nightly: num(x.rate_per_night && x.rate_per_night.extracted_lowest),
        total: num(x.total_rate && x.total_rate.extracted_lowest),
        rating: num(x.overall_rating), reviews: num(x.reviews), stars: num(x.extracted_hotel_class),
        amenities: (x.amenities || []).slice(0, 40), info: (x.essential_info || []).slice(0, 6),
        image: (x.images && x.images[0] && x.images[0].thumbnail) || "",
        link: x.link || "", source: (x.prices && x.prices[0] && x.prices[0].source) || "",
        lat: num(x.gps_coordinates && x.gps_coordinates.latitude), lon: num(x.gps_coordinates && x.gps_coordinates.longitude),
      })).filter(x => x.name);
    } else if (locationKey) {
      // Zero-key fallback using Xotelo's public API when SERPAPI_KEY is not configured
      const nights = Math.max(1, Math.round((Date.parse(checkOut) - Date.parse(checkIn)) / 86400000));
      const listRes = await fetch(`https://data.xotelo.com/api/list?location_key=${encodeURIComponent(locationKey)}&offset=0&limit=15&sort=best_value`);
      const listJson = await listRes.json().catch(() => ({}));
      const raw = (listJson.result && listJson.result.list) || [];
      places = await Promise.all(raw.slice(0, 12).map(async x => {
        let rates = [];
        try {
          const rRes = await fetch(`https://data.xotelo.com/api/rates?hotel_key=${encodeURIComponent(x.key)}&chk_in=${checkIn}&chk_out=${checkOut}&adults=${adults}&rooms=1&currency=USD`);
          const rJson = await rRes.json().catch(() => ({}));
          rates = ((rJson.result && rJson.result.rates) || []).filter(rt => typeof rt.rate === "number").sort((a, b) => a.rate - b.rate);
        } catch (e) { /* skip */ }
        const nightly = rates.length ? Math.round(rates[0].rate) : null;
        return {
          name: x.name || "", key: x.key || "", type: x.accommodation_type || "Hotel",
          nightly, total: nightly != null ? nightly * nights : null,
          rating: num(x.review_summary && x.review_summary.rating), reviews: num(x.review_summary && x.review_summary.count),
          amenities: [...(x.merchandising_labels || []), ...(x.mentions || [])], info: [x.accommodation_type || ""].filter(Boolean),
          image: x.image || "", link: x.url || "", source: rates.length ? (rates[0].name || rates[0].code || "") : "",
          lat: num(x.geo && x.geo.latitude), lon: num(x.geo && x.geo.longitude),
        };
      }));
    } else {
      return reply({ error: "Pass location_key or configure SERPAPI_KEY." }, 400);
    }

    const body = { places, fetchedAt: new Date().toISOString() };
    ctx.waitUntil(cache.put(cacheKey, new Response(JSON.stringify(body), { headers: { "Cache-Control": `max-age=${CACHE_SECONDS}` } })));
    return reply(body);
  },
};
