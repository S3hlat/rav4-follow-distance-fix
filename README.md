# RAV4 follow-distance button — root-cause analysis and fix

Backup of the investigation into the steering-wheel **follow-distance button** on a
2025 Toyota RAV4 (ICE) running sunnypilot, and the device-side fix applied on
2026-12-25.

**Vehicle / build:** 2025 RAV4 ICE, `TOYOTA_RAV4_TSS2_2023` (non-SecOC, `RADAR_ACC | ANGLE_CONTROL`),
comma 4, sunnypilot v2026.003.000 (staging), ARS510 radar through a CAN-filter relay,
PR563 patch live.

## Symptom (as originally reported, 2026-12-25)

Pressing the wheel distance button while sunnypilot was engaged did nothing: no cluster-bar
change, no personality follow, no chime. (The original write-up described bars changing without
personality follow — see Correction below; that observation belongs to factory-ACC driving.)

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

## Correction 2 (2026-12-26, later the same day — relay advert discovery)

Correction 1's items 2 and 4 claimed the button was a dead end while openpilot is engaged:

> "**no CAN-visible trace of the button press exists while openpilot is engaged** on this car, so
> the wheel button cannot drive personality sync here" (Correction 1, item 4)
> "the car itself ignores the distance button … the press dies there" (Correction 1, item 2)

**That conclusion is falsified by the same f5 data.** The press IS on CAN — on a message the
first scans never looked at:

