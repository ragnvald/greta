"""Headless runner — same pipeline and database as the GUI.

    python -m greta.cli estimate      time estimate for the ticked documents
    python -m greta.cli prepare       phase A only: read and sort the ticked laws (no ESIA needed)
    python -m greta.cli run           analyse the ticked documents, write PDF reports
    python -m greta.cli status        what is in the database
    python -m greta.cli read-as law|guideline <title, or part of it>
                                      what a document in regulations/ is: a law or regulation (as every
                                      document is until told otherwise), or a guideline or standard
"""
from __future__ import annotations

import sys
import time

from . import config, db, pipeline, report, wording


def _selected(con):
    return ([d["id"] for d in db.documents(con, "regulation") if d["selected"]],
            [d["id"] for d in db.documents(con, "eia") if d["selected"]])


def main(argv=None) -> int:
    cmd = (argv or sys.argv[1:] or ["status"])[0]
    con = db.connect()
    db.scan_folders(con)
    regs, eias = _selected(con)
    s = config.load_settings()
    if cmd == "status":
        for d in db.documents(con):
            n = con.execute("SELECT (SELECT COUNT(*) FROM requirements WHERE doc_id=?) + "
                            "(SELECT COUNT(*) FROM commitments WHERE doc_id=?)", (d["id"], d["id"])).fetchone()[0]
            g = con.execute("SELECT COUNT(*) FROM gaps WHERE eia_id=?", (d["id"],)).fetchone()[0]
            kind = "guideline" if config.is_guidance(d) else d["kind"]
            print(f"{'x' if d['selected'] else ' '} {kind:10s} {n:5d} items {g:5d} gaps  {d['title']}")
        return 0
    if cmd == "read-as":
        args = (argv or sys.argv[1:])[1:]
        what = {"law": config.LAW, "guideline": config.GUIDANCE}.get(args[0] if args else "")
        part = " ".join(args[1:]).strip().lower()
        hits = [d for d in db.documents(con, "regulation") if part and part in d["title"].lower()]
        if what is None or len(hits) != 1:
            print(__doc__ if what is None or not part else
                  f"{len(hits)} documents in regulations/ have “{part}” in their title; name exactly one.")
            return 2
        if pipeline.RunLock().in_use():
            print(wording.STANDING_BUSY)
            return 3
        changed = db.set_standing(con, hits[0]["id"], what)
        print(f"{hits[0]['title']}: {wording.STANDING[what].lower()}"
              + (". It is due to be read at the next run." if changed else " already."))
        return 0
    if cmd == "estimate":
        e = pipeline.estimate(con, regs, eias, s)
        for st in e.steps:           # the table of the Analysis tab: done so far | still to do | time
            done, left = wording.step_done(st.step, st.done, st.of, st.found)[0], wording.step_left(st.calls, st.cached, st.approx, st.unit)[0]
            print(f"{pipeline.STEP_LABELS[st.step]:43s} {done:64s} left: {left:18s} "
                  f"{wording.step_time(pipeline.fmt_duration(st.seconds) if st.seconds else '', st.calls, st.approx)}")
        print(f"TOTAL ≈ {pipeline.fmt_duration(e.seconds)} ({'measured' if e.measured else 'default'} model speed)")
        for w in e.warnings:
            print("WARNING:", w)
        return 0
    if cmd in ("run", "prepare"):
        last = {"k": None, "t": 0.0}

        def prog(step, done, total, label):
            k = (step, label)
            if k != last["k"] or done == total or time.time() - last["t"] > 60:
                last.update(k=k, t=time.time())
                print(f"[{time.strftime('%H:%M:%S')}] {step} · {label}: {done}/{total}", flush=True)

        t0 = time.time()
        try:
            ok = pipeline.Pipeline(con, s, on_progress=prog, on_log=lambda m: print(m, flush=True)).run(
                regs, eias, laws_only=cmd == "prepare")
        except pipeline.Busy as e:
            print(e)
            return 3
        if ok and cmd == "run":
            for eid in eias:
                if con.execute("SELECT 1 FROM gaps WHERE eia_id=? LIMIT 1", (eid,)).fetchone():
                    try:
                        print("Report:", report.build_pdf(con, eid), flush=True)
                    except Exception as e:      # one report failing must not hide the others
                        print(f"Report for document {eid} could not be written: {type(e).__name__}: {e}", flush=True)
        print(f"DONE in {pipeline.fmt_duration(time.time() - t0)}", flush=True)
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
