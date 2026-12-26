# Follow-distance button fix — 2025 RAV4 (TOYOTA_RAV4_TSS2_2023)

_Date: 2026-12-25. Device: comma 4, sunnypilot v2026.003.000 staging, PR563 patch live._
_**CORRECTION 2026-12-26:** the live-drive test (route `000000f5--08484dde2e`, v3 live) plus
byte-level re-analysis showed the root premise below was wrong: segment `ee--8` is a
**factory-ACC** drive (openpilot sent zero `ACC_CONTROL` in it), so its `ACC_CONTROL.DISTANCE`
pulses only exist when openpilot is NOT in longitudinal control. While openpilot is engaged, the
car itself ignores the distance button (bars field `0x399` b1>>5 and gap `0x1d3` never move;
no car-side `0x343` on bus 0/2; bus 1 never carries `0x343`). Owner confirmed no cluster-bar
change on press while engaged.

_**CORRECTION 2 (2026-12-26, later the same day):** the "dead end" consequence of Correction 1
is FALSIFIED — the press IS on CAN via the radar-filter relay's **4-byte `0x2FF` advert** (bit 7
= follow-distance button), firing at every press **including while openpilot is engaged**.
Sunnypilot's existing `SDSU.FD_BUTTON` read is unreachable for TSS2 cars (`elif` after
`if TSS2:`). **v4 (current, live on device):** platform-scoped non-required `SDSU` registration +
`FD_BUTTON` sniff inside the TSS2 block with 200 ms freshness guard. Offline replay of real
ee--8 + f5 segments: **28/28 presses → gapAdjustCruise events 1:1**, CAN valid after ~1 s
warm-up, zero invalid batches after. Details: `README.md` Correction 2 +
`evidence/0x2ff-advert-discovery.txt` + `evidence/v4-replay-verification.txt`.
Patch: `follow-distance-fix-v4.patch` (machine-generated, git-apply + byte-identical verified)._

_(Correction 1's original text, kept for the record: v3 is mechanically safe but can never fire
while engaged — superseded by Correction 2's v4. Device had been rolled back to vanilla
2026-12-26 owner-approved before v4 was deployed.)__

## Root cause (proven from owner's own corpus, 658 segments)
- Wheel-button presses ARE visible to the comma: the DSU forwards them as `ACC_CONTROL.DISTANCE`
  pulses (0x343) on **bus 0** (powertrain). Segment `000000ee--fea9e1b1cd--8`: 5 presses while
  engaged, gap followed each within 29–61 ms; zero `gapAdjustCruise` buttonEvents — sunnypilot
  ignored them.
- Bus 1 carries NO `ACC_CONTROL` on this car (0 frames in 658 segments).
- The car **accepts** distance requests (unlike the SecOC RAV4 Prime): in 10 startup segments
  openpilot's emulated presses moved the gap 1→2→3 right after engagement.
- Blocker: `carstate.py` disables the button sniff for all `RADAR_ACC | SECOC` cars:
  `if not (self.CP.flags & (ToyotaFlags.RADAR_ACC | ToyotaFlags.SECOC)):`
  On radar-ACC cars `cp_acc` already resolves to the bus-0 parser (line 65), so the pulses are
  one condition away from being usable.

Backup of the unpatched file: `/data/carstate.py.bak-folldist` on device (also
`/data/carstate.py.vanilla-now`).

## Patch history

