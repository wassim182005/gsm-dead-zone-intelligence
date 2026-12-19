# REPORT — GSM Dead-Zone Intelligence

HAICK 2026 · Spatio-Temporal GSM Data Visualization track.
This report explains what we found in the data, how the pipeline turns it into trustworthy
aggregates, why the dashboard looks the way it does, and how the AI layer was validated.
Every number here was produced by the code in this repository (`reports/*.json`,
`data/models/model_card.json`). None of them is hand-typed from memory.

## The business edition (this branch)

The same data, numbers and models as the analytical edition, presented for a decision-maker. It opens on an
**executive view**: a dominant map beside a brief that answers three questions in order.

- **Where are the biggest problems?** 31 % of all weak-signal time sits in 5 zones; the zone near Algiers alone holds 22 %.
  Each zone has a *Show* button that frames it on the map.
- **How serious is it?** About 2,878 hours of weak signal a day; 22 small areas got worse over the 13 months, 12 improved,
  276 stayed affected all year; a hidden ×3.9 incident near Oran (week of 28 May 2023).
- **What should we do next?** Fix the Algiers zone first; check 16 areas in the field next week and watch 17 more; ask the
  operator about the Oran incident (its case file is ready).

**Time story.** The masthead is the time instrument: the period controls and the 13-month trace, one bar per day, with the
selected period lit. Scrolling down: the 13 months day by day, an hourly zoom down to single events, the daily rhythm
(selected period against the 13-month average) and a calendar of every hour. Each chart carries a one-line reading that is
recomputed for the selected period and filters. A 5-step guided story (where, how serious, when, the Oran incident, what
next) takes about five minutes.

**Event bias, shown with data.** The data record only weak-signal events reported by a vehicle fleet, so they follow
where and when the fleet drives. A working day logs 4.1× more events than a Friday or Saturday; per active area (areas with
at least one event that day, the closest available proxy for where the fleet went) the gap shrinks to 1.8×. The chart
"Fewer events at weekends: better signal, or fewer vehicles?" shows both, indexed to the working day. Blank map areas are
unknown, never good coverage; the 61-day logging outage is hatched and labelled; every figure is per day with data.

**Forecast, with its evidence.** Action B shows the backtest as two bars: 58 % of the areas the forecast flagged rose above
their recent level the next week, against 32 % of unflagged areas of similar size. It is worded as a lead, not a
certainty, and each area's own track record decides between *check* (16) and *watch* (17).

**Design and reliability.** One type and colour system: Bahnschrift (DIN) for headings and figures; a petrol, mist and
white chrome that leaves colour to the data. Chart palettes were checked with a validator for lightness, chroma and
colour-vision separation; each colour has one meaning (blue = the selected period, grey dashed = the 13-month average,
orange = holiday-like days, rust = the problem that remains). Without WebGL 2 the map is drawn as SVG with the same
classes, hover and clicks; without internet the offline basemap is used. Accessibility: WCAG AA text contrast, page
language, visible keyboard focus, skip link, real headings, 24 px targets, reduced motion respected. Tested live at
1920×1080, 1536×864, 1366×768, 1280×720, 1024×768 and a 390 px phone; `scripts/smoke_dashboard.py` 63/63,
`scripts/fuzz_dashboard.py` 0 failures, `pytest` 21/21. **⇄ Explore the full data** opens the analytical edition
described in the rest of this report.

## At a glance

