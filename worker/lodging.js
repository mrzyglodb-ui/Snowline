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
    const cache = caches.default;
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
