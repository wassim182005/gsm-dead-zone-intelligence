# GSM Dead-Zone Intelligence — HAICK 2026, Spatio-Temporal GSM Visualization

> **Business edition (branch `secondary`).** The same data, numbers and models as `main`, presented for executives. It opens on an **executive view** that answers three questions on one screen - *where are the biggest problems, how serious are they, what should we do next* - beside a dominant map, with a **5-step story** (T), whose history step scrolls to the 13-month chart. Scrolling down tells the time story in plain words: 13 months day by day, an hour-by-hour zoom down to single events, the daily rhythm (selected period vs the 13-month average, peak hour marked) and a calendar of every hour, each with a one-line, data-driven reading; the selected dates stay visible in the header, the panel, the timeline and the calendar. **⇄ Explore the full data** (or E) opens the complete analytical dashboard. The analytical edition is on `main`.

> **Jury quick start (5 minutes).** Run the app (see *1. Quick start*) and press **▶ The story in 5 steps**: where the problems are, how serious, when they happen (the 13-month history), a hidden incident near Oran, and what to do next. Then: click any day on the 13-month trace at the top (every chart follows), press **Show** on a zone, scroll down for the history, the fleet-bias evidence (4.1× fewer events at weekends shrinks to 1.8× per active area), the daily rhythm and the calendar. **⇄ Explore the full data** opens the complete analytical dashboard (compare periods, forecast tab, data reliability). Without WebGL 2 the map is drawn as SVG; without internet the offline basemap is used.

An interactive dashboard that turns one year of fleet telemetry (16.1 M "Signal GSM < 30 %" events,
Mar 2023 – Mar 2024) into an honest picture of **where, when and how badly** the GSM signal fails,
and of **how much we actually know** about each place and hour.

- **Opening headlines.** Six facts found in the data, each a hero number one click away from its evidence:
  - 22 % of all drop time in one Algiers zone;
  - the biggest hidden change (Oran, ×3.9 in one week);
  - 97 % of all GPS jumps in 8 days after the December collector restart;
  - 22 hotspots emerging and 12 fading;
  - 33 hotspots expected to rise next week;
  - the forecast backtest (86 % of test cell-weeks inside their 80 % interval).
- **Discover → Investigate (signature).** The dashboard finds hidden geographic changes by itself.
  It tests every r4–r6 hexagon on every pair of weeks on its *share* of national drops, using an exact
  binomial test with Benjamini–Hochberg FDR (nominal: drops are correlated, so findings are ranked
  leads, not verified changes), and labels each change *lasting*, *one-week spike* or
  *partly reverted*.
  - **#1:** a district 12 km SW of Oran jumped 889 → 3,500 drops in one week while national drops
    moved +0.3 %.
  - Each finding shows a sparkline of its weekly share, so a spike and a lasting change look different
    at a glance.
  - **One click** opens the change map at the resolution the change was tested at, flies there and
    shows a case card: what changed, how unusual it is, where exactly (down to the r7 cell that carries
    it), what happened next, how far to trust it, and what the forecast and its track record suggest
    doing. From there one can go down to the single drops.
- **Where to act first.** Ranked dead-zone *zones* with a recent trend and a rank check (does the
  ranking survive removing doubtful GPS data?).
- **Bivariate hexagon map.** H3 hexagons show *how often* drops happen (blue) and *how long* they last
  (orange) in one colourblind-safe 3 × 3 palette. Hexagon size follows the zoom level
  (r4 ≈ 1,770 km² nationally down to r8 ≈ 0.7 km² in a street). The legend is interactive: it shows
  cell counts, and a click isolates one class.
- **History.** ▶ Play animates the year week by week on a fixed colour scale, with a large week
  badge on the map and the playhead on the history ribbon. A *hotspot trajectory* view classifies
  every hotspot as persistent, emerging, fading or recurring, and draws the 22 emerging and 12 fading
  r7 cells as dots on top at any zoom.
  ◀ ▶ step and ⤢ zoom out move from a year to a single hour.
