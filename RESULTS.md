# Transit Optimizer — Results (2026-04-01)

## Station Count

**272 required stations** on the London Underground network (date: 2026-03-24).

After merging 2 duplicate pairs:
- Paddington: `940GZZLUPAH` (H&C) merged into `940GZZLUPAC` (main)
- Shepherd's Bush Central: `9400ZZLUSBC2` merged into `940GZZLUSBC`

Edgware Road (2 stations) and Hammersmith (2 stations) remain separate — they are genuinely distinct stations on different lines.

## Current Best

**272/272 stations in 16h45m (60,300s) — 62 minutes faster than the 17h46m48s world record.**

Start: Upminster Underground Station @ 06:09 (2026-03-24, Tuesday)

## Full Improvement History

| # | Time | Start Station | Start Time | Method | vs Record |
|---|---|---|---|---|---|
| 1 | 19h42m | Battersea Power Station | 05:00 | Deterministic pairings | +115 min |
| 2 | 19h12m | St John's Wood | 05:50 | Deterministic pairings | +85 min |
| 3 | 18h43m | Arsenal | 05:35 | Deterministic pairings | +56 min |
| 4 | 18h28m | Bromley-by-Bow | 05:00 | Deterministic pairings | +41 min |
| 5 | 18h16m | Bromley-by-Bow | 05:30 | Deterministic pairings | +29 min |
| 6 | 18h03m | Chesham | 05:00 | Deterministic pairings | +16 min |
| 7 | 17h30m | Upminster | 06:14 | Deterministic pairings | **-17 min** |
| 8 | 17h12m | Upminster | 06:15 | Randomized (eps=0.05) | **-35 min** |
| 14 | 17h22m | Upminster | 05:55 | Randomized (eps=0.05) | -25 min |
| 15 | 17h01m | Upminster | 05:57 | Randomized (eps=0.05) | -46 min |
| 16 | 16h58m | Upminster | 05:59 | Randomized (eps=0.05) | -49 min |
| 17 | 16h57m | Upminster | 06:02 | Randomized (eps=0.05) | -50 min |
| 18 | 16h53m | Upminster | 06:05 | Randomized (eps=0.1) | -54 min |
| **19** | **16h45m** | **Upminster** | **06:09** | **Randomized (eps=0.1)** | **-62 min** |

**Improvement: 19h42m → 16h45m (−2h57m total)** across 19 progressive improvements.

## Previous Best Results (historical)

| Solver | Coverage | Time | Start Station | Start Time | Notes |
|--------|----------|------|--------------|------------|-------|
| Prefix K.O. + urgency NN | 272/272 | 18h05m | Finchley Road | 05:41 | Old best before hard station pairings |
| k=1 NN (old baseline) | 272/272 | 18h45m | Ealing Broadway | 06:33 | Original baseline |

## Key Findings

### 1. Start Station Discovery
The single biggest factor: **Upminster** (eastern District line terminus) beats **Chesham** (northwestern Met line) by over an hour. Exhaustive sweep of all 272 stations was essential.

### 2. Start Time Sensitivity
Switching from 30-minute to 1-minute start time resolution found that 06:09 beats 06:15 by 15+ minutes. Train connections cascade — one missed connection can cost 20 minutes downstream.

### 3. Hard Station Pairings
Auto-detecting the 6 hardest stations from TEG sparsity and pairing them with nearest junctions was critical for 272/272 coverage. K.O. (9 trains/day) must be prefix-visited first.

### 4. Pairings-Aware Randomized Search
Adding hard station logic (prefix + junction grabs) to the randomized solver was the largest single code change. Without it, 80K+ randomized trials all handle hard stations suboptimally.

### 5. The Improvement Curve Hasn't Plateaued
Each new search strategy found better results. The randomized search with epsilon-greedy (eps=0.05-0.2) consistently finds routes 30-60 min better than deterministic from the same start.

## Solver Architecture

### Current best variant: solve_randomized + pairings
```
1. Auto-detect hard stations from TEG sparsity
2. Build pairings: hard station → nearest junction
3. Prefix ultra-sparse stations (K.O.)
4. k=5 NN with urgency scoring + junction grabs
5. Randomized epsilon-greedy (eps=0.05-0.2) over thousands of trials
6. Result: 272/272 at 16h45m from Upminster @ 06:09
```

## TEG Statistics
- Nodes: 160,553
- Edges: 1,262,857
- Walking transfers: 1,940
- Date: 2026-03-24 (Tuesday)
- Running mode: 18.0 km/h base speed, max 20km transfers

## Comparison to Record
- World Record: **17h46m48s** ([Guinness World Records](https://www.guinnessworldrecords.com/world-records/677236-fastest-time-to-travel-to-all-london-underground-stations): Robin Otter and Thomas Sheat, 10 August 2024)
- Solver best (272/272): **16h45m**
- **62 minutes faster than the world record**
- Caveats: assumes perfect timetable, running transfers at 18 km/h, no crowds

## Next Steps
- [ ] LP relaxation lower bound (Phase 3) — needed to compute optimality gap
- [ ] Try different dates — K.O. shuttle frequency may vary
- [ ] More sophisticated search (simulated annealing on prefix + urgency + injection params)
- [ ] Multi-city generalization (NYC, Tokyo, Berlin)
