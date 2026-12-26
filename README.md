# RAV4 follow-distance button — root-cause analysis and fix

Backup of the investigation into the steering-wheel **follow-distance button** on a
2025 Toyota RAV4 (ICE) running sunnypilot, and the device-side fix applied on
2026-12-25.

**Vehicle / build:** 2025 RAV4 ICE, `TOYOTA_RAV4_TSS2_2023` (non-SecOC, `RADAR_ACC | ANGLE_CONTROL`),
comma 4, sunnypilot v2026.003.000 (staging), ARS510 radar through a CAN-filter relay,
PR563 patch live.

## Symptom

Pressing the wheel distance button changed the instrument-cluster gap bars, but sunnypilot's
longitudinal personality never followed. No `gapAdjustCruise` button events, no personality-change
chime.

## Method

Full offline scan of 658 archived rlog segments from the vehicle (the ARS510 validation corpus,
archived on the lab NAS). Scripts in this repo:

- `scan_distance.py` — per-segment tracker: `PCM_CRUISE_2.PCM_FOLLOW_DISTANCE` (0x1D3, bus 0),
  camera `ACC_CONTROL.DISTANCE` (0x343) per bus, `gapAdjustCruise` button events,
  `personalityChanged` events. Output: `dist_scan/*.json`.
- `scan_sendcan.py` — openpilot's **transmitted** `ACC_CONTROL.DISTANCE` asserts (sendcan),
  to separate openpilot's emulated presses from the car's own signals. Output: `sendcan_scan.json`.

Signal decode notes: dbc `@0` = big-endian; `PCM_FOLLOW_DISTANCE` = `12|2@0+` → `(b1>>3)&3`;
`ACC_CONTROL.DISTANCE` = `20|1@0+` → `(b2>>4)&1`; CAN bus field in rlog is `src`, not `bus`.

## Findings (all from the vehicle's own data)

1. **The wheel button IS visible to the comma** — the DSU forwards presses as `ACC_CONTROL.DISTANCE`
   pulses on **bus 0** (powertrain). Segment `000000ee--fea9e1b1cd--8`: 5 presses while engaged,
   cluster gap moved within 29–61 ms of each pulse. See `evidence/ee-8-wheel-button-presses.txt`.
2. **Bus 1 carries no `ACC_CONTROL` on this car at all** (0 frames across 658 segments), so the
   standard camera-bus sniff has nothing to read here.
3. **The car accepts distance requests** — unlike the SecOC RAV4 Prime. In 10 segments openpilot's
   own emulated presses (sendcan) moved the gap 1→2→3 right after engagement
   (`evidence/startup-sync-example` section, `evidence/aggregate-stats.txt`).
4. **The blocker is one condition** in `opendbc/car/toyota/carstate.py`: the distance-button sniff
   is disabled for all `RADAR_ACC | SECOC` cars. On radar-ACC cars the parser it would read
   (`cp_acc`) already resolves to the bus-0 parser — the pulses were one condition away from working.

## Fix

### v1 (applied 2026-12-25, REVERTED same day)
`follow-distance-fix-v1-REVERTED.patch` widened the condition so the button sniff ran on this
platform. **It caused continuous `canError` and the car could not engage.** Mechanism: with
SmartDSU active, `ACC_CONTROL` was never registered on the bus-0 parser; the patch's
`vl["ACC_CONTROL"]` access lazily registered it as a *required* message. The DSU only transmits
`ACC_CONTROL` while ACC is active, so with ACC off the parser timed out every second →
`canError` → cannot engage → DSU stays silent (self-sustaining). Proof: new drive segments
`000000f3`/`000000f4` show `canError` ~1/s, zero engagement, and `0x343` bus-0 frames dropping
to 0 (in the evidence file's `rx_by_src`, source 128 is openpilot's own sendcan loopback echo,
not car frames — car-originated sources are 0/2). Reverted by restoring `/data/carstate.py.bak-folldist` + reboot.

v1's offline test missed this because it pre-registered `ACC_CONTROL` and fed it synthetic
frames — the exact no-silence-case blind spot that sunnypilot#2170 documents for edge-triggered
state machines.

### v3 (current, live on device since 2026-12-25 20:45 MST reboot)
`follow-distance-fix-v3.patch`:
1. Registers `ACC_CONTROL` on the bus-0 parser as **non-required** (`float('nan')`) in
   `get_can_parsers` — a quiet DSU can never make CAN invalid (same pattern sunnypilot uses for
   the radar-bus `PCS_STATE`).
2. Button sniff in an `elif` for this platform only (no behavior change for other cars), with a
   500 ms hold timer: the last `DISTANCE` value is held across sparse frames (DSU sends ~33 Hz,
   updates run at 100 Hz — a naive `vl_all` check chops one press into several), and a DSU silent
   >500 ms reads as released so the state cannot latch.

Verification (v3): replay of the vehicle's **real** CAN frames from segment
`000000ee--fea9e1b1cd--8` (all three buses, real CarParams with SmartDSU on, real `CarInterface`):
- `canValid` True after ~1 s normal warm-up; stays True through a DSU-silence phase.
- Exactly **5 press + 5 release** `gapAdjustCruise` events, 1:1 with the five physical presses.
- No spurious events while `ACC_CONTROL` is absent.

Live-drive confirmation pending. `device-carstate-full-v3.diff` shows the full device working tree
(this fix + the separate PR563 radar patch). The PR563 revert script reverts this fix too (same file).

Known limitation: presses made while ACC is off are not detected (the DSU is silent then, so no
pulses reach the bus).

## Relation to the sunnypilot RAV4 Prime workstream

The Prime (SecOC) fix ([forum thread 8603](https://community.sunnypilot.ai/t/toyota-rav4-prime-secoc-follow-distance-longitudinal-personality-synchronization/8603),
draft sunnypilot#2133 + opendbc#582) makes the *car* the source of truth because the Prime
**ignores** openpilot's distance requests. This car is the opposite case: requests are accepted,
so restoring the standard two-way flow is correct, and the SecOC-gated PRs would not cover it.
The blanket `RADAR_ACC` exclusion is too wide — on this platform the button is sniffable on bus 0.

## Contents

```
FOLLOW-DISTANCE-FIX.md        write-up (root cause, patch history, verification, revert notes)
follow-distance-fix-v1-REVERTED.patch  v1 patch — caused canError, reverted
follow-distance-fix-v3.patch  current fix (nan registration + hold-timer button sniff);
                              regenerated from the device base, git-apply + byte-identical verified
device-carstate-full.diff     device carstate.py working-tree diff at v1 (historical)
device-carstate-full-v3.diff  device carstate.py working-tree diff at v3 (incl. PR563)
scan_distance.py              corpus scanner (gap / button / pulses)
scan_sendcan.py               openpilot TX distance-assert scanner
sendcan_scan.json             per-segment sendcan results
dist_scan/                    per-segment scan results (658 JSON files)
evidence/                     key timelines + aggregate stats
```

Raw rlogs (6.3 GB, 658 segments) are archived on the lab NAS, not in this repo.

---

*Compiled by `Qwen3.8-Flash-Next`, reviewed against the source measurements by `GLM-5.3-Flash-FP4`, on behalf of @S3hlat (Sehlat).*
