"""Compare a crash during hot-journal playback with the initial crash image and a complete rollback."""
import sys
import tempfile
from pathlib import Path

H24 = Path(__file__).resolve().parent.parent / "D10_H24_Evidence"
sys.path.insert(0, str(H24))
import page_evidence as pages


def inspect_replay(original_directory, cut_directory, stage, domain, instance, claim_sha256, receipt_sha256):
    assert stage in ("partial", "full")
    original_directory, cut_directory = Path(original_directory), Path(cut_directory)
    original = (original_directory/"main.sqlite").read_bytes()
    at_cut = (cut_directory/"main.sqlite").read_bytes()
    journal = (original_directory/"main.sqlite-journal").read_bytes()
    assert (cut_directory/"main.sqlite-journal").read_bytes() == journal
    restored, info = pages.rollback_pages(original, journal)
    assert len(original) == len(at_cut) == len(restored)
    size = info["page_size"]
    rows, done, pending = [], [], []
    for index in range(0, len(original), size):
        page = index // size + 1
        initial, observed, expected = (image[index:index+size] for image in (original, at_cut, restored))
        assert observed in (initial, expected), f"Page {page} differs from both captured versions"
        if initial == expected:
            continue
        replayed = observed == expected
        (done if replayed else pending).append(page)
        rows.append({"page":page, "restored":replayed, "cut_sha256":pages.sha(observed),
                     "initial_sha256":pages.sha(initial), "preimage_sha256":pages.sha(expected)})
    assert set(done+pending) == set(info["changed_pages"])
    assert done and (bool(pending) == (stage == "partial"))
    with tempfile.TemporaryDirectory(prefix="reef-h25-replay-proof-") as work:
        first = Path(work)/"first.sqlite"
        first.write_bytes(original)
        first_view = pages.inspect_sqlite(first, domain, instance, immutable=True)
        pages.verify_view(first_view, True, domain, instance, claim_sha256, receipt_sha256)
        clone = Path(work)/"recovered.sqlite"
        clone.write_bytes(at_cut)
        sidecar = clone.with_name(clone.name+"-journal")
        sidecar.write_bytes(journal)
        final_view = pages.inspect_sqlite(clone, domain, instance, immutable=False)
        pages.verify_view(final_view, False, domain, instance, claim_sha256, receipt_sha256)
        assert not sidecar.exists() and clone.read_bytes() == restored
    return {"stage":stage, "initial_main_sha256":pages.sha(original), "cut_main_sha256":pages.sha(at_cut),
            "journal_sha256":pages.sha(journal), "journal_size":len(journal), "journal_unchanged":True,
            "journal_records":info["records"], "page_size":size, "initial_size":len(original),
            "original_changed_pages":info["changed_pages"], "restored_pages":done, "remaining_pages":pending,
            "page_evidence":rows, "other_pages_unchanged":True, "initial_main_view":first_view,
            "recovered_view":final_view, "manual_and_sqlite_final_sha256":pages.sha(restored)}

