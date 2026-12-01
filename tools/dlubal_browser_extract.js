// Dlubal cross-section extraction, run inside a Dlubal cross-section page.
//
// The API at external-crm.dlubal.com only serves requests made from its own web
// page, so this script runs in a page opened on
// https://www.dlubal.com/en/cross-section-properties/ and posts what it fetches
// to the local receiver (tools/dlubal_receiver.py). It is resumable: series the
// receiver already holds are skipped. Progress is in window.__dlubal.
(async () => {
  const API = "https://external-crm.dlubal.com/cross-section-properties/en/websections/";
  const RECV = "http://127.0.0.1:8765";
  const DELAY_MS = 400;
  const UNIT_TYPE = 1; // 1 = metric, 2 = imperial
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  const state = (window.__dlubal = {
    phase: "enumerating", total: 0, done: 0, skipped: 0, failed: [], current: null,
    stop: false, finished: false,
  });

  async function api(endpoint, query) {
    let lastError;
    for (let attempt = 0; attempt < 3; attempt++) {
      try {
        const url = `${API}${endpoint}?${query}&X-Requested-With=XMLHttpRequest&_=${Date.now()}`;
        const response = await fetch(url);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        return await response.json();
      } catch (error) {
        lastError = error;
        await sleep(1000 * (attempt + 1));
      }
    }
    throw lastError;
  }

  async function post(path, payload) {
    const response = await fetch(RECV + path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!response.ok) throw new Error(`receiver ${path}: HTTP ${response.status}`);
  }

  // --- enumerate: section groups -> categories -> series -------------------
  const manifest = { generated: new Date().toISOString(), unitType: UNIT_TYPE, categories: [], series: [] };
  const groups = await api("GetSectionsByFirstNameJson", "name=Standardized");
  for (const group of groups) {
    await sleep(DELAY_MS);
    const categories = await api("GetCategoriesBySectionIdJson", `id=${group.sectionId}`);
    for (const category of categories) {
      await sleep(DELAY_MS);
      const listing = await api("GetSeriesByCategoryIdJson", `id=${category.id}`);
      manifest.categories.push({
        id: category.id, name: category.name, description: category.description,
        sectionId: category.sectionId, sectionName: category.sectionName,
        url: category.url, seriesCount: listing.series.length,
      });
      for (const s of listing.series) {
        manifest.series.push({
          id: s.id, name: s.name, title: s.title, url: s.url, standard: s.standard,
          manufacturer: s.manufacturer, region: s.region, shape: s.shape,
          description: s.description, manufacturingName: s.manufacturingName,
          categoryId: s.categoryId, sectionId: s.sectionId, sectionName: s.sectionName,
          expectedSections: s.count, isValid: s.isValid,
        });
      }
    }
  }
  await post("/manifest", manifest);

  // Pilot: set window.__DLUBAL_PILOT = N before running to fetch only N valid
  // series (plus one flagged invalid, if any) per category.
  let queue = manifest.series;
  const pilot = window.__DLUBAL_PILOT;
  if (pilot) {
    queue = [];
    for (const category of manifest.categories) {
      const inCategory = manifest.series.filter((s) => s.categoryId === category.id);
      queue.push(...inCategory.filter((s) => s.isValid !== false).slice(0, pilot));
      queue.push(...inCategory.filter((s) => s.isValid === false).slice(0, 1));
    }
  }
  state.total = queue.length;

  // --- fetch each series table --------------------------------------------
  state.phase = "fetching";
  const have = new Set(await (await fetch(RECV + "/have")).json());
  for (const series of queue) {
    if (state.stop) break;
    if (have.has(series.id)) { state.skipped++; continue; }
    state.current = series.url;
    try {
      const table = await api("GetSeriesTableJson", `id=${series.id}&TableSectionDescOrder=false&unitType=${UNIT_TYPE}`);
      if (table.seriesTable) delete table.seriesTable.previewImage;
      await post(`/series/${series.id}`, table);
      state.done++;
    } catch (error) {
      state.failed.push({ id: series.id, url: series.url, error: String(error) });
    }
    await sleep(DELAY_MS);
  }
  if (state.failed.length) await post("/errors", state.failed);
  state.phase = state.stop ? "stopped" : "finished";
  state.finished = true;
})().catch((error) => {
  window.__dlubal = Object.assign(window.__dlubal || {}, { phase: "crashed", error: String(error), finished: true });
});
