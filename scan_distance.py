#!/usr/bin/env python3
"""Scan archived 2025 RAV4 (TOYOTA_RAV4_TSS2_2023, nodsu) rlogs for follow-distance behavior.

Per segment, track:
  gap      = PCM_CRUISE_2 (0x1D3) PCM_FOLLOW_DISTANCE 12|2@0+ -> (b1>>3)&3   [bus 0, from car]
  dist_b0  = ACC_CONTROL  (0x343) DISTANCE 20|1@0+ -> (b2>>4)&1 on bus 0    [openpilot->car]
  dist_b1  = same on bus 1                                                  [camera->harness]
  bars     = hudControl.leadDistanceBars (1..3)                             [device personality]
  pchg     = EventName.personalityChanged (122) in carState.events
  engaged  = carState.vCruiseEngaged
Writes JSON per segment -> /srv/rav4-rlogs/dist_scan/<seg>.json
"""
import os, glob, json, tempfile, sys
import zstandard as zstd
import capnp
from multiprocessing import Pool

capnp.remove_import_hook()
LOG = "/tmp/cereal/log.capnp"
log = capnp.load(LOG, imports=["/tmp/cereal"])

SEG_GLOB = "/srv/rav4-rlogs/corpus/*/rlog.zst"
OUT = "/srv/rav4-rlogs/dist_scan"

def scan(path):
    seg = os.path.basename(os.path.dirname(path))
    with open(path, "rb") as f:
        raw = zstd.ZstdDecompressor().stream_reader(f).read()
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".bin")
    tmp.write(raw); tmp.close()
    try:
        with open(tmp.name, "rb") as fh:
            log_list = list(log.Event.read_multiple(fh))
        gap = None; dist = {0: None, 1: None}; bars = None; engaged = None
        gap_tr = []; dist_tr = {0: [], 1: []}; bars_tr = []; pchg = []; gap_btn = []
        n_can = 0; n_1d3 = 0; n_343 = {0: 0, 1: 0}
        dist_assert_s = {0: 0, 1: 0}
        for msg in log_list:
            which = msg.which()
            if which == "can":
                tms = msg.logMonoTime // 1_000_000
                for c in msg.can:
                    a = c.address
                    if a == 0x1D3 and c.src == 0:
                        n_1d3 += 1
                        d = c.dat
                        if len(d) >= 2:
                            v = (d[1] >> 3) & 3
                            if gap is None: gap = v
                            elif v != gap:
                                gap_tr.append({"t": tms, "from": gap, "to": v})
                                gap = v
                    elif a == 0x343:
                        src = c.src
                        if src in (0, 1):
                            n_343[src] += 1
                            d = c.dat
                            if len(d) >= 3:
                                v = (d[2] >> 4) & 1
                                if v: dist_assert_s[src] += 1
                                if dist[src] is None: dist[src] = v
                                elif v != dist[src]:
                                    dist_tr[src].append({"t": tms, "from": dist[src], "to": v})
                                    dist[src] = v
                        n_can += 1
            elif which == "hudControl":
                b = msg.hudControl.leadDistanceBars
                if bars is None: bars = b
                elif b != bars:
                    bars_tr.append({"t": msg.logMonoTime // 1_000_000, "from": bars, "to": b})
                    bars = b
            elif which == "carState":
                cs = msg.carState
                try: eng = cs.cruiseState.enabled
                except Exception: eng = False
                if engaged is None: engaged = bool(eng)
                elif bool(eng) != engaged:
                    engaged = bool(eng)
                for be_ in cs.buttonEvents:
                    if be_.pressed and be_.type == "gapAdjustCruise":
                        gap_btn.append({"t": msg.logMonoTime // 1_000_000})
            elif which == "onroadEvents":
                for e in msg.onroadEvents:
                    if e.name == "personalityChanged":
                        pchg.append({"t": msg.logMonoTime // 1_000_000})
        return {"segment": seg, "gap_start": gap, "gap_transitions": gap_tr,
                "bars_start": bars, "bars_transitions": bars_tr,
                "gap_button_events": len(gap_btn),
                "personality_changed_events": len(pchg),
                "dist_assert_count": dist_assert_s,
                "dist_transitions": dist_tr,
                "n_1d3": n_1d3, "n_343": n_343, "engaged_seen": engaged}
    except Exception as ex:
        return {"segment": seg, "error": repr(ex)}
    finally:
        os.unlink(tmp.name)

if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    files = sorted(glob.glob(SEG_GLOB))
    lo, hi = int(sys.argv[1]), int(sys.argv[2])
    files = files[lo:hi]
    with Pool(8) as p:
        for r in p.imap_unordered(scan, files, chunksize=4):
            with open(os.path.join(OUT, r["segment"] + ".json"), "w") as f:
                json.dump(r, f)
    print(f"shard {lo}-{hi}: {len(files)} segments done")