- **History ribbon on the first screen.** Under the map, one bar per day of the 13-month log: the
  window in ink, missing days hatched. Click a day to open it, drag across to pick a period.
- **Linked timelines.** A full-history overview with a brush drives an hourly zoom, which becomes a
  per-event Gantt chart for windows of 12 h or less. An hour × weekday rhythm view and a calendar are
  linked to the same window. Every chart shows logging gaps as hatched "no data", never as zero.
- **Event bias made visible.**
  - **Evidence map.** Each cell is labelled by what we observed there: drop start, recovery, or only
    passed through.
  - **Persistence + confidence map.** VSUP palettes fade cells that have too few observations.
  - **Uncertainty.** Every cell rate and persistence carries a Garwood (Poisson) / Jeffreys interval,
    and every forecast its 80 % interval and its own test-week record.
  - **GPS anomalies.** Speed > 200 km/h, out-of-country points, sessions never closed and frozen
    coordinates are flagged, not hidden.
  - **A measurement artefact, found.** 97 % of the year's GPS jumps fall in 17–24 Dec 2023, from the
    collector's restart after its outage until the rate drops back on 25 Dec. The Quality tab opens on
    that chart.
- **Interactivity.** Hover gives full tooltips; clicking a cell gives the inspector panel:
  - its start → end segments, coloured stationary or moving;
  - a daily series with confidence band;
  - a week heat-map;
  - a duration histogram.
  
  The dashboard also has stationary/moving, hour and day-type filters, and a two-period comparison
  with a change map tested cell by cell (binomial, BH-FDR; nominal q-values). The comparison ranks the places that moved most (excess drops),
  each one click from the map.
- **AI layer (bonus).**
  - LightGBM next-7-day hotspot forecast with calibrated 80 % intervals (quantile models, widened by a
    split-conformal rule for the largest cells), shown on the map with
    uncertainty. Each cell's forecast is explained by its two strongest SHAP drivers.
  - **Expected to rise next week**: an early-warning list. The cells are ringed on the forecast map
    and shown in a recent → forecast dumbbell chart (click to fly). On the four March 2024 test weeks,
    58 % of 220 flagged cell-weeks rose, against 32 % of unflagged cell-weeks at a similar level, and
    it held in each week (one season; no trend-only rule was tested against it).
  - **From discovery to decision.** Every forecast cell shows its own track record on the four test
    weeks (the interval the model gave a week ahead vs what happened) and, when it is flagged to rise,
    a transparent suggested action: *plan a field check* if its interval held in at least 3 of its 4
    test weeks, otherwise *watch* and escalate above the top of the interval. The rule is descriptive:
    it reads the same four weeks used to evaluate the forecast, so it is not validated on later weeks. The Oran case card drills down to the
    r7 cell carrying 82 % of the spike's extra drops beyond the national trend (432 → 2,613 drops): it is
    flagged to rise, but its interval held
    in only 1 of 4 test weeks (3 below: over-forecast), so the action is *watch*, not dispatch.
    Coverage (86 %) is a rate over cells, not a promise for one, and the dashboard says so. Read this
    way, the 33 flagged cells split into **16 to check and 17 to watch** (dark and blue rings); 14 of the
    17 were mostly over-forecast in the test weeks: their forecasts lean on older, higher levels. An
    interval-calibration chart shows why the record matters: across the 12,281 r7 cells with four test
    weeks, per-cell records are close to chance at their overall rate (83.5 %; 13.0 % held their interval
    in 2 weeks or fewer, 12.9 % expected, with slightly more very poor records than chance), but 17 of
    the 33 flagged cells did that badly. The list is
    also downloadable as next week's action list (CSV).
  - National fan chart, with its holiday adjustment plotted: a holiday on a workday or a Saturday cuts
    drops to 6–26 % of a normal day.
  - Isolation-Forest anomaly map.
  - Unusual days flagged by a robust regression of drops on fleet activity.
  
  Both forecasts are backtested against simple baselines on data they were not fitted on: the
  hotspot forecast on four held-out March 2024 weeks, the national forecast on a rolling-origin
  backtest (numbers in the **AI** tab and in [REPORT.md](REPORT.md) §4, with what the test weeks
  were and were not used for). The anomaly map and unusual days are screening aids with no ground
  truth, so they carry no accuracy claim. A **backtest map** shows each cell of a test week against
  its forecast interval.
