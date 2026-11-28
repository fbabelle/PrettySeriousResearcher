# Compute envelope (owned hardware)

Use this when the experiments run on hardware the project owns or has to itself (a workstation, a desktop with a large GPU, a lab box) instead of metered cloud. On such a machine the binding budget is **device time, not dollars**: price, plan and track the work in **device-hours**, next to the USD cap. Apply it when the topic slate is priced, again at the budget gate, and during the runs.

A **device-hour** is one hour of wall-clock occupancy of one device. Two cells that share one machine for an hour spend one device-hour, not two (`track.py` merges overlapping runs per device and also shows the plain sum).

## 1. State the envelope

- **Usable hours = 24 × days × availability.** *Days* are the calendar days the device is committed to the paper until results freeze. *Availability* is the share of those hours it actually runs paper work, after other users, maintenance, updates, reboots, thermal throttling and failed cells. Use **0.7 if unknown**, say so, and replace it with the measured share after the first week of runs. A dedicated machine that the owner states will run continuously may use 1.0, and the basis says so.
- **Plus disk.** Free disk for weights (one copy per precision), caches, checkpoints, generated outputs and the run logs, with headroom for the largest campaign's outputs. A plan that fits the hours but not the disk does not fit.
- Record the cap in `cost.json` → `budget.device_hours`, and its basis (device, days, availability, who stated it, date) in `budget.device_hours_basis`. Record the probed hardware in `docs/local-env.md` (Step 2).

## 2. Price each topic card in device-hours

Every topic card on the slate carries the device-hours its minimum paper needs, from a **cited source**, in this order of preference:

1. **A pilot on this device**: measured, the only source that needs no caveat.
2. **A same-chip report**: a published or vendor figure on the same accelerator and memory configuration, for the same model, precision and input size. Cite it.
3. **A scaled figure**: a number from other hardware scaled by a stated factor taken from a cited benchmark. Label it *scaled* and carry a wide band (for example ×0.5 to ×2).

Write the price as cells × seeds × units × time per unit, with the source tier beside it. A figure with no source is not a price. A card whose price exceeds the envelope is descoped or dropped at the slate, not after the runs have started.

## 3. Portability check

A method's published speed is a property of its kernels, and kernels do not port. Before pricing a method from a paper, list each kernel its claimed speed depends on (block-sparse or sliding-window attention, fused attention variants, low-precision matmul paths, custom CUDA ops), then check that each exists for this backend (Metal/MLX, ROCm, CPU, an older GPU generation). Where one does not, the fallback usually runs the sparse pattern as a **dense mask**: the FLOP count falls on paper and the wall-clock does not, and the masking can make it slower. Price such a method at the fallback time measured in the pilot, never at the paper's speed-up. If the speed-up is the paper's claim, a method that does not port is a topic risk, and the card says so.

## 4. A sustained, warm pilot

The pilot that prices the run must look like the run.

- **Warm.** Time the steady state. Report first-iteration costs (model load, compilation, graph capture, kernel autotuning, cache fill) separately, as a fixed cost per cell.
- **Sustained.** Run long enough to reach thermal and memory steady state: many minutes at least, hours for a month-long campaign, and real cells where possible so the soak is not wasted. Compact machines throttle after minutes, and a growing cache on unified memory starts to swap. Record throughput at the start and at the end; if it falls, price at the end.
- **At the real configuration.** Same model, precision, input size, batch and concurrency as the campaign. Record peak memory, because it sets how many cells fit side by side.
- Log the pilot to `runs/compute.jsonl` like any other run. Set a re-plan rule before the pilot runs (for example: sustained throughput more than 1.5× slower than the estimate re-plans the most expensive stages first).

## 5. Minimum detectable effect for the hours

The hours fix the sample (cells × seeds × items), and the sample fixes the smallest effect the paper can resolve. Before committing, compute the **minimum detectable effect** (MDE) at the chosen α and power, using the variance measured in the pilot (seed to seed and item to item). For a paired comparison over *n* independent units with per-unit difference SD σ_d, MDE ≈ (z₁₋α/₂ + z₁₋β) · σ_d / √n, about 2.8 · σ_d / √n at α = 0.05 and power 0.8. If the effect the paper must show is smaller than the MDE, the plan cannot show it: move hours from breadth to the units that carry the claim, switch to a paired or lower-variance metric, or narrow the claim. State the MDE in the analysis plan; it is also what an honest null result is bounded by (see [experimental-rigor.md](experimental-rigor.md)).

## 6. Decisive-first milestones

Order the campaign so that **the paper exists at half the hours**.

1. Within 50% of the cap: the decisive experiment, meaning the headline comparison against its baseline at the sample that resolves the MDE. If the hours stop here, a paper (or an honest negative result) still exists.
2. Then the ablations that explain the headline.
3. Then breadth (more models, datasets, resolutions or lengths).
4. Then polish (extra seeds, appendix sweeps).

Each milestone names its device-hours price and the claim it unlocks. Keep the remaining hours as a reserve for re-runs and the experiments a reviewer is likely to ask for (some venues forbid new experiments at rebuttal, so those run before submission). Write the descope order down before the runs: what is cut first, and what is never cut.

## 7. Log, then re-plan at 50% and 80%

- **Log every run.** Each run on owned hardware appends one JSON row, when it ends, to `runs/compute.jsonl` or to a per-campaign `runs/<name>/compute*.jsonl`:
  `{"ts": "...", "cell": "c03", "device": "mac-studio", "start": "<ISO-8601>", "end": "<ISO-8601>", "phase": "experiments", "peak_mem": 41.2}`.
  When start and end are unknown, give the duration as `hours` (or `device_hours`). `track.py` reads the duration from `hours`, then `device_hours`, then `start`/`end`; it skips a row without a usable duration (including one with no `end` yet) and names it in a warning.
- **Read it.** `track.py` adds `| device U of C h (P%)` to the report line, an owned-hardware table (per device: device-hours, summed cell-hours, rows) to `cost.md`, and `device_hours_*` fields to `--json`. Device-hours are outside every USD total; an electricity or amortization cost, if the project counts one, is still a `compute` actual in `cost.json`.
- **Re-plan at 50% and at 80% of the cap.** Compare the hours spent with the milestones reached. Re-price what remains from the logged rows, not from the pilot. Descope from the end of the milestone list and log the descope. After 80%, the remaining hours finish the committed milestones and hold the reserve; no new arms start.