1. The radar-filter relay emits a **4-byte `0x2FF` advertisement** on bus 0 and bus 2
   (~50 Hz per bus, continuous). This matches the "four-byte 2FF advert" convention documented in
   [StarPilotHQ/StarPilot](https://github.com/StarPilotHQ/StarPilot)'s Toyota filter support
   (`radar_filter.py` PROFILES includes `TOYOTA_RAV4_TSS2_2023` with angle steering; the advert
   button is read as `data[0] >> 7`).
2. **Advert bit 7 = follow-distance button.** In ee--8 it fired at all 5 known presses; in f5 it
   fired in bursts at 125.0, 239.2, 241.2, 363.5, 365.7, 428.9 s — every one inside an engaged
   span. The relay sees the presses through its own path; the camera being dormant is irrelevant.
   The car-level ignore (Correction 1 item 2) stands — bars/gap never moved — but the *detection*
   path exists.
3. Sunnypilot v2026.003 already contains an `SDSU.FD_BUTTON` read — but in an `elif` after the
   `if TSS2:` branch, **unreachable for TSS2 cars**. That placement, not missing hardware support,
   is why the button never worked.
4. **v4 fix (current, live on device):** register `SDSU` non-required (`nan`) for this platform
   and sniff `FD_BUTTON` inside the TSS2 block with a 200 ms freshness guard. Offline replay of
   the real ee--8 + f5 segments through the real `CarInterface`: **28/28 presses → press+release
   `gapAdjustCruise` events, 1:1** (5 factory-ACC + 23 while openpilot engaged), LKAS events
   intact, CAN valid after ~1 s warm-up with zero invalid batches after. Patch:
   `follow-distance-fix-v4.patch` (machine-generated from the device base; `git apply` +
   byte-identical verified). Evidence: `evidence/0x2ff-advert-discovery.txt`,
   `evidence/v4-replay-verification.txt`.
5. Owner live-drive confirmation of v4 pending.

## Correction (2026-12-26)

The original findings below contain one wrong premise, corrected after the v3 live-drive test
(route `000000f5--08484dde2e`, v3 live on device) and owner confirmation:

> Original claim: "The wheel button IS visible to the comma — the DSU forwards presses as
> `ACC_CONTROL.DISTANCE` pulses on bus 0 … 5 presses while engaged." (Findings #1)

**Corrected findings:**
1. Segment `000000ee--fea9e1b1cd--8` is a **factory-ACC drive**, not an openpilot-engaged one.
   Discriminator: openpilot sent **zero** `ACC_CONTROL` frames in it (sendcan empty; a
   longitudinal-controlling openpilot must send them). `cruiseState.enabled` alone is ambiguous
   between factory ACC and openpilot control. Under factory ACC the camera is active and forwards
   button presses as `ACC_CONTROL.DISTANCE` pulses on bus 0 — that is real, but it only happens
   when openpilot is *not* in longitudinal control.
2. **While openpilot is engaged, the car itself ignores the distance button.** Proven in the f5
   route across every engaged span: the driver-selected-bars field (`0x399` byte1 bits 5-6) never
   moved, the gap (`0x1d3`) never moved, no car-side `ACC_CONTROL` on bus 0/2 (bus 0 carries only
   openpilot's own TX loopback, src 128), bus 1 has 36 addresses but never `0x343`. The press is
   an analog input to the front camera; with openpilot in control the camera is dormant and the
   press dies there. Owner confirmed the cluster bars do not change on press while engaged.
   Evidence: `evidence/f5-live-test-summary.txt` + `evidence/ee-8-mode-classification.txt`.
   **[Partially superseded by Correction 2: the car-level ignore stands, but the press IS
   CAN-visible via the relay's 0x2FF advert — see Correction 2.]**
3. **New signal (factory-ACC only):** `0x399` byte1 bits 5-6 = driver-selected bars
   (= 4 − `PCM_FOLLOW_DISTANCE`); it stepped 0–31 ms after each of the 5 ee--8 presses
   (press 3 stepped in the same frame window, ~0.2 ms),
   before the gap moved. `evidence/ee-8-mode-classification.txt`.
4. Consequence: ~~**no CAN-visible trace of the button press exists while openpilot is engaged** on
   this car, so the wheel button cannot drive personality sync here~~ **[FALSIFIED by Correction 2:
   the relay's 0x2FF advert carries the press at all times — the button works through the advert
   sniff (v4).]** This still differs from the RAV4 Prime, where the bars themselves move under
   sunnypilot control. The working path to change the gap is openpilot's own `ACC_CONTROL.DISTANCE`
   presses (the car accepts them — startup sync proved it twice), which is what the
   touchscreen/SDUI personality picker already does.
5. v3 is mechanically safe (0 `canError`, engagement clean across the live test) but can never
   fire while engaged. Device rolled back to vanilla `carstate.py` 2026-12-26 (owner-approved,
   md5-verified against the on-device backup); see
   `FOLLOW-DISTANCE-FIX.md`.

## Findings (2026-12-25 original — see Correction for the corrected picture)

1. **The wheel button IS visible to the comma** — the DSU forwards presses as `ACC_CONTROL.DISTANCE`
   pulses on **bus 0** (powertrain). Segment `000000ee--fea9e1b1cd--8`: 5 presses while engaged,
   cluster gap moved within 29–61 ms of each pulse. See `evidence/ee-8-wheel-button-presses.txt`.
   **[CORRECTED 2026-12-26: "while engaged" = factory ACC, not openpilot control — pulses exist
   only when openpilot is not in longitudinal control.]**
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

### v4 (current, live on device since 2026-12-26 — see Correction 2)
`follow-distance-fix-v4.patch`:
1. Registers `SDSU` (0x2FF) on the bus-0 parser as **non-required** (`float('nan')`) for this
   platform — a relay dropout can never invalidate CAN (same pattern as v3's `ACC_CONTROL`
   registration; the message is 4-byte on this car and parses fine into the 8-byte DBC definition,
   which already defines `FD_BUTTON` at bit 7).
2. Sniffs `FD_BUTTON` inside the TSS2 block (the vanilla `elif` that reads `SDSU.FD_BUTTON` sits
   after `if TSS2:` and is unreachable for TSS2 cars — that placement is the actual root cause),
   platform-scoped, with a 200 ms freshness guard so a relay dropout mid-press cannot latch the
   button.

Verification (v4): offline replay of the real `ee--8` + five engaged f5 segments through the real
`CarInterface` (real `CarParams` from the logs, SmartDSU on): **28/28 physical presses →
press+release `gapAdjustCruise` events, 1:1**, including all 23 presses made while openpilot was
engaged; LKAS button events intact; CAN valid after ~1 s warm-up, zero invalid batches after.
Live-drive confirmation pending.

### v3 (superseded by v4 — kept for the record)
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

Live-drive result (2026-12-25): mechanically clean (0 `canError`, engagement normal) but the
button remained dead — the pulses v3 sniffs only exist under factory ACC. `device-carstate-full-v3.diff`
shows the full device working tree (this fix + the separate PR563 radar patch). The PR563 revert
script reverts this fix too (same file).

Known limitation: presses made while ACC is off are not detected (the DSU is silent then, so no
pulses reach the bus).

## Relation to the sunnypilot RAV4 Prime workstream

The Prime (SecOC) fix ([forum thread 8603](https://community.sunnypilot.ai/t/toyota-rav4-prime-secoc-follow-distance-longitudinal-personality-synchronization/8603),
draft sunnypilot#2133 + opendbc#582) makes the *car* the source of truth because the Prime
**ignores** openpilot's distance requests — but on the Prime the button still works at the car
level (bars move, personality doesn't follow). This car is different again: openpilot's requests
are accepted, and the button reaches openpilot through the **relay's 0x2FF advert** (Correction 2)
rather than the camera — so the advert sniff (v4) is the right design here, and neither the
standard nor the Prime-style car-as-source-of-truth design applies.

## Contents

```
FOLLOW-DISTANCE-FIX.md        write-up (root cause, patch history, verification, revert notes)
follow-distance-fix-v1-REVERTED.patch  v1 patch — caused canError, reverted
follow-distance-fix-v3.patch  superseded by v4 (nan ACC_CONTROL registration + hold-timer sniff);
                              regenerated from the device base, git-apply + byte-identical verified
follow-distance-fix-v4.patch  current fix (nan SDSU registration + TSS2-block FD_BUTTON sniff with
                              freshness guard); machine-generated from device base, git-apply + byte-identical verified
device-carstate-full.diff     device carstate.py working-tree diff at v1 (historical)
device-carstate-full-v3.diff  device carstate.py working-tree diff at v3 (incl. PR563)
scan_distance.py              corpus scanner (gap / button / pulses)
scan_sendcan.py               openpilot TX distance-assert scanner
sendcan_scan.json             per-segment sendcan results
dist_scan/                    per-segment scan results (658 JSON files)
evidence/                     key timelines + aggregate stats, mode classification, live-test
                              summary, 0x2FF advert discovery, v4 replay verification
```

Raw rlogs (6.3 GB, 658 segments) are archived on the lab NAS, not in this repo.

---

*Original analysis compiled by `Qwen3.8-Flash-Next`, reviewed against the source measurements by `GLM-5.3-Flash-FP4` (2026-12-25). Correction 1 (mode classification) compiled by `GLM-5.3-Flash-FP4`, reviewed by `Qwen4-35B`. Correction 2 (0x2FF advert discovery + v4) compiled by `GLM-5.3-Flash-FP4`, reviewed by `Qwen4-35B`, on behalf of @S3hlat (Sehlat).*
