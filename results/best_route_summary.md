# Best Route Summary — London Tube Challenge

**Result:** 272/272 stations in **16h45m** (60,300s)
**Date:** 2026-03-24 (Tuesday)
**Start:** Upminster Underground Station @ 06:09
**vs world record (17h46m48s):** **62 minutes faster**

## Solver
- Algorithm: greedy k=5 NN with urgency + hard station pairings + randomized search
- Best found by: randomized eps=0.1, trial=1666, seed=1280737018
- Hard stations detected: 6

## Improvement History

| # | Time | Start Station | Start Time | Method | vs Record |
|---|---|---|---|---|---|
| 1 | 19h42m | Battersea Power Station | 05:00 | Deterministic pairings | +115 min |
| 2 | 19h12m | St John's Wood | 05:50 | Deterministic pairings | +85 min |
| 3 | 18h43m | Arsenal | 05:35 | Deterministic pairings | +56 min |
| 4 | 18h28m | Bromley-by-Bow | 05:00 | Deterministic pairings | +41 min |
| 5 | 18h16m | Bromley-by-Bow | 05:30 | Deterministic pairings | +29 min |
| 6 | 18h03m | Chesham | 05:00 | Deterministic pairings | +16 min |
| 7 | 17h30m | Upminster | 06:14 | Deterministic pairings | -17 min |
| 8 | 17h12m | Upminster | 06:15 | Randomized (eps=0.05) | -35 min |
| 9–13 | — | Upminster | 05:59–06:14 | Deterministic (fine sweep) | — |
| 14 | 17h22m | Upminster | 05:55 | Randomized (eps=0.05) | -25 min |
| 15 | 17h01m | Upminster | 05:57 | Randomized (eps=0.05) | -46 min |
| 16 | 16h58m | Upminster | 05:59 | Randomized (eps=0.05) | -49 min |
| 17 | 16h57m | Upminster | 06:02 | Randomized (eps=0.05) | -50 min |
| 18 | 16h53m | Upminster | 06:05 | Randomized (eps=0.1) | -54 min |
| **19** | **16h45m** | **Upminster** | **06:09** | **Randomized (eps=0.1)** | **-62 min** |

## Hard Station Pairings
- **Mill Hill East** → Finchley Central (240s round-trip)
- **Amersham** → Chalfont & Latimer (360s round-trip)
- **Heathrow Terminal 4** → Hatton Cross (360s round-trip)
- **Kensington (Olympia)** → Earl's Court (PREFIX — visited first)
- **Chesham** → Chalfont & Latimer (1020s round-trip)
- **Harrow & Wealdstone** → Paddington (2440s round-trip)

## TEG Stats
- TEG: 160,553 nodes, 1,262,857 edges
- Walking transfers: 1,940
- Movement mode: run (18 km/h base, piecewise 20.7/18/16.2 km/h by distance)

## Key Algorithmic Insights

1. **Start station matters enormously** — Upminster (eastern terminus) beats Chesham (northwestern terminus) by over an hour. The solver needs to sweep all 272 stations as start candidates.
2. **Start time sensitivity** — 10 minutes difference in start time can swing the result by 30+ minutes due to train connection cascades.
3. **Hard station pairings** — Auto-detecting and specially scheduling the 6 hardest stations (low-frequency services, stub branches) was critical for achieving 272/272 coverage.
4. **Randomized search** — Low epsilon (0.05–0.1) with thousands of trials from good deterministic seeds consistently finds routes 30–60 min better than deterministic alone.
5. **Running transfers** — 20km max running distance between stations at 18 km/h enables shortcuts the train network alone can't provide.