**What the data says** (16.1 M drops below 30 %, Mar 2023 – Mar 2024, 326 usable logging days):
- **Concentration.** One zone around Algiers, 0.04 % of Algeria's area, holds **22 % of all degraded
  time**. The top 5 zones (Algiers, Constantine, Oran, Batna, Annaba) hold 31 %. The top 7 keep
  their rank within ±2 when doubtful GPS data is removed. Bejaia (#8) falls to #18 without drops
  whose position was inferred.
- **Hidden change.** Testing every r4–r6 hexagon on every pair of weeks against the national split
  finds 4,995 significant changes (BH-FDR per resolution, de-duplicated across scales) that national
  totals hide.
  - Near Oran, drops jumped **889 → 3,500 in one week** while national drops moved +0.3 %, and fell
    back the next week.
  - Timimoun (56 → 444, Mar 2024) and Setif (58 → 355, Feb 2024) show lasting rises: more than half of the jump was still there over the next 3 weeks (Timimoun 59 %, Setif 92 %).
  - A change we first spotted in our own exploratory analysis, r4 cell 8438a11ffffffff ~150 km SW of Beni Abbes
    (196 → 570 drops, +82 % drop time, week of 11 Feb 2024), is recovered by the scan at rank 44 of 4,995 (a one-week spike).
- **Evolution.** At r7, 276 hotspots are persistent all year, 22 emerging (hot only since early
  2024) and 12 fading.
- **Bias.**
  - 63 days have no file and 8 are a logging outage: all are drawn as *no data* and excluded from
    every rate.
  - 38,962 GPS jumps are shown in red beside a selected cell, counted in national totals, and never placed on a hexagon. The header KPI
    counts the 35,741 that fall on usable logging days. The other 3,221 fall on outage days, 3,208 of
    them on 17 Dec, when logging resumed.
  - **97 % of them fall in 8 days: 17–24 Dec 2023.** That window starts when the collector restarted
    after its outage and ends abruptly on 25 Dec. On those days 9 % of drops jump a median of 342 km;
    on every other day the rate is 8 per 100,000. This is a measurement artefact, found in the data,
    and shown as the Quality tab's first chart.
  - 21 % of drops have no start position.
  - A blank map area is always *unknown*, never good coverage.
- **Forecast.** On unseen March 2024 weeks, the next-week hotspot forecast has 14 % lower error
  than the best naive baseline. Its 80 % interval covers 86 % of cell-weeks overall (marginal; small
  integer counts over-cover) and 78.5–90 % by forecast size, mid-size cells slightly under 80 %.
  - 33 r7 cells are expected to rise in the week after the data ends. When the same rule ran on the
    four test weeks, 58 % of 220 flagged cell-weeks rose, against 32 % of unflagged cell-weeks at a similar level.
    It held in each of the four weeks.
  - Each forecast is explained by its two strongest SHAP drivers.

**What the dashboard adds to a standard map:**
- six opening headlines, each a hero number one click away from its evidence;
- automatic *Discover → Investigate* cases, each with a sparkline of its weekly share;
- *Where to act first* zones with a sensitivity check;
- an interactive, uncertainty-aware bivariate legend;
- a live colour-blind preview;
- week-by-week *Play* on a fixed scale and hotspot trajectories;
- an event-level Gantt that shows cross-midnight drops;
- a backtest map of the forecast, and the rising cells ringed on the forecast map;
- the national forecast's holiday adjustment, plotted;
- an 8-step guided tour that sets the whole state at each step, every filter included.

All of it is regression-tested: 21 unit tests, and 63 end-to-end checks of the running app, plus a
headless-Chrome pass.

**Contents:**
1. Exploration and the questions that shaped the design
2. Data pipeline: rules, thresholds, intervals, H3
3. Visual encoding and UX choices
4. AI layer: models, validation, honest results
5. Quality assurance
6. Limitations and next steps
7. References

---

## 1. Exploration and the questions that shaped the design

### 1.1 What the data really is

We profiled all 334 daily files (`scripts/profile_raw.py` → `reports/profile_typed.json`) before
designing anything.

| Finding | Number | Consequence for the design |
|---|---|---|
| Events | 16,113,835 rows; 884 exact duplicates | The duplicates are removed. Nothing else is silently dropped. |
| Three file dialects | 184 comma files (Mar–Aug 2023, quoted coordinates); 148 semicolon + BOM files (Sep 2023–Mar 2024, **unquoted** `lon , lat`); 2 files with an extra `EventType` column | A naive CSV reader mangles the coordinates. Delimiters are detected per file (§2.1). |
| Missing calendar days | 63 of 397 days have no file: all of **Oct–Nov 2023** (61), plus 15 Dec 2023 and 31 Mar 2024 | Shown as hatched "no data", never as zero outages. |
| Collector outage | 8 days, 9–17 Dec 2023 (15 Dec has no file). On 10–16 Dec, 14–128 drops/day instead of ≈ 70 k. Two days are partial: 9 Dec (1,378 drops, mostly 05:00–09:00; 15 gap hours) and 17 Dec (32,015 drops, logging resumed around 10:00; 12 gap hours) | Detected automatically (§2.3) and excluded from every rate, the partial days included. That leaves 326 usable logging days. |
| Weekly rhythm | Fri–Sat weekend: Friday median ≈ 7.8 k events vs ≈ 65 k on workdays | Drops follow **fleet activity**, not only the network. Comparisons must normalise for this (§3.6). |
| Public holidays | Eid al-Fitr, Labour Day, Eid al-Adha, Independence Day, Islamic New Year, Mawlid and New Year all collapse to 6–22 % of a normal day | Shown as a day type and used as a filter. Forecasts use the official calendar (§4). |
| Missing start position | 3,403,186 events (21.1 %) have no `StartLongLat`; 16,557 have no position at all | When the start is missing, the event is anchored at its end position. This is flagged, and the share is shown per cell. |
| Durations | `TotalDuration` = end − start for 99.999 % of rows. Median 110 s, p90 498 s, p99 1,410 s; maximum **31.9 days** | 51 sessions > 24 h are never-closed telemetry and are excluded from duration statistics. |
| Intervals crossing boundaries | 939,856 events cross a clock hour, 2,500 cross midnight, 44 span ≥ 2 midnights | Outage time is split exactly over the hours it covers (§2.4). |
| GPS quality | 38,962 implied speeds > 200 km/h over > 1 km; 12 positions outside Algeria; 520,223 events at coordinates repeated on ≥ 30 days | Flagged as anomalies and shown in the Data-quality tab and on the map. |
| Displacement | median 296 m; 20.8 % of events move < 100 m between drop and recovery | Stationary drops and moving drops are separated (§2.2). |

### 1.2 The three questions that drove the design

1. **"No event" does not mean "good signal."** The data only records *failures*. A hexagon with
   no drops may have good coverage, or simply no vehicle passing. We therefore built an
   **evidence model** (§2.5): each place is classified by *what we actually observed there*. A
   drop starting there, the signal *recovering* there (the only positive evidence of coverage),
   or a degraded vehicle merely passing through. Places we never observed are shown as such.
2. **Is a change in drops a change in the network, or in the fleet?** Daily drops track fleet
   activity: weekends, Ramadan and holidays all move them. Raw counts would mislead, so
   comparisons use each cell's **share of national drops**, with a significance test and a
   false-discovery-rate control (§3.6).
3. **How sure are we about each number?** Half of the r8 hexagons have fewer than 5 events.
   Every rate carries an exact Poisson interval. The map uses **value-suppressing uncertainty
   palettes**, so a cell seen 3 times cannot look as alarming as one seen 3,000 times.

Alternatives we considered and rejected:
- **Kernel-density heat-maps.** They smooth over the road network and hide sample size.
- **DBSCAN clusters as the main map.** The thresholds are arbitrary and unstable across zoom
  levels. Hierarchical H3 aggregation gives the same "hotspot" reading and stays consistent
  between zoom levels.
- **Raw-count maps.** They mostly show where the fleet drives.

---

## 2. Data pipeline

`python -m gsm.pipeline` runs four stages: `typed → clean → aggregate → models`. Each stage reads
only the previous stage's parquet output, and the raw CSVs are never modified. All thresholds are
named constants in `gsm/clean.py`, `gsm/classify.py` and `gsm/aggregate.py`.

### 2.1 Ingestion (`gsm/io.py`, `gsm/ingest.py`)
- **Dates.** File names are inconsistent (`… 01-08.csv`, `…01-02-2024.csv`). The **day** comes
  from the file name and the **year/month** from the French folder name (`Août 2023`). A file
  whose name disagrees with its folder raises an error instead of being mis-dated.
- **Delimiter.** The delimiter is detected per file from the header. The BOM is stripped. The
  9 documented columns are kept, and the stray `EventType` column is dropped.
- **Parsing.** Timestamps use `dd/mm/yyyy HH:MM:SS`. Durations use `HH:MM:SS`, where hours may
  exceed 23. Coordinates are split as `lon, lat`. Rows that fail to parse are **kept with nulls**
  and flagged later.

### 2.2 Cleaning rules (`gsm/clean.py`)

Every event gets a bit-mask of flags. Rows are flagged, not deleted.

| Flag | Rule | Events |
|---|---|---|
| `NO_START_GPS` | `StartLongLat` missing → anchor on `EndLongLat` | 3,403,067 |
| `NO_GPS` | both positions missing (time series only, not mapped) | 16,557 |
| `OUT_OF_AREA` | a position outside Algeria's bounding box (−8.8…12.1 E, 18.9…37.2 N) | 12 |
| `GPS_JUMP` | implied speed > **200 km/h** *and* displacement > **1 km** | 38,962 |
| `SPEED_SUSPECT` | 140–200 km/h over > 1 km | 2,459 |
| `DUR_ZERO` | duration 0 s | 4,075 |
| `DUR_GT_6H` | 6–24 h (very long but plausible: parked in a dead zone) | 62 |
| `DUR_GT_24H` | > 24 h = session never closed → duration excluded | 51 |
| `TIME_INVALID` | unparseable end / duration, or end < start | 110 |
| `FIXED_POINT` | the exact same coordinate seen on ≥ **30** distinct days (depot, car park or frozen GPS) | 520,223 |

**Mobility class:**
- **stationary:** start → end displacement < **100 m**. GPS noise is ≈ 10–30 m at 5 decimals.
- **moving:** ≥ 100 m.
- **unknown:** a position is missing, or the event is a GPS jump / out of area.

The split is 3.36 M stationary, 9.31 M moving and 3.44 M unknown. A moving drop shorter than
**120 s** is *brief*, which points to a shadow zone or tunnel crossed at speed.

**Location policy:**
- GPS jumps and out-of-area events get **no** map cell, because their position cannot be
  trusted. They are still counted in the time series and in the data-quality views.
- The **anchor** cell is where the drop started. The **end** cell is where the signal recovered.

### 2.3 Logging health: missing vs outage vs healthy (`aggregate.logging_health`)

With thousands of vehicles reporting, a clock hour with **zero** drops nationwide means the
collector is down, not that the signal is perfect.

| Level | Status | Rule |
|---|---|---|
| Hour | `missing` | no file for that day |
| Hour | `gap` | 0 events started, while that weekday-hour normally has ≥ 100; or the hour is on an outage day with < 5 % of its usual volume |
| Day | `outage` | ≥ 6 gap hours |
| Day | usable | `ok` days only |

All rates are divided by the number of **usable** days in the window, so a cell is never
penalised or flattered by logging gaps.

### 2.4 Time intervals: midnight, multi-day, hour boundaries (`aggregate.hourly_overlap`)

Each event is expanded over every clock hour it overlaps (`datetime_ranges` from its start hour
to its end hour). For each hour we compute:

| Metric | Definition |
|---|---|
| `outage_s` | exact overlap seconds |
| `active` | events overlapping the hour |
| `started` | events starting in the hour |

The split is midnight-safe and multi-day-safe. Unit tests check that it **conserves** total outage
seconds and that an event ending exactly on `hh:00:00` is not counted in the next hour.

Some drops have an unknown duration: 161 were never closed, lasted over 24 h or have an invalid
time.
- Each still counts as *started* in its start hour, with zero degraded seconds, so the hourly and
  daily drop counts agree on every day.
- An earlier version left these drops out of the hourly table, so hourly charts showed up to
  2 fewer drops per day than daily ones. A review caught it.

Two more consistency fixes came from that review:
- The window KPI once summed 16 M Int32 durations, which wrapped around to a negative mean drop
  when an hour filter was set. Every duration sum is now cast before adding.
- GPS-jump drops are now described exactly. They count in national totals and timelines, but their
  positions never place a drop on the drop maps, in a zone or in the moving/stationary split. The one
  exception is the anomaly score (§4.3), which scores each jump at the r7 cell of its fresh end fix,
  since its impossible speed is exactly what makes it anomalous. For windows
of 12 h or less, the zoom chart becomes a Gantt of individual drops, clipped exactly at the window
edges.

### 2.5 Spatial model: H3, evidence and typology (`gsm/aggregate.py`, `gsm/classify.py`)

**Grid.** We use the Uber H3 hexagonal grid. Hexagons have equal area and uniform neighbours, so
there is no MAUP artefact from rectangular tiles, and their hierarchy is exact.
- Events are indexed at **r8** (≈ 0.74 km², edge ≈ 460 m, about a street block).
- Coarser levels are exact parents.
- The map picks the resolution from the zoom level, which keeps the national view uncluttered
  and the city view detailed:

| Map zoom | < 5.3 | < 6.7 | < 8.1 | < 9.5 | ≥ 9.5 |
|---|---|---|---|---|---|
| H3 | r4 (1,770 km²) | r5 (253 km²) | r6 (36 km²) | r7 (5.2 km²) | r8 (0.74 km²) |

**Evidence per cell.**
- **D** (drops): events starting in the cell.
- **R** (recoveries): events ending in the cell. This is positive coverage evidence.
- **P** (passes): r7 cells on the straight start → end path of moving drops ≤ 30 km, endpoints
  excluded.

| Class | Rule | Meaning |
|---|---|---|
| sparse | D + R + P < 5 | too little evidence |
| pass | D = 0 and R = 0 | only crossed while degraded |
| recovery | R > 2 D | signal mostly *comes back* here |
| core | R < 0.5 D | signal drops here and recovers elsewhere |
| edge | otherwise | coverage boundary |

**Dead-zone typology** (the first matching rule wins). A type is a claim about persistence and
recurrence, so it is only given to cells with **≥ 30 drops in a window of ≥ 7 usable days**. Anything
less stays *not enough evidence to type*: a one-day window never produces a "stationary dead zone".

| Type | Rule |
|---|---|
| stationary | ≥ 25 % stationary drops and degraded on ≥ 10 % of usable days |
| brief | ≥ 50 % moving and ≥ 50 % of those < 2 min |
| route | ≥ 50 % moving and degraded on ≥ 25 % of days |
| occasional | everything else |

**Statistics per cell and window:**

| Statistic | Definition |
|---|---|
| Rate | drops per usable day, with an exact **Garwood** 90 % Poisson interval |
| Persistence | share of usable days with ≥ 1 drop, with a **Jeffreys** 90 % interval |
| Duration | mean / median / p90 drop duration |
| Shares | stationary / moving / brief / long drops |
| Anomalies | anomaly share |
| Fixed points | fixed-point share |
| Anchor fallback | share of events anchored on the end position |

**Reliability:** *reliable* n ≥ 30 (the Poisson CI is narrower than about ±30 %), *uncertain*
5–29, *sparse* < 5.

**Pre-aggregation for speed:**
- Whole-history cell tables at r4–r8.
- (cell × day) cubes at r4–r7, which serve any window of whole days in milliseconds.
- Hourly national and r4-regional series.
- Sub-day windows and the cell inspector read the monthly event parquet files with predicate
  push-down. A cell drill-down is a single integer **range filter**, because H3 children of a cell
  occupy one contiguous id range (unit-tested).

### 2.6 Automatic discoveries (`gsm/insights.py`, stage `insights`)

National totals hide local change: a week can be flat nationally while one district triples. Both
discovery methods judge a cell on its **share of national drops**, so Ramadan, holidays or a quieter
fleet are never mistaken for a change of the network.

**No detectable national trend.** Over the 11 months with data, monthly medians of workday drops
per active r7 cell (an exposure-normalised rate) went from 15.5 to 14.8, with Mann–Kendall p = 0.28.
The median drop stayed at 109 s (p = 0.62).
- Eleven monthly points have little power, so this does not prove the network stood still.
- The discoveries do not rest on it: each is tested on the cell's share of national drops.

The Discover tab opens with this test, computed live.

**Week-over-week changes (Discover tab):**
1. Weeks run Sunday to Saturday, matching the Algerian work week. A pair of consecutive weeks is
   compared only if both have ≥ 5 usable logging days.
2. For every cell at r4, r5 and r6, an **exact two-sided binomial test** of its count in the later
   week, given its total over the two weeks, against the national split (H0: the cell keeps its share).
3. **Benjamini–Hochberg** FDR over every cell and week pair tested at that resolution.
4. A finding needs q < 0.001, a share ratio ≥ 1.5× (or ≤ 1/1.5) and ≥ 60 drops in the two weeks.
5. **De-duplication across scales:** one finding per week, r4 region and direction, at the
   resolution where it is strongest. Each finding is drilled down to the r6 child that carries most of
   the excess.
6. **What happened next.** The fraction of the jump still present over the next 3 usable weeks:
   retained = (share after − share before) / (share now − share before). Here 0 means fully back
   and 1 means fully held. The formula also works when the share before is 0, where a ratio would
   divide by zero. The reversal of a spike is folded into the spike.

| Episode | Retained fraction of the jump |
|---|---|
| lasting | ≥ 0.5 |
| one-week spike / dip | ≤ 0.2 |
| partly reverted | in between |
| no data after | the next weeks are not usable |

A change from zero drops is shown as *new* (0 → n), never as a percentage. A review caught an
earlier ratio rule that called 0 → 275 → 0 → 0 → 0 "lasting +27,400 %". With the retained fraction
it is a one-week spike.

Ranking uses the standardised excess z = (observed − expected) / √(expected·(1 − p0)).

A change from our own exploratory analysis is recovered by the scan without being told where to look. In the
week of 11 Feb 2024, r4 cell 8438a11ffffffff (151 km SW of Beni Abbes) rose from 196 to 570 drops (+191 %) while
national drops changed +0.34 %. Its drop time rose 82 %; z = 13.5, q = 1.2e-40, rank 44 of 4,995; it is a
one-week spike (19 % of the jump retained). Stronger cases exist:
- **#1:** an r6 cell 12 km SW of Oran jumped 889 → 3,500 drops in the week of 28 May 2023
  (national +0.3 %) and fell back the next week, a one-week spike.
- **Lasting rises:** near Timimoun (56 → 444, Mar 2024) and Setif (58 → 355, Feb 2024); near Saida a 5× jump (136 → 716, Sep 2023) was mostly gone the next weeks, a one-week spike.

**Hotspot trajectories (map view *History: hotspot trajectories*):**
- **Months used:** the 11 months with ≥ 15 usable days (Oct–Nov 2023 have no data).
- **Hot month:** a cell is *hot* in a month when it is reliable (≥ 30 drops) and in the top 10 %
  of drop rates.
- **Trend:** the Mann–Kendall statistic on the cell's monthly national share.

| Trajectory | Rule |
|---|---|
| persistent | hot in ≥ 75 % of the months |
| emerging | hot in ≥ 2 of the last 3 months, never in the first 3, rising share (τ > 0) |
| fading | hot in ≥ 2 of the first 3 months, never in the last 3, falling share (τ < 0) |
| recurring | hot in ≥ 3 months, on and off |
| sporadic | hot in 1–2 months |

The tooltip shows the cell's month-by-month pattern (●/○) and its trend.

Limits:
- A fall in drops can mean fewer vehicles went there, because the log records only drops. The
  investigation card says so on every decrease.
- Weekly tests are many. Benjamini–Hochberg is applied per resolution under a binomial null; drops of
  one session are correlated (overdispersion), so the q-values are nominal and optimistic, and the
  4,995 are a de-duplicated union with no single FDR guarantee. A finding is a ranked lead to
  investigate, not a verified change.

---

## 3. Visual encoding and UX choices

The layout follows one reading path: **filters (one row) → KPIs → map + inspector → linked
timelines**. Every view answers the same window and filters, and the window is shown in words
next to each title.

### 3.1 Bivariate map: frequency × duration (rubric: visual encoding)

**Classes.** The 3 × 3 classes are terciles:
- of **log drops per usable day**, the blue arm (frequency);
- of **mean drop duration**, the orange arm (duration).

The class breaks are computed on reliable + uncertain cells of the *whole* current table, not the
visible viewport, so colours do not jump while panning.

**Reading the palette.**
- The corner colours read as plain language: light grey = rare and short; blue = frequent and
  short (dense road network, brief shadows); orange = rare but long (isolated corridors);
  near-black = frequent *and* long, the worst places.
- The mixed colours come from multiplying the two arms. The bivariate scheme follows Stevens'
  construction and is validated, not eyeballed. With the `dataviz` validator, all 36 colour pairs
  were tested in OKLab under simulated protanopia and deuteranopia (Machado et al. 2009; tritanopia
  is reported too).

**Validator result.**
- The worst colour-vision-deficiency separation is **ΔE 10.6**, which passes the ≥ 8 target.
- The worst normal-vision separation is ΔE 14.9. It occurs on a *diagonal* pair, never on two
  classes adjacent on one axis.

**Secondary encodings.** These cover the borderline pair and colour-blind readers:
- a numeric legend with the actual break values;
- full numbers in every tooltip;
- univariate *Frequency only* / *Duration only* views.

**Sparse cells** (< 5 events) are a flat light grey (`#e4e4e4`), never a data colour.

**An interactive, self-explaining legend.**
- Each of the nine squares shows **how many cells** fall in its class, and its tooltip says it in
  words (e.g. "Frequent and long drops: 26 cells in view").
- **Clicking a square isolates that class** on the map: the other cells fade to a neutral grey.
  The same click again, another view or Reset restores everything.
- So the question "where are drops both frequent *and* long?" is one click, and the classes can be
  checked one by one. This also helps readers who find a 3 × 3 scheme hard to decode, whatever
  their colour vision.

**Colour-vision preview (👁 in the map toolbar).** One button cycles the whole live dashboard
through deuteranopia, protanopia and tritanopia. It uses the Machado, Oliveira & Fernandes (2009)
simulation matrices as an SVG colour filter applied in linear RGB, the WebGL map included. A juror
can check on the screen what the validator computed: the nine bivariate classes stay distinct.
Under deuteranopia, for example, the orange arm turns olive and the blue arm stays blue.

**Stable colours across time.**
- Class breaks are terciles of the cells in view, which gives the best contrast for any window.
- During **Play**, the breaks are frozen to the whole-history terciles, so a week is compared on
  the same scale as every other week.

### 3.2 Showing uncertainty: VSUP

Uncertainty is also part of the main bivariate map. A cell with 5–29 drops keeps its class colour
but is drawn **faded** (opacity 0.45 vs 0.9), and the legend says so: a reader sees at once which
patterns rest on thin evidence. Cells with < 5 drops stay unclassified grey.

The *Persistence + confidence*, *Frequency only*, *Duration only* and *AI forecast* views use
**value-suppressing uncertainty palettes** (Correll, Moritz & Heer, CHI 2018):

| Cell reliability | Value classes | Colours |
|---|---|---|
| reliable | 4 | full colour |
| uncertain | 2 | blended toward grey |
| sparse | 1 | neutral grey |

Uncertainty literally *removes resolution* from the map. Uncertainty is also spelled out in words
and numbers:
- the tooltip gives the 90 % CI;
- the inspector shows the cell's daily series with a confidence band;
- the forecast legend reads "narrow / medium / wide 80 % interval".

### 3.3 Missing data vs healthy coverage (rubric: event-bias)

| Situation | How it is shown |
|---|---|
| Day or hour with no file, or a collector outage | **hatched grey bars** ("NO DATA") in the overview, zoom and calendar. Never zero, never a colour of the data scale. Tooltips say *why* (missing file / logging gap). |
| Place never observed | no hexagon (basemap only) |
| Place observed but with < 5 events | flat light-grey hexagon |
| Observed coverage | **Evidence** view: recovery zones (blue) are the only positive evidence of coverage, distinct from dead-zone cores (orange), edges (aqua) and crossed-only cells (grey) |
| GPS drift / anomalies | the **Data quality** tab shows the logging status of every day, the daily share of drops without a start position, the fleet footprint (active r7 cells per day) and every flag count. The **AI** tab lists the strongest anomalous drops with a reason, and the *AI: anomaly score* map shows where they cluster. Anomalous positions are never mapped as dead zones. When a cell is selected, the **GPS jumps** that start or end in it (implied speed > 200 km/h over > 1 km; 38,962 in total) are drawn as **red start → end lines labelled "never on a hexagon"**. These drops still count in national totals, durations and timelines: the drop happened. Only their positions are ignored, so they get no hexagon, no zone, no forecast input (only the anomaly score uses them, at their end fix) and no moving/stationary class (mobility "unknown"). No single coordinate holds more than 0.1 % of the jumps, so they are scattered fix errors, not one bad default position. |
| How much the conclusions depend on doubtful data | the *Quality* tab recomputes the whole-history drop-time ranking of the priority zones exactly from the events, once without drops whose position was inferred from their end point and once without any GPS- or session-flagged drop. Over the top 20 zones, Spearman ρ = **0.85** without inferred positions (8 of the top 10 stay in the top 10) and **0.998** without flagged drops (10 of 10). The ranking is robust, and its main sensitivity is the 21 % of drops without a start position. |
| A measurement artefact in time | the Quality tab opens with the daily GPS-jump rate on a log scale. 97 % of the year's 38,962 jumps fall in 17–24 Dec 2023: from the collector's restart after its outage (logging back around 10:00 on 17 Dec) to 24 Dec. On those days 9 % of drops jump a median of 342 km; every other usable day has 8 per 100,000, and on 25 Dec the rate is back to normal. A jump is a position error, so these drops count in national totals but never reach a hexagon. The rest of that week looks normal (median displacement 0.35 km), so the week stays usable. One of the six opening headlines leads here. |
| A whole window without data | when the chosen window has no usable logging day (for example a week of October 2023), the map shows a **NO DATA** overlay on the basemap instead of an empty map that could pass for good coverage. |

### 3.4 Categorical and diverging palettes
- **Categorical maps** (typology, evidence) use only the first three validated slots: blue
  `#257de0`, orange `#f47230`, aqua `#00b894`. Neutral greys stand for "occasional/mixed" and
  "too little evidence". Hues follow the category, never its rank.
- **Change map:** blue (decrease) → grey midpoint → red (increase). It has 5 classes: halved /
  −20 % / no significant change / +25 % / doubled.
- **Status red** is reserved for data faults: logging outages (Data-quality tab) and GPS jumps on the
  map. It always comes with a label.
- Light theme only, chosen for projector legibility. The font is the system sans.

### 3.5 Linked timelines: from full history to one hour (rubric: historical)

1. **Overview** of the whole history:
   - daily bars coloured by day type: workday, Fri–Sat weekend, holiday-like;
   - hatched no-data bars;
   - shaded Ramadan periods;
   - ▲/▼ markers for unusual days (§4.4);
   - a range slider.
   
   Brushing or using the range slider sets the global window. The metric can be switched between
   events, outage hours, mean duration and drops per active cell; the last one is an exposure
   proxy.
2. **Zoom** follows the window:
   - hourly outage-minutes, started or active events when the window is ≤ 31 days;
   - exact daily totals of the hourly split for longer windows;
   - a **Gantt of individual drops** when the window is ≤ 12 h. Its title states exactly what is
     drawn, e.g. "the 250 longest of 5,675 drops started nationwide + 213 already running".
     - Drops already running when the window opens are **dotted**.
     - A ▶ at the right edge marks each drop that **continues** after the window.
     - So cross-midnight and long drops stand out instead of being clipped.
   
   When a cell is selected, the zoom shows that cell's region or events.
3. **Rhythm:** hour-of-day profile of the window against the whole history, by day type. This
   shows seasonality within the day. **By month (small multiples)** gives one row per month, each
   row the share of that month's drops in each clock hour, so the *shape* of the day is compared,
   not its volume. A dot marks each month's peak hour, and Oct–Nov 2023 show as no data.
   - On workdays the morning peak sits at **10:00 in spring and summer 2023** and at **11:00 from
     December 2023 to March 2024** and in both Ramadan months. Algeria keeps no daylight saving
     time, so the working day starts earlier in the long-day months.
   - The evening share (17–23 h) is 10.7 % in Jul–Sep against 8.5 % in Dec–Jan, and 7.2 % during
     Ramadan.
4. **Calendar:** day × hour heat-map of the window with hatched gaps. It shows weekly and
   seasonal patterns at a glance.
5. **▶ Play** animates every linked view at the scale of the window. On a one-hour window it
   replays that day hour by hour, on the day's terciles scaled to one hour; on a one-day window it
   steps day by day. On anything longer it steps through the 13 months. Each of those steps is one
   Sunday-to-Saturday week, matching the Algerian work week, and takes 2 s.
   - While it plays, the map's colour classes are **fixed to the whole-history terciles**, so a
     bad week really looks worse than a good one. Rates are per usable day, so a week and the
     whole year share units. The legend says when the scale is fixed.
   - Weeks without data show the NO DATA overlay rather than an empty map.
   - A large date badge on the map ("▶ week of 12 Mar 2023", or the day and hour when replaying a
     day) shows which step the map is on, with a 20-block progress bar through the 13 months. The
     map renders a little slower than the KPIs, and the badge always matches the map it sits on.
   - Any manual choice of window pauses it: a preset, a brush, a calendar click or Reset.

The presets cover whole history, last 4 weeks, Ramadan 2023, summer 2023, winter 2023-24, the
December outage, one week, one day and one hour. Hour-of-day, day-type and stationary/moving
filters apply to every view.

### 3.6 Comparing periods

The **Compare** tab puts the current window (A) against period B. The choices for B are:
- the previous period of equal length;
- the same weekdays 52 weeks earlier (this keeps the weekly rhythm aligned and has no
  29-February problem);
- the whole history, Ramadan 2023, summer 2023 or winter 2023-24.

The tab shows side-by-side KPIs and the daily and weekly rhythms. Three rules keep the comparison
honest:
- **B never contains A's own days.** B = "whole history" with A = Ramadan 2023 becomes "everything
  except Ramadan 2023", a valid disjoint baseline.
- **Nothing valid to compare means a refusal, not a number.** This covers B before the log, B
  entirely inside A, and B without a usable logging day, e.g. the previous period of December 2023
  falls in the missing Oct–Nov files. An earlier version printed +60,050 % for whole history vs
  "previous period".
- **For a window shorter than a day, B keeps only A's clock hours**, so an hour is never compared
  with a whole day.

**Three time quantities, never mixed** (KPI cards and zoom chart):

| Quantity | Definition | Where |
|---|---|---|
| Drops started | drops whose start falls in the window | KPI *Drops started*, zoom *Started* |
| Degraded time | degraded time **accumulated inside** the window, every drop split at hour boundaries; exact for any hour-aligned window | KPI *Degraded time*, zoom *Outage-min* |
| Drop duration | the **full** duration of the drops that start in the window | KPI *Mean drop* |
| Active | drops running at any time in an hour | zoom *Active* |

For a window shorter than a day, the per-day KPI becomes **per hour** and is compared with **the
same clock hours on an average day of the same type** (e.g. "+10 % vs the same hours on an average
workday"). A window without any usable logging day shows **no data** on every KPI, never "0" or
"−100 %".

The **Change vs period B** map tests, for every cell, whether its *share of national drops*
changed. It uses an exact two-sided binomial test on the A/B split of the cell's drops under
H0 = the national A/B split, with **Benjamini–Hochberg FDR 5 %** correction. Only significant
cells (with ≥ 5 drops in A + B) are coloured.

Testing shares instead of raw counts removes fleet-activity effects. Ramadan, for instance, lowers
drops everywhere and would otherwise paint the whole country blue. Cells with drops in only one of
the two periods are included, so a dead zone that disappeared shows as a significant decrease.

**Where it moved most.** The Compare tab ranks the places that changed, r6 cells of ≈ 36 km², each
with a Go button to the change map. A place is listed when:
- its share of national drops passes the same test (BH-FDR 5 %);
- it has at least 30 drops in A or B.

The ranking uses the **excess**: drops in A minus what the cell's share in B predicts for A's
national total. For the Oran week against the week before, the first row is Oran 12 km SW:
889 → 3,500 (share ×3.92), an excess of +2,608, checked by hand from the day table.
- **Readable, but not the test's own null.** The excess is chosen to be easy to read. The binomial
  test conditions on the cell's A + B total. Its expected value is therefore slightly different, and
  its ranking can differ a little.
- **The q-values are optimistic.** Drops of one session are not independent. That is why the list
  needs ≥ 30 drops and is read by size, not as proof.
- **Guard.** If either period has fewer than 30 drops in total, no list is shown, rather than every
  cell looking "significant".

The comparison is computed only while its tab is open, so it never slows ▶ Play.

### 3.7 Interactivity (rubric: interactivity)

- **Discover → Investigate (signature feature).** The *Discover* tab lists the strongest automatic
  findings (§2.6), each with a sparkline of its weekly share and the change week in orange.
  **Investigate →** then does seven things in one click:
  1. sets the change week as window A and the week before as B;
  2. opens the significance-tested change map;
  3. flies to the place and selects the cell;
  4. opens an **investigation card**. A **verdict strip** comes first, one chip per check:
     - ✔ significant (z);
     - ✔ the national total was nearly flat (|change| < 15 %; the test uses shares either way);
     - ✔ robust to data quality (robust drops before → after);
     - the episode (lasting or spike);
     - the forensic signature.

     A failed check turns its chip amber. The card then says what changed (counts, national
     context, share ratio, drop time), how unusual it is (z, q) and what happened next (lasting,
     spike, partly reverted);
  5. completes the card with how far to trust it: the share of drops placed by their end point,
     flagged drops, stationary share, and a caution on decreases;
  6. adds a week-by-week chart of the cell's national share, plus a button to the r6 sub-cell that
     carries most of the excess;
  7. adds **forensics**, computed from the cell's own drops over the week before, the change week
     and the week after:
     - a daily chart that splits *robust* drops (exact position, no flag) from the rest, and that
       opens any day on click;
     - the peak day hour by hour against a usual day;
     - a measured signature: hours covered, distinct positions, median duration, and mobility in
       **three** classes (moving, stationary, unknown). An unknown drop lacks a start or end
       position and is never counted as moving. The card says which pattern the signature fits
       ("an area-wide degradation" or "vehicles stopped in a few places"). It also states that a log
       of drops cannot prove a network cause: heavy local traffic would look similar.

  For the Oran case the card shows:
  - **Thursday 1 June 2023: 1,549 drops**, about 12× a usual day, from 07:00 to 21:00 at 201
    distinct positions: 703 moving, 302 stationary and 544 of unknown mobility. Where mobility is
    known, moving drops outnumber stationary ones 2.3 to 1. The median drop lasts 1.9 min.
    (An earlier version printed "81 % not stationary". That merged the unknown drops into
    "moving", and a review caught it.)
  - robust drops 745 → 2,449, and 738 the week after.

  From there, the drop segments and the isolated-drop card give the event-level evidence.

- **Tooltips** on every mark. A map cell shows:
  - its drops, rate and 90 % CI;
  - mean duration and persistence;
  - stationary and brief shares;
  - recoveries and passes;
  - evidence, typology and reliability.
- **Click a hexagon:** the inspector opens with:
  - badges and plain-language insights;
  - statistics with CIs;
  - the cell's **start → end segments** drawn on the map, coloured *stationary* (aqua dot) vs
    *moving* (violet line), with recovery points;
  - its daily series with confidence band;
  - a weekday × hour heat-map;
  - a duration histogram.
  
  Its region's hourly series appears in the zoom chart.
- **Segment isolation (StartLongLat → EndLongLat):** with a cell selected, every drop's start point is
  a hoverable target.
  - **Hover** a start point: the tooltip gives the drop's start and end time, duration, distance,
    implied speed and logged signal, plus its start and end coordinates.
  - **Click** it to isolate that drop. It is drawn bold from "signal lost" to "signal back",
    and every other drop is dimmed to 22 %.
  - The inspector then shows an **Isolated drop** card. It adds the drop's quality flags in plain
    words (e.g. "no start position: drawn at its end point", "GPS jump: position discarded").
  - GPS jumps can be isolated the same way, so a juror can check why one was rejected.
- **Opening headlines.** On the whole-history view, six facts computed from the data come first.
  Each is a hero number with one line of context, one click away from its evidence:
  1. **22 %**: one Algiers zone (0.04 % of Algeria's area) holds 22 % of all degraded time, and the
     top 5 zones hold 31 %;
  2. **×3.9**: the biggest hidden change (Oran, 889 → 3,500 drops in one week), with a sparkline of
     the cell's weekly drops;
  3. **97 %**: the share of GPS jumps that fall in 17–24 Dec 2023, after the collector restart. It
     leads to the Quality tab;
  4. **22↑ 12↓**: emerging and fading hotspots, against 276 persistent ones (r7);
  5. **33**: hotspots expected to rise next week. It opens the forecast map, where they are ringed;
  6. **86 %**: the forecast backtest's interval coverage, with 14 % lower error than the naive
     baseline.
- **Where to act first (Inspect tab, no selection).** The zones of touching hot r7 cells for the
  window (`gsm/zones.py`). A hot cell is reliable (≥ 30 drops), in the top 10 % of drop rates and
  degraded on ≥ 25 % of usable days.
  - Zones are ranked by **degraded time per usable day**. Each row shows its size, its stationary
    share and its **trend**: its national share in the window's last 4 weeks vs the whole window.
  - Each row also has a **rank check**, a sensitivity analysis on the **same metric as the
    ranking**. The zone's drop-time rank is recomputed exactly from the events, once without drops
    placed by their end point (no start GPS) and once without drops carrying any GPS or session
    flag. A rank within ±2 is *robust*; otherwise the shift is shown. An earlier version checked a
    count ranking against a time ranking; a review caught it.
  - **Go** flies to the zone and opens its worst cell.
  - **↓ Download the action list** exports the zones for the window as a CSV, generated locally:
    priority, place, position, size, drop hours per usable day, persistence, stationary share,
    trend, rank shift and worst r7 cell. A field team can take it away.
- **↓ Export case (investigation card).** The card, exactly as shown, becomes a Markdown brief an
  engineer can file or forward. It holds the verdict checks, what changed, how unusual it is, what
  happened next, the forensics and the caveats. The card's own component tree is rendered to
  Markdown, so the brief can never disagree with the screen.
- **Discoveries here (inspector).** Every inspected cell lists the automatic discoveries that concern
  it: the cell itself, the coarser cells containing it, or finer cells inside it. Each has an
  *Investigate* button, so any hexagon on the map leads to its documented changes.
- **Forecast in context (inspector, r5–r7).** The cell's last 12 usable weeks are shown as bars,
  followed by next week's forecast as a point with its 80 % interval, so the AI estimate is read
  against the history it extends. The inspector header names the nearest town
  (e.g. "Algiers · centre 36.7616 N").
  - For the whole history: Algiers (206 cells, 630 drop-hours per usable day), then Constantine,
    Oran, Batna and Annaba. The top 7 are robust; Bejaia (#8) shifts by 10.
- **Time navigation.**
  - ◀ ▶ step the window by its own length (hour, day, week…).
  - ⤢ zooms out: hour → day → week → month → whole history.
  - ▶ Play animates the weeks.
  - The time-window menu shows the matching preset, or *Custom window* after a brush, step or
    investigation.
- **Guided tour (🎬 Tour).** Eight steps that set the whole dashboard state, every filter included,
  and explain it:
  1. the year at a glance;
  2. isolating the worst class;
  3. the year in motion: Play runs week by week on a fixed colour scale, with the week badge on the map
     and the playhead on the history ribbon;
  4. the automatically discovered Oran spike;
  5. one isolated drop of its peak day, spelled out on the map (lost at, back at, distance, duration);
  6. hotspot trajectories;
  7. what the data cannot see: the Evidence view and the GPS-jump week;
  8. from discovery to decision: the Oran spike's r7 cell on the forecast map, its track record and the
     suggested action, written on the map itself.

  It makes the five-minute demonstration reproducible.
- **Keyboard shortcuts** (`app/assets/keys.js`), for a fluid live demonstration:
  - Space plays and pauses;
  - ← → step the period, or the tour when it is open;
  - T starts the tour, Esc closes it;
  - Z zooms the time window out, R resets;
  - P toggles presentation mode for a projector (larger type, stronger contrast, small print hidden).

  Keys are ignored while typing in a field.
- **Filters:** stationary vs moving drops, hour of day, day types, hex size (auto by zoom, or
  fixed r4–r8), basemap (streets / offline).
- **Responsiveness:** pre-aggregated tables, viewport culling at r ≥ 6 with a 15,000-cell cap, and
  cached queries. Measured on a 4-core laptop:

| Operation | Time |
|---|---|
| app start | 6 s |
| whole-history map query | < 0.01 s |
| any whole-day window (cubes) | 0.03–0.08 s |
| sub-day windows (event scan) | 0.04–1.1 s |
| inspector, busiest cell over the full year | ≈ 2 s |

---

## 4. AI layer (bonus)

Four models feed the map and timelines. All of them follow the same rules (`gsm/models.py`):

| Rule | What it means here |
|---|---|
| Time-ordered evaluation only | Features at a forecast origin use data up to that day; targets are strictly after it; no random K-fold on time series. |
| Baselines first | The two **forecasts** are compared with simple baselines on future data they were not fitted on: the hotspot forecast on four held-out March 2024 weeks, the national forecast on a rolling-origin backtest (§4.2). The anomaly score and the unusual-day flags have no ground truth: they are screening aids and carry no accuracy claim. |
| No look-ahead through the calendar | Calendar features come from the **official public-holiday list**, known in advance. During review we found that an earlier version used the dashboard's descriptive "holiday-like" class, which is derived from each day's own volume. We replaced it. The effect was small: hotspot test MAE 7.41 → 7.46 (on the earlier cell universe, before the eligibility fix of §4.1), national MAPE 9.1 % → 9.5 % (11.3 % after the later past-only holiday-factor fix, §4.2). |
| Calibrated intervals | Hotspot intervals are calibrated on February 2024, after the training weeks (the same weeks also serve for early stopping, so they are not strictly unseen), then checked on the March 2024 test weeks. National intervals are quantiles of out-of-sample errors (§4.2). |
| Deterministic runs | Fixed seeds, order-preserving joins, LightGBM in deterministic mode. A development check of two consecutive runs gave identical model cards apart from the run-time fields. |

### 4.1 Hotspot forecast: next 7 days per 5 km² cell (map view *AI: forecast next 7 days*)

**Setup**

| Item | Choice |
|---|---|
| Target | drops starting in each H3 r7 cell (≈ 5 km²) during the Sunday–Saturday week after a Saturday origin |
| Origins | every Saturday with ≥ 20 usable days in its 28-day lookback and a fully logged target week: **38 origins** |
| Eligibility | **past only**: at each origin, every cell with ≥ 1 drop in its 28-day lookback. An earlier version kept only cells with ≥ 30 drops over the *whole* history, which used future observations to choose the test cells. It was removed, and all numbers below are leak-free. |
| Features (19) | rates over 7 / 14 / 28 / 91 days and since the start; 28-day workday and weekend rates; persistence; days since the last drop; 7-vs-28-day trend; share of national drops; r5-neighbourhood rate; the target week's calendar (workdays, official public holidays, Ramadan days); usable days; cell latitude/longitude; a calendar-weighted rate. All are computed from data up to the origin. |
| Train | origins up to January 2024 whose target week ends before calibration starts: **423,295 cell-weeks** |
| Calibration | February 2024, used for early stopping and conformal calibration: **60,445** |
| Test | the four weeks of **March 2024**, including Ramadan, never used for fitting or calibration: **60,460**. They were looked at during development, twice: the interval *hull* below was added after a February-only calibration of the large cells covered 64 % of them, and a first *rise* rule was scored on them before it was replaced (see *Expected to rise next week*). So these are honest out-of-time results, not a pristine hold-out. |

**Model**
- LightGBM with a Poisson objective, early-stopped at 393 trees.
- 80 % interval: 10 % and 90 % quantile models plus a **conformalised quantile regression** (CQR)
  correction, Q = 0.00, learned on the calibration weeks.
- **The busiest cells need another rule.** Quantile trees cannot go beyond the largest values they
  were trained on. So for forecasts ≥ 1,000 drops a week, and wherever the CQR
  interval does not bracket the forecast, the interval is the **hull** of the CQR interval and a
  split-conformal interval of the Poisson forecast scaled by (forecast + 1)^(p/2):
  - p = 1.18 is fitted on the larger cells of calibration weeks 1–2;
  - the quantiles come from the 679 large calibration cell-weeks of weeks 3–4
    (Mondrian calibration by size).
  - The hull is never narrower than CQR and never degenerate. CQR alone once gave a top cell the
    interval 1,430–2,111 around a forecast of 2,111.
  - **Calibrating on large cells alone was not enough.** February did not transfer to the Ramadan
    test weeks (64 % coverage); the hull fixed it.
- This rule applies to 2.1 % of test cell-weeks and to 488 of the
  14,400 cells in the final forecast.
- Most important features (gain): calendar_naive, rate91, rate14, rate_expanding.

**Results on the unseen March 2024 weeks**

| Model | MAE | RMSE | Poisson dev. | Spearman ρ | P@100 | P@500 | 80 % interval coverage |
|---|---|---|---|---|---|---|---|
| Naive: last 7 days | 5.83 | 21.7 | 11.81 | 0.707 | 0.90 | 0.91 | – |
| Naive: 28-day rate × 7 | 5.82 | 23.4 | 3.96 | 0.760 | 0.91 | 0.92 | – |
| **LightGBM Poisson + conformal** | 5.02 | 21.6 | 3.26 | 0.795 | 0.91 | 0.92 | 85.8 % (mean width 16.1) |

The model beats both baselines on MAE, RMSE, Poisson deviance and rank correlation:
- MAE is **14 % lower** and Poisson deviance **18 % lower** than the best baseline.
- The ranking is better: ρ 0.795 vs 0.760.
- Top-100 precision is a tie (0.91 vs 0.91). The very worst cells are
  persistent and easy to rank, so the model's value lies in the rest of the distribution.

**80 % interval coverage on the test weeks: 85.8 %** (marginal, not a per-cell guarantee). By forecast size:

| Forecast (drops / week) | < 10 | 10–100 | 100–1,000 | ≥ 1,000 |
|---|---|---|---|---|
| Test coverage | 87.2 % | 78.5 % | 78.6 % | 90.0 % |

Small counts over-cover because counts are integers.

**Validation across resolutions.** The r7 predictions and bounds are summed to r6 and r5 and
scored against the actual counts:

| Resolution | cell-weeks | MAE model | MAE 28-day naive | Spearman ρ | 80 % coverage (summed bounds) |
|---|---|---|---|---|---|
| r7 | 60,460 | 5.0 | 5.8 | 0.795 | 85.8 % |
| r6 | 22,339 | 10.1 | 12.6 | 0.850 | 88.5 % |
| r5 | 6,469 | 25.2 | 34.5 | 0.907 | 90.8 % |

The gain over the baseline grows with aggregation. Summed bounds are conservative, hence the coverage
above 80 % at r5.

A "calendar-aware" 28-day baseline is mathematically identical to the 28-day rate × 7 whenever the
lookback is 4 full weeks and the target one full week, so it is not listed. The test-week
predictions, intervals and baseline at r5–r7 are saved in `models/hotspot_backtest.parquet`.

**Shown in the dashboard.** The model is refitted on all origins and forecasts **Sun 31 Mar - Sat 06 Apr 2024**:
- The origin is the last observed day, Saturday 30 March. 31 March has no file.
- This is the same Sunday–Saturday design as every training target, and the same week as the
  national forecast (§4.2).
- The map uses a VSUP palette: the colour is the predicted drops, desaturated as the interval
  widens relative to the forecast (narrow < 1×, medium < 2.5×, wide).
- The tooltip keeps the cell's historical evidence label and states the forecast's certainty
  separately.
- Coarser hexagons (r5/r6) sum their children.

**Why this forecast? (explanations per cell).** For every r7 cell the final model's SHAP
contributions are computed (LightGBM `pred_contrib`). The model has a log link, so each contribution
is a **multiplicative effect** on the forecast relative to an average cell. The two strongest are
written in plain words in the tooltip and in the inspector, for example "calendar-weighted recent
rate x3.41 · last-91-day rate x2.47". The inspector also gives the cell's recent level
(28-day rate × 7) next to the forecast.

**Expected to rise next week.** This turns the forecast into an early-warning list, in three places:
- an opening headline;
- rings on the *AI: forecast* map (hover for the forecast and its drivers, click to open the cell);
- a dumbbell chart in the AI tab: each cell's recent level (grey) to its forecast (blue) with the 80 %
  interval. Click a row to fly there.
- **Rule:** forecast ≥ 1.25 × the cell's recent level and at least 5 drops above it.
- **The first rule tried was dropped.** It asked for the 80 % lower bound to sit above the recent level.
  It flagged a single cell in next week's forecast, too few to be useful. In the four backtest weeks it
  also flagged 1 cell, which did not rise.
- **No other threshold was tried.** The 1.25× and +5 values were set once, when the first rule was
  dropped, and never changed after their own backtest. The test weeks had been seen once through the
  first rule (1 cell flagged), so the numbers below are not tuned on them, but the weeks are not untouched.
- **Backtest on the four unseen March 2024 weeks, against unflagged cells with a similar recent level**
  (within the flagged cells' 10th–90th percentile):

| Resolution | cells flagged | rose above recent level | rose ≥ 25 % | same-size unflagged: rose / ≥ 25 % |
|---|---|---|---|---|
| r7 | 220 | 58 % | 45 % | 32 % / 20 % |
| r6 | 201 | 59 % | 48 % | 30 % / 20 % |
| r5 | 97 | 59 % | 51 % | 28 % / 19 % |

- **Week by week (r7).** Cells of the same week are correlated, so the pooled rate alone would
  overstate the evidence. The rule beat the base rate in each of the four weeks:

  | Week of | flagged | rose | unflagged, similar level |
  |---|---|---|---|
  | 2 Mar | 133 | 59 % | 37 % |
  | 9 Mar | 39 | 51 % | 30 % |
  | 16 Mar | 23 | 70 % | 30 % |
  | 23 Mar | 25 | 56 % | 32 % |

  It held in every week at r6 and r5 too.
- **Reading:** flagged cell-weeks rise about **twice as often** as unflagged cell-weeks at a similar
  level, but about 4 in 10 do not. The comparison controls for size only; no trend-only rule (e.g.
  7-day vs 28-day rate) was tested against it. The evidence is four weeks of one season, which includes Ramadan. The tab
  presents it as a warning list, not a certainty.
- **Next week:** 33 r7 cells are flagged.
- **Where it is stored:** the rule and its backtest are in `model_card.json`
  (`hotspot.rise_rule`, `by_resolution.*.rise`).

**From discovery to decision (per cell).** The early-warning flag is a rate over many cells; an operator
acts on one. So every forecast cell (r5–r7) shows, under the map:
- its **track record**: on each of the four test weeks, the interval the model gave one week ahead
  against what happened (bars coloured inside / below / above);
- a **suggested action** when it is flagged to rise. This is a written rule, not a model:
  - *plan a field check* when the cell's interval held in at least 3 of its 4 test weeks (a complete
    record is required);
  - otherwise *watch, do not dispatch yet*, and escalate if next week's count exceeds the top of the
    80 % interval.
  - The rule is **descriptive, not validated**: it reads the same four March weeks used to evaluate the
    forecast, and the flagged cells are selected for departing from their recent level, so regression to
    the mean is likely. It is a reading aid for the operator, not a claim that it improves outcomes.
- **How the drill-down splits a discovery.** The test is on the cell's *share* of national drops, so the
  drill-down splits the same quantity: each r7 sub-cell's excess over the national trend,
  n_now − n_prev × (N_now / N_prev), on the test's own usable days (the week before scaled by the
  national change; proportional to the test's pooled excess (n2·N1 − n1·N2)/(N1 + N2), so shares agree,
  but the drop counts are not the test's `excess` column) (an earlier version also counted
  outage days, so 102 of the 4,995 drill-downs did not add up to the tested totals; all 4,995 now do,
  and `scripts/verify_drill.py` checks it). Counts would mislead: a cell can gain share while its drops fall
  (#281: 1,119 → 1,027 drops, yet +344 drops above the national trend). Sub-cells moving the other way can
  push one sub-cell above 100 % of the *net* excess (205 findings). So the share shown is taken over the
  sub-cells moving in the finding's direction (never above 100 %); when the opposite movement reaches
  10 % of it, the card adds that part of the change is a shift inside the cell, with the net share.
  A sub-cell is named only when it carries at least 40 %.
- **The Oran case.** The r6 discovery drills down to r7: one cell (873823041ffffff, ~5 km²) carries
  **82 %** of the extra drops beyond the national trend (+2,180 of +2,657; 432 → 2,613 drops). It is one of the 33 cells flagged to rise next week
  (forecast 31, 80 % interval 22–45, recent level 22); the forecast leans on its 91-day rate (SHAP ×3.2),
  well above its recent level. In March its actual drops were 19, 18, 31 and 20,
  below the interval in 3 of 4 weeks, so the model has been over-forecasting this cell. The rule
  therefore says *watch*, not dispatch. The 86 % coverage (pooled over all r7 cell-weeks; 83.5 % among
  cells with all 4 test weeks) is a rate over cells, not a promise for one; the dashboard says so next
  to each cell's own record.
- **The whole list, read this way.** Of the 33 flagged cells, **16** get *plan a field check* (dark ring)
  and **17** *watch* (blue ring). 14 of the 17 were mostly *over*-forecast in the test weeks.
- **Per-cell honesty, and where it breaks.** Over the 12,281 r7 cells with four test weeks (83.5 %
  inside among them), per-cell records are close to what chance alone would give: 13.0 % held their
  interval in 2 weeks or fewer, against 12.9 % expected if every cell were alike. There are slightly
  more very poor records than chance (231 cells in at most 1 week, 192 expected; variance of the
  per-cell count 0.568 vs 0.550 binomial), so there is mild cell-to-cell variation. Four trials per cell
  cannot prove per-cell calibration; they show no gross heterogeneity. The flagged cells are different: **17 of the
  33** held it in 2 weeks or fewer (52 %), 6 in at most 1. The flag picks cells where the model departs
  from the recent level, and that is where it has been wrong more often, which is exactly why the
  action rule reads each cell's own record. The AI tab shows both (coverage by size, and cells by
  record against the binomial expectation).
- **Limits.** Four test weeks are a thin record for one cell: at the observed 83.5 %, a cell shows 1 of 4
  or worse about 1.6 % of the time and 2 of 4 or worse about 13 % (3 % and 18 % at a nominal 80 %). So the rule only decides between
  *watch* and *field check*; it never hides the flag.

### 4.2 National daily forecast (fan chart in the *AI* tab)

Daily national drops are driven by fleet activity, so the forecast is the **median of the same
weekday in the last 3 non-holiday weeks**. On official public holidays it is multiplied by a
holiday factor: the median ratio of earlier holidays to their normal same-weekday level.
- **Past-only, at every origin.** A forecast made on day *o* uses only the holidays observed up to *o*.
  Before the first holiday has been seen, there is no adjustment.
- **The earlier version was not past-only.** It learned the factor from every 2023 holiday, so backtest
  origins in 2023 already knew holidays that came after them. An independent review caught this.
  Fixing it raised backtest MAPE from 9.5 % to **11.3 %**. The figures below are the fixed ones.

**The adjustment is shown, not hidden.** The AI tab plots every past holiday's drops against a normal
same weekday:
- holidays on a workday or a Saturday fall to ×0.06–0.26;
- holidays on a Friday, already the quiet day, stay at ×0.72–0.96;
- the factor used is the median, ×0.19.

**A variant was tried and not kept.** A separate factor for weekend holidays gave MAPE 11.1 %, but a
worse MAE (2,927 vs 2,868). That is not clearly better on the same backtest, so the simpler model was
kept.

Rolling-origin backtest, horizons 1–7 days, May 2023 – March 2024:

| Method | MAE (drops/day) | MAPE | Forecasts |
|---|---|---|---|
| Seasonal naive (same weekday last week) | 3,697 | 27.9% | 1799 |
| Median of last 3 same weekdays | 4,134 | 28.3% | 1799 |
| **+ public-holiday factor (past holidays only)** | **2,868** | **11.3%** | 1799 |

The intervals are empirical quantiles of the ratio actual / forecast at each horizon.
- **The fan chart** uses quantiles from the whole backtest (May 2023 – Mar 2024), so it is calibrated on
  that period; the method (median of 3 + holiday factor) was also chosen on this backtest, so 11.3 % is
  not a clean out-of-sample figure.
- **Honest check:** quantiles fitted on 2023 errors only cover **76 %** of the 90 later 2024 days
  (nominal 80 %; the same days at every horizon, so not 7 independent checks), a slight under-coverage
  that we report rather than tune away.

**Backtest explorer (map view *AI: backtest, forecast vs actual*).** The four unseen March 2024 weeks
can be explored cell by cell. The week shown is the test week containing the time window, so ◀ ▶
steps through them; outside March the view shows the last test week.
- **Colour:** where the actual count fell against the 80 % interval, on a diverging scale: far
  below, below, within (grey), above, far above.
- **Tooltip:** the forecast, its interval, the actual count and the naive baseline.
- **Legend:** the week's coverage and MAE against the naive baseline. For 10–16 Mar 2024 at r7,
  85 % of 15,276 cells were within their interval, with MAE 5.4 vs 6.1 for the baseline.

### 4.3 Anomaly scoring (map view *AI: anomaly score*, top list in the *AI* tab)

- **Model:** Isolation Forest, 150 trees.
- **Features per drop (7):** log duration, log displacement, log implied speed, signal value, hour
  of day (sin/cos), and duration relative to the cell's usual median.
- **Training and scoring:** trained on a 3 % random sample, scored on all drops with both positions.
  The top 1 % is flagged.
- **Map:** the share of flagged drops per cell (r5–r7). The *AI* tab lists the strongest anomalies
  with the feature that makes each one unusual.
- **GPS jumps are scored too.** A jump has no trusted start, so it is attributed to the r7 cell of its
  end fix, and its distance and speed come from both endpoints. This is the only place where a jump's
  positions are used; the drop maps, zones and mobility classes never use them.

There is no ground truth for telemetry anomalies, so the GPS-jump rule serves as a weak label:
ROC-AUC **0.978**. This agreement is **partly by construction**, since
speed and displacement are inputs, so it is a sanity check, not an independent validation. More
telling: only **37 %** of the 60 strongest anomalies are rule
jumps. The model mostly surfaces what the fixed rules miss, such as drops far longer than usual for
their place or at unusual hours. It is a triage tool, not a verdict.

### 4.4 Unusual days (markers on the overview timeline)

A robust (Huber-weighted, iteratively re-weighted) regression of log daily drops on log fleet
footprint (active r7 cells) plus weekday, over usable days only. Days with |robust z| > 3 are
flagged: **16 days**, 8 in each direction.

| Direction | Days | Reading |
|---|---|---|
| Fewer drops than the footprint predicts (▼) | Mon 01 Jan 2024, Thu 29 Jun 2023, Wed 19 Jul 2023, Wed 28 Jun 2023, Mon 01 May 2023, Thu 28 Sep 2023, Wed 05 Jul 2023, Sat 22 Apr 2023 | All eight are public holidays: exactly the 8 of the year's 11 logged holidays that fall on a workday or a Saturday. The 3 Friday holidays are not flagged ▼, Friday being the quiet day already. The detector finds them **without being given the calendar**, which is a useful sanity check. |
| More drops than the footprint predicts (▲) | All Fridays: Fri 29 Mar 2024, Fri 15 Mar 2024, Fri 21 Apr 2023 (Eid al-Fitr), Fri 09 Feb 2024, Fri 26 Jan 2024 and others | Mostly Ramadan and holiday Fridays. They reflect weekend activity patterns the simple model does not capture. |

The ▲ days are therefore **a screening aid for the Compare tab, not proof of a network incident**.
We tried adding holiday and Ramadan × weekend terms; this only produced other Friday artefacts,
because Friday volume is too erratic for a daily national model. The markers use neutral ink, not
the alert red, for that reason. A regional (r4) version with fleet-exposure data would be the next
step.

---

## 5. Quality assurance

- **Unit tests** (`python -m pytest -q`, synthetic rows only) cover:
  - file dating, including folder mismatches;
  - the three CSV dialects producing identical coordinates;
  - cleaning flags and mobility classes;
  - duplicate removal;
  - conservation of hourly overlap across midnight and on hour boundaries;
  - CI bounds;
  - evidence classes;
  - H3 child-range contiguity (the cell drill-down relies on it);
  - the JSON-precision trap with 64-bit H3 ids (the app stores ids as strings);
  - forecast calendar features known in advance (official holidays, Fri–Sat weekend).
- **End-to-end reproduction:** `python -m gsm.pipeline` rebuilt every artefact from the raw CSVs
  in one run. Running the models stage again gave an identical model card (run-time fields aside).
  **Fresh-clone check:** a clone of the published repository, run with the pinned `requirements.txt` on the
  raw CSVs into an empty data folder, rebuilt every processed aggregate and every model output identical
  to the ones behind this report (the one file that differed only in row order is now written sorted),
  and its 21 unit tests pass. Sorts are stable,
  joins keep their order, seeds are fixed and LightGBM runs in deterministic mode.
- **Smoke tests** of every map view × resolution r4–r8 × six windows, plus a browser test of
  brushing, cell click, tooltips and tabs.
  - **Bug found in the browser:** Plotly 7 sends integer arrays as typed binary, which the map
    trace did not render. Fixed by sending plain lists.
  - **Bug found in the browser:** 64-bit H3 ids lost precision as JavaScript numbers. Fixed by
    passing ids as strings.
- **Palette validation** with the `dataviz` validator (§3.1).
- **Regression tests from a live test session** (`scripts/smoke_dashboard.py`, one check each).
  Each problem below was reproduced, fixed and is now asserted:

  | # | Problem reported | Fix |
  |---|---|---|
  | 1 | whole history vs previous period gave +60,050 % | B = B minus A; refusal when nothing valid remains |
  | 2 | one hour compared with a daily average | per hour vs the same clock hours of the same day type |
  | 3 | an isolated drop survived a change of window | cleared on any window or filter change |
  | 4 | the rhythm chart ignored the stationary/moving filter | hourly and weekly rhythms honour it |
  | 5 | missing days (e.g. 18 Oct 2023) gave errors, "−100 %" and stale views | full schema for empty windows; "no data" KPIs; every view tested on a missing day |
  | 6 | 29 February vs one year earlier | 52-week shift (Thu 02 Mar 2023) |
  | 7 | calendar showed NO DATA over valid hours | the gap layer no longer captures hover |
  | 8 | "every drop" while only 250 were drawn | exact counts in the title, longest first |
  | 9 | AI maps at r4/r8 showed near-zero legends | "computed for r5–r7" overlay, no fake scale |
  | 10 | forecast tooltips called busy cells "< 5 events" | evidence label kept; forecast certainty shown separately |
  | 11 | forecast periods differed between views | one period, Sun 31 Mar – Sat 06 Apr 2024, from the last observed day (31 Mar has no file) |
  | 12 | a short window produced "stationary dead zone" | types need ≥ 30 drops and ≥ 7 usable days |
  | 13 | started vs active vs accumulated time unclear | three named quantities (§3.6), accumulated time exact from the hourly split |
  | 14 | whole history with hours 00–23 showed a mean drop of −1.0 min | Int32 duration sums wrapped; every sum is now cast first (pipeline included) |
  | 15 | national holiday factor learned from future 2023 holidays in the backtest | factor from holidays before each origin only; MAPE 9.5 % → 11.3 % (§4.2) |
  | 16 | the Oran card said "81 % not stationary" | three classes: 703 moving, 302 stationary, 544 unknown; no causal claim |
  | 17 | "GPS jumps excluded from every statistic" was inexact | they count in national totals; their positions are never used on the drop maps, zones or mobility split (the anomaly score places them at their end fix, §4.3) |
  | 18 | hourly counts up to 2 drops/day below daily counts | drops of unknown duration count as started (unit test added) |
  | 19 | the tour, started with hour / day-type / drop-type filters on, narrated unfiltered facts over filtered maps | every tour step resets all filters and the hexagon size |
  | 20 | tour ◀ Back (3 → 2, 5 → 4) kept the later step's window, map or view | every step sets every output; the smoke test asserts it for every step |
  | 21 | tour step 4 drew all segments: the filter reset wiped the drop it had just isolated | an isolated drop remembers its window and filters and is cleared only when they really change (asserted) |
  | 22 | the forecast map drew only forecast cells with drops in the current window, unlike the eligibility rule | model maps ignore the window; legend and caption state the rule (asserted for three windows) |
  | 23 | daily bars centred on midnight: a brush or window edge cut bars in half and could add a day | bars cover exactly their day (or hour); a ribbon drag keeps the days whose bar centre it covers (asserted) |
  | 24 | 'unseen', 'held-out', FDR and coverage wording broader than the method (independent review) | narrowed in the dashboard, README, REPORT and write-up |
  | 25 | 102 of 4,995 drill-downs did not add up to the tested totals (outage days counted), and raw counts gave 'contributions' above 100 % or of the wrong sign | drill-down on the test's usable days and on the excess over the national trend; offsets reported (all 4,995 checked by `scripts/verify_drill.py`) |
  | 26 | Reset worked only while the Compare tab was open: Dash never fires a callback while one of its inputs is missing from the page, and Reset shared a callback with a Compare-tab button (found in a live browser review) | Reset has its own callback and also restores hexagon size, tab, period B, the case and the tour; a generic check asserts no callback mixes always-present and screen-dependent inputs |
  | 27 | unchecking every day type silently meant "all days" | the last day type cannot be unchecked |
  | 28 | an hour compared with the previous hour showed the same full-day count twice in the weekly rhythm | partial-day windows and hour filters count exactly their hours (asserted: 5,675 vs 2,033) |
  | 29 | the overview, calendar and zoom ignored the filters without saying so | hour and day-type filters applied (or veiled), drop type applied where the daily data allows; what cannot be applied is written on the chart |
  | 30 | the inspector said "the fleet may not have passed here" for a no-data window, and for a cell with recoveries but no drop start | it says the window has no logging data, or that the signal was seen coming back here; a forecast cell still shows its forecast |
  | 31 | "GPS-jump positions are never used" was not true of the anomaly map | stated exactly: never on the drop maps, zones or mobility split; the anomaly score places each jump at its end fix |
  | 32 | the AI maps were empty at national zoom ("zoom in") in automatic hexagon size | automatic size clamps to the models' r5-r7 and says so; an explicit r4 or r8 is still explained, never faked |
  | 33 | Play's first frame showed the whole-history map under a "week of ..." badge, and each week was on screen < 1 s | Play starts on the first week; 3 s a step (the map takes ~1.2 s to draw); measured in headless Chrome |
  | 34 | a sub-day window entirely outside the hour filter gave a blank map read as "no drop" | the map and the zoom say the filter excludes the whole window |
  | 35 | the trajectory map's "recurring" (green) and "sporadic" (grey) were ΔE 3.5 apart for protanopes | recurring is purple #7b3294: every pair of the five classes passes the CVD (ΔE ≥ 8) and normal-vision (≥ 15) checks of a palette validator |
  | 36 | the "22 emerging / 12 fading" headline led to a map where those r7 cells were invisible at its zoom | the 34 r7 cells are drawn as dots on top of the hexagons at any zoom, each one click from its inspector |
  | 37 | under a narrow hour filter (07-09) the zoom chart drew missing days as zeros (a day was "no data" only if >= 6 of its hours were) | a day is no data when >= 6, or >= a quarter, of the hours the filter keeps were not logged; verified in the browser (69 days hatched) |
  | 38 | after Reset or a tour step, the overview and calendar could keep the previous metric or filter note: they patched only the time range when several inputs changed at once | a chart patches only when the window is the sole change, otherwise it is rebuilt; the same fix for the map's pan shortcut and the legend isolation |
  | 39 | an investigation opened with filters on showed tested whole-data numbers next to filtered map statistics | headlines and Investigate open with neutral filters; with filters re-applied, the case card says its numbers are as tested |
  | 40 | while playing, the header and the history ribbon ran ~1 s ahead of the map | they redraw when the map has been drawn, so badge, header and playhead change together |
  | 41 | "GPS jumps: counted, not mapped" while they are drawn in red beside a selected cell | "counted, never placed on a hexagon" everywhere |
  | 42 | Holiday-like days, 08:00-09:00: KPI 3,104 drops but the zoom chart 3,889 - the logged hour of an outage day (9 Dec 2023) was counted by the chart only | in the zoom chart, every hour of an outage day is no data (hatched, never counted), nationally and per region; KPI = zoom asserted |
  | 43 | closing the tour during its playback step left the year playing | closing the tour stops playback (asserted) |
  | 44 | the GPS-jump rule and its consequences were phrased five different ways (one said "counted in no cell") | one wording: > 200 km/h over > 1 km, counted in national totals, never on a hexagon, a zone or the mobility split; drawn in red beside a selected cell; scored by the anomaly map at its end fix |
  | 45 | presentation mode cut the header's small print mid-phrase on laptop-size projectors | at <= 1400 px presentation mode shows label and value only; the caveats stay in the info strip and the panels |
  | 46 | the first screen showed every control and every explanation at once (design review) | progressive disclosure: hour / day-type / drop-type filters behind one chip that states them ("All hours · all days · moving + stationary", highlighted when active); hex size, basemap and colour-vision behind "Map options"; legend reading notes folded under "How to read the map"; captions and headline details on one or two lines, full text on hover; tour steps cut to a bold lead and one line, every number kept |

  In all, 63 checks drive 273 callbacks of the running app over HTTP. A headless-Chrome pass
  clicks through the same flows. One bug was found only in the real browser and is now asserted:
  64-bit ids inside the investigated finding rounded by JavaScript.
- **Randomised robustness test** (`scripts/fuzz_dashboard.py [n] [seed]`). It draws random
  reachable UI states and fires the main callbacks for each, reporting any server error with the
  state that caused it. The states cover:
  - any time window, including the months without files, the outage and single hours at the
    history's edges;
  - any hour range or day-type subset, including none;
  - every drop type, map view and hexagon size;
  - random zooms and a randomly clicked hexagon.

  Two runs (seeds 7 and 11) drove about 950 callbacks with 0 errors; on the final build, seeds 71
  and 83 drove 1,698 more, also with 0 errors.
- **Data hygiene:**
  - persistence is computed over usable days only (an early version exceeded 100 % because outage
    days were counted);
  - the change map includes cells present in only one period;
  - forecast calendar features come from the official holiday list, not from the target day's own
    volume.

---

## 6. Limitations and next steps

- **What the data cannot establish** (also stated in the *Method* tab):
  - that a place has good coverage (only drops are logged, never the distance driven without one);
  - which operator or tower was involved;
  - whether a fall in drops means a better network or fewer vehicles.

  Hence shares of national drops in every comparison, *unknown* for every blank area, and a
  caution on every decrease.

- **First screen.** The page is designed for a 1366 × 768 laptop:
  - a sticky header with the seven KPIs;
  - a one-line bias strip;
  - one control row holding every time control;
  - a map sized to the viewport.

  A **history ribbon** under the map puts the whole 13-month log on the first screen: one bar per
  day, the current window in ink, missing days hatched; click a day or drag a period. The full
  linked timelines start at the fold.
- **No internet at the venue.** On load the browser checks whether the street basemap is
  reachable (3.5 s timeout) and otherwise switches to the offline basemap by itself. Everything
  else (data, models, scripts) is local. Tested with a cold browser whose external traffic was
  blocked: the dashboard switched within 8 s and drew all 527 national hexagons.
- **Opening view fitted to the data.** At load, on Reset and in the tour, a browser-side callback
  measures the real map size and computes the Web-Mercator zoom that fits 99.8 % of all drops
  (drop-weighted extent 21–37.3°N, 8.6°W–10°E). A review measured that a fixed opening view showed
  only 36 % of drops on a 1366 × 768 laptop. Now 100 % of the drop-bearing cells are in view at
  1366 × 768 (zoom 4.1) and at 1920 × 1080 (zoom 4.8).
- **Discoveries are leads, not verdicts.** Each finding is FDR-controlled. But a fall in drops can
  reflect fewer vehicles, and the episode labels look only three usable weeks ahead.

- **Exposure is unknown.** The data records failures only, not the kilometres driven. Rates are
  per usable day, not per vehicle-km, so a busy road can look worse than a quiet one with poorer
  coverage. The evidence view, the "drops per active cell" proxy and share-based comparisons limit
  this bias but cannot remove it. A fleet-trace or trip table would fix it.
- **Coverage is never observed directly.** "Recovery" is the only positive evidence. Unvisited
  areas stay unknown by design.
- **Straight-line paths.** "Passed while degraded" cells assume a straight start → end path
  (≤ 30 km). Map-matching to the road network would be more accurate.
- **Data gaps.** Oct–Nov 2023 are missing, so there is no autumn season, and year-over-year
  comparison is limited to Mar 2023 vs Mar 2024.
- **Ramadan 2024 runs past the end of the data.** The hotspot forecast for 31 Mar – 6 Apr 2024
  assumes no public holiday in that week (Eid al-Fitr 2024 falls on 10 Apr).
- **Interval coverage.** The national 80 % interval covers slightly less than nominal on 2024.
  The hotspot conformal interval holds its 80 % target on the test weeks; it is marginal coverage,
  not per-cell.

---

## 7. References

| Topic | Reference |
|---|---|
| Uncertainty palettes | Correll, M., Moritz, D., Heer, J. (2018). *Value-Suppressing Uncertainty Palettes.* CHI. |
| Colour-vision simulation | Machado, G. M., Oliveira, M. M., Fernandes, L. A. F. (2009). *A Physiologically-based Model for Simulation of Color Vision Deficiency.* IEEE TVCG. |
| Bivariate maps | Stevens, J. (2015). *Bivariate Choropleth Maps: A How-to Guide.* |
| Hexagonal grid | Uber H3: hexagonal hierarchical geospatial indexing system (h3geo.org). |
| Poisson interval | Garwood, F. (1936). Fiducial limits for the Poisson distribution. *Biometrika*. |
| Binomial interval | Brown, Cai, DasGupta (2001). Interval estimation for a binomial proportion. *Stat. Science* (Jeffreys interval). |
| Multiple testing | Benjamini, Y., Hochberg, Y. (1995). Controlling the false discovery rate. *JRSS-B*. |
| Anomaly detection | Liu, F. T., Ting, K. M., Zhou, Z.-H. (2008). Isolation Forest. ICDM. |
| Gradient boosting | Ke, G. et al. (2017). LightGBM. NeurIPS. |
| Conformal intervals | Romano, Patterson, Candès (2019). Conformalized Quantile Regression. NeurIPS. |
| Colour-vision simulation | Machado, Oliveira, Fernandes (2009). A physiologically-based model for simulation of color vision deficiency. IEEE TVCG. |
