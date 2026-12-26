#!/usr/bin/env python3
"""Scan sendcan for openpilot's ACC_CONTROL.DISTANCE asserts + engaged gap mismatch."""
import os, glob, json, tempfile
import zstandard as zstd
import capnp
from multiprocessing import Pool

capnp.remove_import_hook()
log = capnp.load("/tmp/cereal/log.capnp", imports=["/tmp/cereal"])

def scan(path):
    seg = os.path.basename(os.path.dirname(path))
    with open(path, "rb") as f:
        raw = zstd.ZstdDecompressor().stream_reader(f).read()
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".bin")
    tmp.write(raw); tmp.close()
    try:
        with open(tmp.name, "rb") as fh:
            msgs = list(log.Event.read_multiple(fh))
        gap = None; engaged = False; bars = None
        tx_343 = 0; tx_dist = 0; tx_dist_while_engaged = 0
        for msg in msgs:
            w = msg.which()
            if w == "can":
                for c in msg.can:
                    if c.address == 0x1D3 and c.src == 0 and len(c.dat) >= 2:
                        gap = (c.dat[1] >> 3) & 3
            elif w == "sendcan":
                for c in msg.sendcan:
                    if c.address == 0x343 and len(c.dat) >= 3:
                        tx_343 += 1
                        if (c.dat[2] >> 4) & 1:
                            tx_dist += 1
                            if engaged: tx_dist_while_engaged += 1
            elif w == "carState":
                cs = msg.carState
                engaged = bool(cs.cruiseState.enabled)
            elif w == "hudControl":
                bars = msg.hudControl.leadDistanceBars
        return {"segment": seg, "gap_end": gap, "bars_end": bars,
                "tx_343": tx_343, "tx_dist": tx_dist, "tx_dist_engaged": tx_dist_while_engaged}
    except Exception as ex:
        return {"segment": seg, "error": repr(ex)}
    finally:
        os.unlink(tmp.name)

if __name__ == "__main__":
    files = sorted(glob.glob("/srv/rav4-rlogs/corpus/*/rlog.zst"))
    with Pool(8) as p:
        res = list(p.imap_unordered(scan, files, chunksize=4))
    json.dump(res, open("/srv/rav4-rlogs/sendcan_scan.json", "w"))
    errs = [r for r in res if "error" in r]
    tx = [r for r in res if r.get("tx_dist", 0) > 0]
    tx_any = [r for r in res if r.get("tx_343", 0) > 0]
    print(f"segments: {len(res)} errors: {len(errs)}")
    print(f"segments with ANY sendcan 0x343: {len(tx_any)}")
    print(f"segments with DISTANCE asserted: {len(tx)}")
    tot = sum(r.get("tx_dist", 0) for r in res)
    tote = sum(r.get("tx_dist_engaged", 0) for r in res)
    print(f"total DISTANCE assert frames: {tot} (engaged: {tote})")
    for r in sorted(tx, key=lambda x: -x["tx_dist"])[:15]:
        print(r["segment"], "tx_dist:", r["tx_dist"], "engaged:", r["tx_dist_engaged"], "gap:", r["gap_end"], "bars:", r["bars_end"])
    # mismatch stats: engaged segments where gap != 4-bars
    mm = [r for r in res if r.get("gap_end") and r.get("bars_end") and r["gap_end"] != 4 - r["bars_end"]]
    print(f"segments ending with gap != desired(bars): {len(mm)}")