- **Calm first screen.** The filters sit behind one chip that states them (highlighted when active), the map options behind one button, and every long explanation one click or hover away: nothing is removed, it is revealed on demand.
- **🎬 Guided tour.** Eight steps reproduce the five-minute demonstration. Each step sets the whole state, every filter included, so ◀ Back lands on the same view as Next and the tour is consistent whatever was set before. Step 3 plays the year week by week; step 5 frames one isolated drop of the Oran peak day, spelled out on the map; step 8 closes the Oran story with a prediction, its uncertainty and a decision written on the map.

Design, data-cleaning rules and validation are documented in **[REPORT.md](REPORT.md)**.

> **Data confidentiality.** The competition dataset is confidential. It is **not** in this
> repository, and neither is any record-level or cell-level derivative of it (`data/`, `*.parquet`,
> `*.csv` are git-ignored). Only aggregate statistics appear, in REPORT.md and `reports/*.json`; the
> cover image is synthetic. To run the dashboard, download the data from the competition page yourself.

---

## 1. Quick start

Requirements: **Python ≥ 3.12** (the pinned numpy 2.5, scipy 1.18 and scikit-learn 1.10 need it; developed and
tested on 3.13), about 8 GB free RAM and 2 GB disk. No GPU is needed.

```bash
git clone https://github.com/wassim182005/gsm-dead-zone-intelligence.git && cd gsm-dead-zone-intelligence
python --version          # must print 3.12 or newer; otherwise use e.g. `py -3.13` (Windows) or `python3.12`
python -m venv .venv
# Windows: .venv\Scripts\activate      macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

**Get the data.** Download it from the competition's *Data* tab, or with an authenticated Kaggle CLI:
`kaggle competitions download -c haick-2026-spatio-temporal-gsm-visualization`. Unzip it so the
monthly folders (`Mars 2023/`, `Avril 2023/` … `Mars 2024/`) sit under `Rapports Signal GSM/` in
the repo root. If you keep the data elsewhere, point the pipeline to it:

```bash
# Windows PowerShell: $env:GSM_RAW_DIR="D:\data\Rapports Signal GSM"
export GSM_RAW_DIR="/path/to/Rapports Signal GSM"
```

**Build the aggregates, then start the dashboard:**

```bash
python -m gsm.pipeline            # typed -> clean -> aggregate -> models -> insights (≈ 7 min on a 4-core laptop)
python -m app.main                # open http://127.0.0.1:8050
```

You can run a single stage: `python -m gsm.pipeline aggregate`. Each stage reads only the previous
stage's output, and the raw CSVs are never modified.

| Stage | Output (all under `data/`, git-ignored) | Time* |
|---|---|---|
| `typed` | `interim/typed/YYYY-MM.parquet`: the 3 raw CSV dialects parsed into one typed schema | ≈ 25 s |
| `clean` | `processed/events/YYYY-MM.parquet`: de-duplicated, flagged, H3-indexed events, plus `reports/clean_report.json` | ≈ 25 s |
| `aggregate` | `processed/`: hourly series, daily series, cell × day cubes r4–r7, per-cell statistics r4–r8 | ≈ 60 s |
| `models` | `models/`: hotspot forecast + backtest, national forecast, anomaly scores, unusual days, `model_card.json` | ≈ 5 min |
| `insights` | `models/changes.parquet` (week-over-week discoveries) and `models/trajectories.parquet` (hotspot trajectories) | ≈ 5 s |

\*Intel i7-1185G7 laptop, 16 GB RAM, Windows 11.

The dashboard only reads these pre-aggregated files: it starts in about 6 s and uses about 1 GB RAM.
Event-level queries (cell inspector, hour windows) read the monthly event parquet files with
predicate push-down. Map tiles come from CARTO; choose **Offline** above the map if the venue has
no internet.

**Tests** use synthetic rows only:

```bash
python -m pytest -q
```

**Before a demo**, with the dashboard running, drive every callback once (all time windows, map views,
zoom levels, compare periods, selection, discoveries, tour and tabs; 63 checks in about a minute):

```bash
python scripts/smoke_dashboard.py
python scripts/fuzz_dashboard.py 60 7     # random UI states (windows, filters, views, zooms, clicks): any server error is reported with its state
python scripts/verify_drill.py            # every discovery's r7 drill-down adds up to the totals the change test used
```

## 2. Five-minute demo script

**Presenter checklist** (10 minutes before):
1. Start `python -m app.main`, open **http://127.0.0.1:8050** in Chrome, press F11 for full screen and
   keep the browser zoom at 100 %. The map fits itself to the screen; 1366 × 768 and larger work.
2. Run `python scripts/smoke_dashboard.py`: every check must say PASS.
3. No internet? The basemap switches to **Offline** by itself; everything else is local.
4. In this business edition the app opens on the executive view: press **▶ The story in 5 steps** (or **T**) and click *Next*. The table below is the deeper analytical walkthrough, reached with **⇄ Explore the full data** (or **E**).
5. **Keyboard:**
   - **T** starts the tour; **→ / ←** move through it and **Esc** closes it.
   - Outside the tour, **Space** plays and pauses, and **→ / ←** step to the next or previous
     period.
   - **Z** zooms the time window out; **R** resets.
   - **P** (or **⛶ Present** above the map) switches to presentation mode for a projector: larger
     type, stronger contrast, the map's small print hidden.


| Time | Action | What to point out |
|---|---|---|
| 0:00 | Open the dashboard on the whole history (or press **🎬 Tour** for a scripted version of this demo) | KPIs show 16.1 M drops over 326 usable logging days. The history ribbon under the map shows all 397 days at once; the 71 days without data (Oct–Nov 2023 missing, a Dec 2023 collector outage) are hatched grey, never zero. Clicking a day there opens it everywhere. The **Headlines** box states six facts found in the data as hero numbers: 22 % of all degraded time in one Algiers zone, the biggest hidden change (×3.9), 97 % of GPS jumps in 8 days, emerging and fading hotspots, 33 hotspots expected to rise, and the forecast backtest. Each is one click away from its evidence. |
| 0:40 | **Frequency × duration** map at national zoom | The 3 × 3 legend reads as follows: dark blue = frequent short drops (dense northern road network); orange = rare but long (southern corridors); dark = frequent *and* long, the worst places. **Click the dark corner square of the legend** to isolate the frequent-and-long class. Press **👁** to see the same map with deuteranopia, protanopia or tritanopia: the classes stay distinct. |
| 1:20 | Zoom into Algiers | Hexagons refine automatically r4 → r8. Click a dark hexagon: the inspector shows its rate with 90 % CI, persistence, dead-zone type, start → end segments (stationary vs moving), daily series and duration histogram. **Click a start point** to isolate one drop (bold start → end, flags decoded in the inspector). Red lines are GPS jumps: shown and labelled. The drop counts in national totals, but its positions are never used on the drop maps (only the anomaly map scores it, at its end fix). |
| 2:10 | Press **▶ Play**, pause, then pick the **One hour** preset and press **▶ Play** again | On a long window Play steps the year week by week, with colour classes fixed so weeks compare; the October gap shows NO DATA, never "good coverage". On one hour it replays that day hour by hour on the day's fixed scale. At 1 hour the zoom chart becomes a Gantt of individual drops: drops already running are dotted, drops continuing after the hour are marked ▶. |
| 2:50 | **Evidence (bias)** and **Persistence + confidence** views, then the **Data quality** tab | A cell with no events is *unobserved*, not "good coverage". Faded colours mean too few events to trust; GPS jumps, frozen coordinates and never-closed sessions are counted, not hidden. The Quality tab opens on a discovery: **97 % of all GPS jumps fall in 8 days** after the December collector restart. That is a measurement artefact, never mapped. |
| 3:40 | **Discover** tab → **Investigate →** on finding #1 | The tab opens with a test: no detectable national trend (Mann–Kendall p = 0.28 on 11 months). The findings do not depend on it, because each is tested on shares. Each finding carries a sparkline of its weekly share. Found automatically: near Oran, 889 → 3,500 drops in one week while national drops moved +0.3 % (z = 39). The **verdict strip** shows the checks at a glance: significant, national total nearly flat, robust drops. The case card pins it to **Thursday 1 June 2023: 1,549 drops**, about 12× a usual day, from 07:00 to 21:00 at 201 positions: 703 moving, 302 stationary and 544 of unknown mobility. That fits an area-wide degradation better than a parked fleet; the card says plainly that drops alone cannot prove a network cause. It survives removing inferred and flagged drops (745 → 2,449) and is back to normal the week after. Click that day in the card to open it everywhere; **↓ Export case** downloads the card as a brief. In **Compare**, Oran tops *Where it moved most* (+2,608 drops). |
| 4:20 | Headline **33 hotspots expected to rise** → Show | The forecast map rings the 33 cells; the AI tab shows each one's recent level → forecast with its 80 % interval (click a row to fly there, the inspector gives its two SHAP drivers). The list's own backtest: 58 % of flagged cell-weeks rose vs 32 % of unflagged cell-weeks at a similar level, in each of the four weeks. The backtest table bolds the model in use; the national fan chart shows its holiday adjustment (a holiday on a workday or Saturday cuts drops to 6–26 % of a normal day). Close the Oran story: in its case card, **Open it in the forecast →** lands on the r7 cell carrying 82 % of the spike's extra drops, ringed; its own track record (1 of 4 test weeks inside the interval) turns the flag into *watch, escalate above 45*, not a dispatch. |

## 3. Repository layout

```
gsm/                  reproducible preprocessing (pure functions + a stage runner)
  io.py               raw file discovery; dates from folder + file name (names are inconsistent)
  ingest.py           3 CSV dialects -> one typed schema
  clean.py            de-duplication, GPS / duration anomaly flags, stationary vs moving, H3 indexing
  aggregate.py        midnight-safe hourly split, logging health, cubes, evidence D/R/P, CIs
  classify.py         evidence / dead-zone typology / uncertainty classes (shared with the app)
  models.py           anomaly, hotspot forecast, national forecast, unusual days (+ backtests)
  pipeline.py         python -m gsm.pipeline [typed|clean|aggregate|models]
app/                  Dash dashboard (python -m app.main)
  data.py             data store, window queries, H3 drill-down
  figures.py          all Plotly figures (map, timelines, calendar, inspector charts)
  palette.py          validated colour system (bivariate, VSUP, categorical)
  layout.py, panels.py, main.py, assets/style.css
scripts/profile_raw.py   raw-data profiling used for REPORT.md §1 (numbers only)
scripts/smoke_dashboard.py  end-to-end check of the running dashboard (every callback, over HTTP)
scripts/make_cover.py    writeup cover image (synthetic hexagons, no data)
tests/                unit tests on synthetic data
REPORT.md             design + pipeline + validation report
```

## 4. Licence

Code: MIT ([LICENSE](LICENSE)). All dependencies are OSI-licensed (BSD / MIT / Apache-2.0).
Map tiles: © OpenStreetMap contributors, © CARTO. The dataset belongs to the competition organisers
and is **not** covered by this licence.
