"""Verify captured H24 page images. All SQLite opens target fresh disposable copies."""

import hashlib
import json
import sqlite3
import struct
import tempfile
from contextlib import closing
from pathlib import Path


JOURNAL_MAGIC = bytes.fromhex("d9d505f920a163d7")
RECEIPT = {"issuer":"S", "invitation":"I1", "terms":"v1", "actor":"standing", "operation":"accept-I1",
           "action":"accept", "order":1, "tick":8, "commitment":"C1"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def rollback_pages(main, journal):
    """Parse the active segments of a single-database DELETE journal and reconstruct its preimage."""
    require(len(journal) > 512 and journal[:8] == JOURNAL_MAGIC, "Missing valid rollback-journal header")
    require(not journal.endswith(JOURNAL_MAGIC), "Unexpected super-journal trailer in the single-database fixture")
    require(main.startswith(b"SQLite format 3\x00"), "Main image does not contain a SQLite header")
    page_size = int.from_bytes(main[16:18], "big")
    if page_size == 1:
        page_size = 65536
    require(512 <= page_size <= 65536 and page_size & (page_size-1) == 0, "Invalid database page size")
    require(len(main) % page_size == 0, "Truncated main database page")
    headers, records, seen_pages = [], [], set()
    restored = bytearray(main)
    offset = 0
    while offset < len(journal):
        require(journal[offset:offset+8] == JOURNAL_MAGIC, "Invalid active segment header")
        count, nonce, db_pages, sector, segment_pagesize = struct.unpack_from(">5I", journal, offset+8)
        require(32 <= sector <= 65536 and sector & (sector-1) == 0, "Invalid sector size")
        require(segment_pagesize == page_size and db_pages > 0, "Header does not match captured database")
        if headers:
            require((db_pages,sector) == (headers[0]["initial_pages"],headers[0]["sector_size"]),
                    "Journal segments disagree about the original database")
        require(offset+sector <= len(journal), "Incomplete journal header sector")
        payload_start = offset+sector
        record_size = page_size+8
        nrecords = (len(journal)-payload_start)//record_size if count == 0xffffffff else count
        require(payload_start+nrecords*record_size <= len(journal), "Incomplete journal record")
        headers.append({"offset":offset, "page_count_field":count, "records":nrecords, "checksum_nonce":nonce,
                        "initial_pages":db_pages, "sector_size":sector, "page_size":page_size})
        offset = payload_start
        for _ in range(nrecords):
            page = int.from_bytes(journal[offset:offset+4], "big")
            require(1 <= page <= db_pages and page not in seen_pages, "Invalid or duplicate original page")
            seen_pages.add(page)
            old = journal[offset+4:offset+4+page_size]
            stored = int.from_bytes(journal[offset+4+page_size:offset+record_size], "big")
            checksum = (nonce + sum(old[i] for i in range(page_size-200,0,-200))) & 0xffffffff
            require(stored == checksum, f"Bad journal checksum on page {page}")
            page_start = (page-1)*page_size
            current = main[page_start:page_start+page_size]
            require(len(current) == page_size, "Journal page falls beyond captured H24 main database")
            restored[page_start:page_start+page_size] = old
            records.append({"page":page, "record_offset":offset, "checksum":stored,
                            "original_sha256":sha(old), "main_sha256":sha(current), "changed":current != old})
            offset += record_size
        if offset < len(journal):
            aligned = ((offset+sector-1)//sector)*sector
            require(not any(journal[offset:min(aligned,len(journal))]), "Unexpected journal padding")
            offset = aligned
            if offset < len(journal) and not any(journal[offset:]):
                break
    changed = [r["page"] for r in records if r["changed"]]
    require(changed, "No main database page differs from its journal preimage")
    initial_pages = headers[0]["initial_pages"]
    require(initial_pages*page_size <= len(main), "Truncated original database size")
    info = {"size":len(journal), "sha256":sha(journal), "page_size":page_size, "initial_pages":initial_pages,
            "headers":headers, "records":records, "changed_pages":changed, "super_journal":None}
    return bytes(restored[:initial_pages*page_size]), info


def inspect_sqlite(path, domain, instance, immutable):
    suffix = "?mode=ro&immutable=1" if immutable else "?mode=rw"
    with closing(sqlite3.connect(path.as_uri()+suffix, uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        integrity = [row[0] for row in conn.execute("PRAGMA integrity_check")]
        require(integrity == ["ok"], f"Invalid captured database: {integrity}")
        decision = dict(conn.execute("SELECT * FROM decisions WHERE branch=?", (domain,)).fetchone())
        raw = decision.pop("receipt")
        receipt = json.loads(raw) if raw is not None else None
        if receipt is not None:
            require(isinstance(receipt.get("signature"), str) and len(bytes.fromhex(receipt["signature"])) == 32,
                    "Missing signed C1 receipt")
        decision["receipt"] = {key:value for key,value in receipt.items() if key != "signature"} if receipt else None
        decision["stored_receipt_sha256"] = sha(raw.encode()) if raw is not None else None
        anchor = dict(conn.execute("SELECT generation,digest,visibility,claim_hash FROM anchors WHERE branch=?",
                                   (domain,)).fetchone())
        claim = anchor.pop("claim_hash")
        anchor["pending"] = claim is not None
        events = [dict(row) for row in conn.execute(
            "SELECT seq,instance,branch,op,status FROM events WHERE branch=? AND instance=? AND op='decide_commit'",
            (domain,instance))]
        audit = [dict(row) for row in conn.execute(
            "SELECT d.*,e.instance FROM decision_events d LEFT JOIN events e ON d.seq=e.seq "
            "WHERE d.branch=? AND d.status='committed' ORDER BY d.seq", (domain,))]
        roots = dict(conn.execute("SELECT name,rootpage FROM sqlite_schema WHERE name IN "
                                  "('decisions','events','decision_events','anchors')"))
    return {"decision":decision, "anchor":anchor, "claim_sha256":claim, "commit_events":events,
            "decision_audit":audit, "table_root_pages":roots, "integrity_check":integrity}


def verify_view(view, committed, domain, instance, claim, receipt_sha):
    d, a = view["decision"], view["anchor"]
    require(d["branch"] == domain and d["operation"] == "accept-I1", "Wrong decision identity")
    require(d["claim_sha256"] == view["claim_sha256"] == claim and a["pending"], "Reservation binding mismatch")
    require(d["generation"] == a["generation"] == 0 and (d["base"], d["base_visibility"]) ==
            (a["digest"],a["visibility"]) and d["receipt_sha"] == receipt_sha, "Reservation inputs mismatch")
    require(d["status"] == ("committed" if committed else "undecided"), "Unexpected decision status")
    require(d["stored_receipt_sha256"] == (receipt_sha if committed else None), "Signed receipt digest mismatch")
    require(d["receipt"] == (RECEIPT if committed else None), "Signed receipt fields mismatch")
    events, audit = view["commit_events"], view["decision_audit"]
    require(len(events) == len(audit) == int(committed), "Unexpected durable commit or decision audit count")
    if committed:
        e, entry = events[0], audit[0]
        require(e["instance"] == entry["instance"] == instance and e["seq"] == entry["seq"] and e["status"] == 200
                and entry["operation"] == d["operation"] and entry["claim_sha256"] == claim
                and entry["receipt_sha"] == receipt_sha, "Commit and decision audit disagree with reserved receipt")


def inspect_capture(directory, branch, domain, instance, claim_sha256, receipt_sha256):
    """Confirm physical writeback and recover the captured images in an unlocked disposable directory."""
    require(branch in ("undecided","decided"), "Unknown H24 boundary")
    before_delete = branch == "undecided"
    directory = Path(directory)
    source = directory / "main.sqlite"
    sidecar = directory / "main.sqlite-journal"
    main = source.read_bytes()
    require(sidecar.exists() == before_delete, "Unexpected journal presence at capture boundary")
    journal = sidecar.read_bytes() if before_delete else None
    expected_bytes, info = rollback_pages(main, journal) if before_delete else (main, None)
    with tempfile.TemporaryDirectory(prefix="reef-h24-pages-") as temp:
        work = Path(temp).resolve()
        main_only = work / "main-only.sqlite"
        main_only.write_bytes(main)
        main_view = inspect_sqlite(main_only, domain, instance, immutable=True)
        verify_view(main_view, True, domain, instance, claim_sha256, receipt_sha256)
        clone = work / "recover.sqlite"
        clone_journal = work / "recover.sqlite-journal"
        clone.write_bytes(main)
        if before_delete:
            clone_journal.write_bytes(journal)
        recovered = inspect_sqlite(clone, domain, instance, immutable=False)
        verify_view(recovered, not before_delete, domain, instance, claim_sha256, receipt_sha256)
        require(not clone_journal.exists(), "SQLite left a rollback journal on the opened clone")
        immutable_fields = set(main_view["decision"]) - {"status","receipt","stored_receipt_sha256"}
        require(all(main_view["decision"][key] == recovered["decision"][key] for key in immutable_fields),
                "Rollback changed the original reservation descriptor")
        after = clone.read_bytes()
        require(after == expected_bytes, "SQLite playback differs from the journal page reconstruction")
    require(source.read_bytes() == main and sidecar.exists() == before_delete, "Capture changed during verification")
    if before_delete:
        require(sidecar.read_bytes() == journal, "Journal capture changed during verification")
    return {"main_size":len(main), "main_sha256":sha(main), "main_view":main_view, "journal":info,
            "recovered_view":recovered, "playback":{"sqlite_version":sqlite3.sqlite_version,
            "journal_present_before_open":before_delete, "journal_present_after_read":False,
            "main_sha256_after_reopen":sha(after), "manual_rollback_sha256":sha(expected_bytes) if before_delete else None,
            "matches_manual_rollback":True if before_delete else None}}

