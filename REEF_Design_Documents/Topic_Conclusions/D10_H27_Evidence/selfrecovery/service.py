#!/usr/bin/env python3
"""H27 self-recovery probe: local SQLite acceptance, durable markers, snapshots, recovery."""
import argparse, hashlib, hmac, json, os, shutil, sqlite3, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
DB = HERE / "state.sqlite"
JOURNAL = Path(str(DB) + "-journal")
BARRIER = HERE / "barrier.json"
RESPONSE = HERE / "response.json"
RECEIPT = HERE / "receipt-C1.json"
INTENT = HERE / "intent.json"
COMMITTED = HERE / "committed.json"
SNAPSHOTS = HERE / "snapshots"
RECOVERY = HERE / "recovery.json"


def utc():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


def sha_bytes(b):
    return hashlib.sha256(b).hexdigest()


def sha_file(p):
    return sha_bytes(Path(p).read_bytes())


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()


def durable_write(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, data.encode() if isinstance(data, str) else data)
        os.fsync(fd)
    finally:
        os.close(fd)
    try:
        dfd = os.open(path.parent, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dfd)
    except OSError:
        pass
    finally:
        os.close(dfd)


def connect(readonly=False):
    if readonly:
        conn = sqlite3.connect(DB.as_uri() + "?mode=ro", uri=True, timeout=30)
    else:
        conn = sqlite3.connect(DB, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    for p in (DB, JOURNAL, BARRIER, RESPONSE, RECEIPT, INTENT, COMMITTED, RECOVERY):
        p.unlink(missing_ok=True)
    conn = connect()
    conn.executescript("""
        PRAGMA journal_mode=DELETE;
        PRAGMA synchronous=FULL;
        CREATE TABLE offers(id TEXT PRIMARY KEY, terms TEXT NOT NULL, state TEXT NOT NULL);
        CREATE TABLE decisions(id TEXT PRIMARY KEY, operation TEXT NOT NULL, status TEXT NOT NULL,
            claim TEXT NOT NULL, receipt TEXT, base_digest TEXT, target_digest TEXT);
        CREATE TABLE commitments(id TEXT PRIMARY KEY, ref TEXT NOT NULL UNIQUE);
        CREATE TABLE effects(id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL);
        CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        INSERT INTO offers VALUES('I1','v1','open');
        INSERT INTO meta VALUES('generation','0');
    """)
    conn.commit()
    conn.close()
    return status()


def snapshot(gen):
    SNAPSHOTS.mkdir(exist_ok=True)
    dest = SNAPSHOTS / f"snapshot-{gen}.sqlite"
    if dest.exists():
        dest.unlink()
    src = sqlite3.connect(DB, timeout=30)
    dst = sqlite3.connect(dest)
    with dst:
        src.backup(dst)
    dst.close(); src.close()
    record = {"generation": gen, "utc": utc(), "db_sha256": sha_file(DB),
              "snapshot_sha256": sha_file(dest), "snapshot_size": dest.stat().st_size}
    durable_write(SNAPSHOTS / f"snapshot-{gen}.json", json.dumps(record, indent=2) + "\n")
    return record


def restore(snapshot_path):
    snap = Path(snapshot_path)
    if not snap.exists():
        raise FileNotFoundError(snap)
    for p in (JOURNAL, BARRIER, RESPONSE, RECOVERY):
        p.unlink(missing_ok=True)
    tmp = DB.with_suffix(".restore.tmp")
    shutil.copyfile(snap, tmp)
    os.replace(tmp, DB)
    conn = connect()
    integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
    conn.close()
    return {"restored_from": str(snap), "restored_sha256": sha_file(DB), "integrity": integrity}


def receipt_for(claim):
    body = {"issuer": "S", "invitation": "I1", "terms": "v1", "actor": "standing",
            "operation": "accept-I1", "action": "accept", "order": 1, "tick": 8,
            "commitment": "C1", "claim": claim}
    body["signature"] = sha_bytes(b"H27-local-receipt-v1" + canonical(body))
    return body


def park(point, conn):
    record = {"point": point, "utc": utc(), "pid": os.getpid(), "db": str(DB),
              "db_size": DB.stat().st_size if DB.exists() else 0,
              "journal_exists": JOURNAL.exists(),
              "in_transaction": conn.in_transaction,
              "offer_state": conn.execute("SELECT state FROM offers WHERE id='I1'").fetchone()[0],
              "decision": bool(conn.execute("SELECT 1 FROM decisions WHERE id='I1'").fetchone()),
              "commitment": bool(conn.execute("SELECT 1 FROM commitments WHERE id='C1'").fetchone())}
    durable_write(BARRIER, json.dumps(record, indent=2) + "\n")
    while True:
        time.sleep(0.2)


def do_accept(cut):
    durable_write(INTENT, json.dumps({"utc": utc(), "pid": os.getpid(), "operation": "accept-I1",
                                      "invitation": "I1", "terms": "v1"}, indent=2) + "\n")
    conn = connect()
    conn.execute("BEGIN IMMEDIATE")
    row = conn.execute("SELECT state FROM offers WHERE id='I1'").fetchone()
    if row is None or row[0] != "open":
        raise RuntimeError("offer is not open")
    claim = sha_bytes((utc() + "-claim").encode())
    receipt = receipt_for(claim)
    receipt_json = canonical(receipt).decode()
    conn.execute("UPDATE offers SET state='accepted' WHERE id='I1'")
    conn.execute("INSERT INTO decisions VALUES('I1','accept-I1','committed',?,?,?,?)",
                 (claim, receipt_json, "base-digest", "target-digest"))
    conn.execute("INSERT INTO commitments VALUES('C1','I1/v1')")
    conn.execute("INSERT INTO effects(kind) VALUES('charge')")
    if cut == "A":
        park("A-before-commit", conn)
    conn.commit()
    committed = {"claim": claim, "receipt": receipt,
                 "receipt_sha256": sha_bytes(receipt_json.encode()), "utc": utc()}
    durable_write(COMMITTED, json.dumps(committed, indent=2) + "\n")
    durable_write(RECEIPT, json.dumps(committed, indent=2) + "\n")
    if cut == "B":
        park("B-after-commit-before-response", conn)
    response = {"status": "accepted", "invitation": "I1", "terms": "v1", "commitment": "C1",
                "claim": claim, "receipt": receipt,
                "receipt_sha256": sha_bytes(receipt_json.encode())}
    durable_write(RESPONSE, json.dumps(response, indent=2) + "\n")
    if cut == "C":
        park("C-after-response-before-exit", conn)
    conn.close()
    return response


def status(readonly=False):
    if not DB.exists():
        return {"db_exists": False, "state": "unknown"}
    conn = connect(readonly=readonly)
    integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
    offer = conn.execute("SELECT state FROM offers WHERE id='I1'").fetchone()
    decision = conn.execute("SELECT status, claim, receipt FROM decisions WHERE id='I1'").fetchone()
    commitments = conn.execute("SELECT id, ref FROM commitments ORDER BY id").fetchall()
    effects = conn.execute("SELECT kind, COUNT(*) AS n FROM effects GROUP BY kind ORDER BY kind").fetchall()
    meta = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM meta")}
    result = {"db_exists": True, "integrity": integrity, "offer_state": offer[0] if offer else None,
              "decision": dict(decision) if decision else None,
              "commitments": [dict(r) for r in commitments],
              "commitment_count": len(commitments),
              "receipt_count": 1 if decision and decision["receipt"] else 0,
              "effects": [dict(r) for r in effects],
              "meta": meta,
              "journal_exists": JOURNAL.exists(),
              "barrier_exists": BARRIER.exists(),
              "response_exists": RESPONSE.exists(),
              "receipt_file_exists": RECEIPT.exists(),
              "intent_exists": INTENT.exists(),
              "committed_exists": COMMITTED.exists()}
    conn.close()
    return result


def recover():
    if not DB.exists():
        result = {"state": "unknown", "reason": "database missing", "utc": utc()}
    else:
        s = status()
        if s["integrity"] != "ok":
            result = {"state": "unknown", "reason": "integrity check failed", "utc": utc(), "status": s}
        elif s["meta"].get("generation") != "0":
            result = {"state": "unknown", "reason": "generation marker missing or invalid", "utc": utc(), "status": s}
        elif s["decision"] and s["decision"]["status"] == "committed" and s["commitments"]:
            result = {"state": "committed", "reason": "committed decision and commitment present",
                      "utc": utc(), "status": s}
        elif COMMITTED.exists() or RESPONSE.exists():
            record = None
            for p in (COMMITTED, RESPONSE):
                if p.exists():
                    try:
                        record = json.loads(p.read_text())
                    except Exception:
                        record = None
                    if record and verify_receipt(record):
                        break
                    record = None
            if record and verify_receipt(record):
                after = reconcile_from_receipt(record)
                result = {"state": "committed", "reason": "external commit marker reconciled after database rollback",
                          "utc": utc(), "status": after, "marker": str(COMMITTED if COMMITTED.exists() else RESPONSE)}
            else:
                result = {"state": "unknown", "reason": "commit marker present but database lacks C1",
                          "utc": utc(), "status": s}
        elif INTENT.exists():
            result = {"state": "unknown", "reason": "acceptance intent present; final outcome not proven",
                      "utc": utc(), "status": s}
        elif s["decision"] is None and s["offer_state"] == "open" and s["commitment_count"] == 0:
            result = {"state": "open", "reason": "intact database shows an open offer with no decision",
                      "utc": utc(), "status": s}
        else:
            result = {"state": "unknown", "reason": "inconsistent local state", "utc": utc(), "status": s}
    durable_write(RECOVERY, json.dumps(result, indent=2) + "\n")
    return result


def verify_receipt(record):
    receipt = record.get("receipt")
    if not isinstance(receipt, dict):
        return False
    body = {k: v for k, v in receipt.items() if k != "signature"}
    expected = sha_bytes(b"H27-local-receipt-v1" + canonical(body))
    return (hmac.compare_digest(expected, str(receipt.get("signature", "")))
            and receipt.get("issuer") == "S" and receipt.get("invitation") == "I1"
            and receipt.get("terms") == "v1" and receipt.get("operation") == "accept-I1"
            and receipt.get("commitment") == "C1" and record.get("claim") == receipt.get("claim"))


def reconcile_from_receipt(record):
    receipt = record["receipt"]
    receipt_json = canonical(receipt).decode()
    conn = connect()
    conn.execute("BEGIN IMMEDIATE")
    conn.execute("UPDATE offers SET state='accepted' WHERE id='I1' AND state='open'")
    conn.execute("INSERT OR IGNORE INTO decisions VALUES('I1','accept-I1','committed',?,?,?,?)",
                 (record["claim"], receipt_json, "base-digest", "target-digest"))
    conn.execute("INSERT OR IGNORE INTO commitments VALUES('C1','I1/v1')")
    if not conn.execute("SELECT 1 FROM effects WHERE kind='charge' LIMIT 1").fetchone():
        conn.execute("INSERT INTO effects(kind) VALUES('charge')")
    conn.commit()
    conn.close()
    return status()


def snapshot_fallback(snapshot_path, with_receipt):
    restored = restore(snapshot_path)
    after = status()
    record = None
    if with_receipt and RECEIPT.exists():
        record = json.loads(RECEIPT.read_text())
    if record and verify_receipt(record):
        after = reconcile_from_receipt(record)
        result = {"state": "committed", "reason": "external signed receipt reconciled after snapshot restore",
                  "restore": restored, "external_receipt": record, "status": after}
    elif record:
        result = {"state": "unknown", "reason": "external receipt present but signature or binding failed",
                  "restore": restored, "external_receipt": record, "status": after}
    else:
        result = {"state": "unknown", "reason": "snapshot restored; post-snapshot history cannot be excluded",
                  "restore": restored, "status": after}
    durable_write(RECOVERY, json.dumps(result, indent=2) + "\n")
    return result


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    sub.add_parser("status")
    sub.add_parser("recover")
    a = sub.add_parser("accept"); a.add_argument("--cut", choices=["A", "B", "C", "N"], default="N")
    s = sub.add_parser("snapshot"); s.add_argument("--gen", type=int, required=True)
    r = sub.add_parser("restore"); r.add_argument("--snapshot", required=True)
    f = sub.add_parser("fallback"); f.add_argument("--snapshot", required=True); f.add_argument("--with-receipt", action="store_true")
    sub.add_parser("reset")
    args = p.parse_args()
    if args.cmd == "init": out = init_db()
    elif args.cmd == "status": out = status()
    elif args.cmd == "recover": out = recover()
    elif args.cmd == "accept": out = do_accept(args.cut)
    elif args.cmd == "snapshot": out = snapshot(args.gen)
    elif args.cmd == "restore": out = restore(args.snapshot)
    elif args.cmd == "fallback": out = snapshot_fallback(args.snapshot, args.with_receipt)
    elif args.cmd == "reset": out = init_db()
    print(json.dumps(out, indent=2))

if __name__ == "__main__":
    main()