### v1 (2026-12-25, REVERTED same day)
Widened the `RADAR_ACC | SECOC` exclusion for `TOYOTA_RAV4_TSS2_2023`. **Caused continuous
`canError` — car could not engage.** With SmartDSU active, `ACC_CONTROL` was never registered on
the bus-0 parser; the patch's `vl["ACC_CONTROL"]` access lazily registered it as required. The DSU
only sends `ACC_CONTROL` while ACC is active → timeout every second with ACC off → `canError` →
cannot engage → DSU stays silent. Proof: new drive segments `000000f3`/`000000f4` (canError ~1/s,
zero engagement, bus-0 `0x343` frames dropping to 0; in the evidence `rx_by_src`, source 128 is
openpilot's sendcan loopback echo, not car frames — car sources are 0/2). Reverted via `/data/carstate.py.bak-folldist`
+ reboot. v1's offline test missed it: it pre-registered `ACC_CONTROL` and fed synthetic frames —
the no-silence-case blind spot (same failure family as sunnypilot#2170's no-CAN-edge trap).

### v3 (current, live on device since 2026-12-25 20:45 MST reboot)
1. `ACC_CONTROL` registered **non-required** (`nan`) in `get_can_parsers` for this platform —
   a quiet DSU never invalidates CAN (pattern copied from sunnypilot's radar-bus `PCS_STATE`).
2. Button sniff in an `elif` (platform-scoped), with a 500 ms hold timer so sparse 33 Hz frames
   don't chop one press into multiple edges, and a silent DSU >500 ms reads as released.

Verification: replay of real `ee--8` frames (all buses, real CarParams, SmartDSU on): canValid
True after ~1 s; exactly 5 press + 5 release events 1:1 with the physical presses; no events
while DSU silent. Limitation: presses while ACC is off are invisible (DSU silent).

## Verification done
- v1 offline test (synthetic bus-0 frames, pre-registered `ACC_CONTROL`): 3 press cycles →
  3× events. PASS — but **insufficient**: it masked the required-registration bug because it
  pre-registered the message and never simulated a silent DSU.
- v3 replay of real `ee--8` frames (all buses, real CarParams, SmartDSU on): canValid True after
  ~1 s; exactly 5 press + 5 release events 1:1 with the physical presses; no events while DSU
  silent; canValid stays True through a DSU-silence phase. PASS.
- Reboot clean, no crashlogs, PR563 radar patch intact (`ars510` refs present).

## NOT yet done
- ~~Live drive verification of v3~~ — done 2026-12-25: mechanically clean but button dead under
  the v3 design; superseded by v4 (Correction 2).
- Live-drive verification of **v4** (current, live on device since 2026-12-26 reboot): engage,
  press the button → personality should follow with the chime. Owner to confirm.

## Interactions
- `revert_pr563.sh` does `git checkout -- carstate.py` → **also reverts the follow-distance fix**
  (same file). Restore order after a PR563 revert: re-run `install_pr563.sh` (or restore
  `/data/carstate.py.bak-folldist`, which already contains PR563's carstate changes), then
  `git apply follow-distance-fix-v4.patch` + reboot. (v3 patch kept for the record only.)
- `follow-distance-fix-v4.patch` is machine-generated from the device tree (`diff -u` against the
  pristine `/data/carstate.py.pre-v4` base); verified `git apply --check` clean and the applied
  result is byte-identical to the live device file (md5 9ce76c91479eeec47dbc4c67c8062b49).
- Distinct from the sunnypilot RAV4-Prime workstream (forum 8603 / PRs #2133 + opendbc#582):
  those are SecOC-gated and take the *car* as source of truth because the Prime **ignores**
  openpilot's requests. This car accepts them, and its button reaches openpilot via the relay's
  0x2FF advert — so the v4 advert sniff is the right design here. StarPilot cross-reference:
  StarPilotHQ/StarPilot supports this exact car+filter profile and reads the same advert bit
  (`radar_filter.py`, advert decode `data[0] >> 7`). Useful data point if Peter ever posts there
  (sunnypilot is off-limits by owner rule — do not post).

## Analysis artifacts
- `/srv/rav4-rlogs/scan_distance.py` — per-segment gap/button/pulse scanner (corpus extracted
  at `/srv/rav4-rlogs/corpus/`, results `dist_scan/*.json`).
- `/srv/rav4-rlogs/scan_sendcan.py` — openpilot TX DISTANCE asserts (`sendcan_scan.json`).
- Key stats: 658 segs; gap transitions in 11 (10 = startup sync via openpilot presses,
  1 = owner button presses); camera DISTANCE pulses: 23, all in ee--8; personalityChanged: 0.
