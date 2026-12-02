// Loads one spot's published files (publish.py) and assembles the DATA object the page reads:
// the same object products/page.py builds for the standalone pages, so the renderers
// (common.js, map.js, forecast.js, lineup.js) work unchanged either way.
//
// Where the files live is set by config.js (window.SURF_CONFIG): `dataRoot`, a plain folder
// (serve.py), or `storage` {host, bucket}: the Firebase Storage bucket the jobs publish to
// (the local emulator, staging or production; see deploy/).
const SURF = Object.assign({dataRoot: "data", api: "v1"}, window.SURF_CONFIG || {});
const dataURL = path => SURF.storage
  ? `${SURF.storage.host}/v0/b/${SURF.storage.bucket}/o/${encodeURIComponent(`${SURF.api}/${path}`)}?alt=media`
  : `${SURF.dataRoot}/${SURF.api}/${path}`;
const SCHEMA_VERSION = 1;                     // the file format this page understands
const FILE_META = ["schema_version", "slug", "generated_at", "buoy_time", "bin_file", "bin_bytes"];
const BIN_TYPES = {uint8: Uint8Array, uint16le: Uint16Array};   // every browser platform is little-endian

const spotFile = (slug, name) => dataURL(`spots/${encodeURIComponent(slug)}/${name}`);

// `pro`: one of a spot's Pro files (firebase/storage.rules): sent with the account's sign-in token, and
// LOCKED (rather than an error) if this account can't read it.
const LOCKED = Object.freeze({locked: true});
async function fetchData(url, pro) {
  const t = pro && typeof Account !== "undefined" && Account.enabled ? await Account.token() : null;
  return fetch(url, t ? {headers: {Authorization: `Firebase ${t}`}} : undefined);
}

async function getJSON(url, optional, pro) {
  const r = await fetchData(url, pro);
  if (!r.ok) {
    if (pro && (r.status === 401 || r.status === 403)) return LOCKED;
    if (optional && r.status === 404) return null;
    throw new Error(r.status === 404 ? "not found" : `couldn't load ${url} (${r.status})`);
  }
  const d = await r.json();
  if (d.schema_version !== undefined && d.schema_version !== SCHEMA_VERSION)
    throw new Error(`this page is out of date for the data (format ${d.schema_version}); reload it`);
  return d;
}

// Swap each {"bin": {offset, length, dtype}} for a typed array view into the binary file.
function unpackBinary(v, buf) {
  if (Array.isArray(v)) return v.map(x => unpackBinary(x, buf));
  if (v && typeof v === "object") {
    const keys = Object.keys(v);
    if (keys.length === 1 && keys[0] === "bin") {
      const b = v.bin, T = BIN_TYPES[b.dtype];
      if (!T) throw new Error(`unknown data type ${b.dtype}`);
      return new T(buf, b.offset, b.length);
    }
    const o = {};
    for (const k of keys) o[k] = unpackBinary(v[k], buf);
    return o;
  }
  return v;
}

const pageFields = d => {                     // drop the file labels, keep the page data
  if (!d) return null;
  const o = {};
  for (const k in d) if (!FILE_META.includes(k)) o[k] = d[k];
  return o;
};

async function loadSpot(slug) {
  let [m, n, f, lu, wx] = await Promise.all([
    getJSON(spotFile(slug, "map.json"), false, true), getJSON(spotFile(slug, "now.json"), false, true),
    getJSON(spotFile(slug, "forecast.json"), true, true), getJSON(spotFile(slug, "lineup.json"), true, true),
    getJSON(spotFile(slug, "weather.json"), true, true).catch(() => null)]);
  const locked = [f, lu, wx].includes(LOCKED);            // a Pro file this account can't read
  [f, lu, wx] = [f, lu, wx].map(x => x === LOCKED ? null : x);
  let lineup = null;
  if (lu && lu.swells && lu.swells.length) {
    const r = await fetchData(spotFile(slug, lu.bin_file), true);
    if (!r.ok) throw new Error(`couldn't load ${lu.bin_file} (${r.status})`);
    const buf = await r.arrayBuffer();
    if (buf.byteLength !== lu.bin_bytes) throw new Error("the wave data is being updated; reload in a moment");
    lineup = unpackBinary(pageFields(lu), buf);
  }
  return {
    spot: m.spot, slug: m.slug, depth: m.depth, time: n.time, buoy: n.buoy, buoy_label: n.buoy_label,
    dir_bins: m.dir_bins, shore_normal: m.shore_normal, breakers: n.breakers, calibration: n.calibration,
    hs_ft: n.hs_ft, main: n.main, views: m.views, swells: n.swells,
    forecast: pageFields(f), lineup,
    insights: n.insights || null, facts: m.facts || null,     // website extras (insights.py)
    area: m.area || "", region_name: m.region_name || "",
    weather: pageFields(wx),                                  // wind, tide, rating (spot_weather.py)
    locked,                                                   // community.js offers Pro instead
    updated: {now: n.generated_at, buoy: n.buoy_time, forecast: f && f.generated_at},
  };
}

// Load the spot named in the address (/spots/<slug>), then run the page's scripts in order.
async function bootSpot(scripts) {
  const status = document.getElementById("status");
  const slug = location.pathname.match(/^\/spots\/([a-z0-9-]+)\/?$/)?.[1];
  const fail = msg => { status.innerHTML = msg + ' <a href="/spots">See all spots</a>.'; status.hidden = false; };
  if (!slug) return fail("No spot chosen.");
  let data;
  if (typeof Account !== "undefined") await Account.ready;   // signed in first, for the Pro files
  try {
    const plan = Account.plan();
    if (plan.pro) {
      data = await loadSpot(slug);
    } else {
      const index = await getJSON(dataURL("spots/index.json"));
      const spot = index.spots.find(s => s.slug === slug);
      if (!spot) return fail("Spot not found.");
      if (plan.tier === "anon") {
        document.title = spot.name + " forecast · KelpCowboy";
        document.getElementById("spot-signup-name").textContent = spot.name;
        const link = document.getElementById("spot-signup-link");
        link.href = Account.signInPage();
        if (Account.launchOpen()) {
          link.textContent = "Sign up free to see the forecast";
          document.getElementById("spot-signup-note").hidden = false;
        }
        status.hidden = true;
        document.getElementById("spot-signup").hidden = false;
        return;
      }
      data = {spot: spot.name, slug, locked: true};
      const heading = document.createElement("h1");
      heading.textContent = spot.name;
      document.title = spot.name + " · KelpCowboy";
      document.querySelector("main").replaceChildren(heading, document.getElementById("fc"));
      scripts = ["js/surf.js", "js/community.js"];
    }
  } catch (e) {
    return fail(e.message === "not found" ? `There's no spot called “${slug}”.` : `Couldn't load this spot: ${e.message}.`);
  }
  window.DATA = data;
  status.hidden = true;
  document.querySelector("main").hidden = false;
  for (const src of scripts) {
    await new Promise((ok, bad) => {
      const s = document.createElement("script");
      s.src = src; s.onload = ok; s.onerror = () => bad(new Error(src));
      document.body.appendChild(s);
    });
  }
}
