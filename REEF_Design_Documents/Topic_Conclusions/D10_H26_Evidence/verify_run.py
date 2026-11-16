"""Independently validate the completed H26 run and write verification.json."""

import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
RUN = Path(sys.argv[1]).resolve() if len(sys.argv) == 2 else HERE / "run"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    control = json.loads((RUN / "run-control.json").read_bytes())
    results = json.loads((RUN / "results.json").read_bytes())
    host = json.loads((RUN / "host-record.json").read_bytes())
    assert control["completed"] and control["guest_scratch_removed"]
    assert control["guest_results_sha256"] == sha(RUN / "results.json")
    for name, expected in control["source_sha256"].items():
        assert sha(ROOT / name) == expected, name
    assert control["uploaded_source_sha256"] == {
        name: control["source_sha256"][name] for name in control["uploaded_source_sha256"]}
    assert results["totals"] == {"PASS": 66}
    checks = [(case, name, value) for case in results["cases"] for name, value in case["checks"].items()]
    assert len(results["cases"]) == 66 and len(checks) == 184
    assert all(value for _, _, value in checks)
    assert [branch["branch"] for branch in control["branches"]] == ["unsynced", "synced"]
    summary = {"status": "PASS", "run_id": results["run_id"],
               "started_utc": results["started_utc"], "ended_utc": results["ended_utc"],
               "cases": 66, "assertions": 184, "branches": {}}
    for branch in control["branches"]:
        name = branch["branch"]
        source = json.loads((RUN / branch["source_observation_file"]).read_bytes())
        replay = json.loads((RUN / branch["replay_observation_file"]).read_bytes())
        hook = replay["replay_hook"]
        original = branch["guest_after_source_witness_death"]
        reopened = branch["windows_after_second_restart"]
        resolution = branch["guest_at_resolution"]
        final = branch["final_windows"]
        cases = {case["case"]: case for case in results["cases"] if case["branch"] == name}
        assert source["windows_hook"]["point"] == "before-journal-delete"
        assert source["windows_hook"]["response_bytes_written"] == 0
        assert original["reply"] == {"status": "External checkpoint unavailable."}
        assert original["domain_visible"]["domain"]["commitment_count"] == 0
        assert original["domain_visible"]["domain"]["receipts"] == {}
        assert branch["source_exit_code"] == branch["replay_exit_code"] == 1
        assert len(hook["main_writes"]) == 4 and hook["main_writes"][-1]["offset"] == 0
        assert hook["files"]["main"]["sha256"] == hook["expected_rollback_sha256"]
        assert hook["files"]["journal"]["sha256"] == replay["files_sha256"]["main.sqlite-journal"]
        assert hook["native_main_sync_return"] == (None if name == "unsynced" else 0)
        assert len(hook["main_syncs"]) == (0 if name == "unsynced" else 1)
        assert not hook["native_journal_delete_called"] and hook["native_target_delete_count"] == 0
        assert branch["replay_raw_files_while_down"] == replay["files_sha256"]
        assert reopened["decision"]["status"] == "undecided"
        assert reopened["decision"]["stored_receipt_sha256"] is None
        assert reopened["claim_sha256"] == original["claim_sha256"]
        assert branch["audit_on_second_restart"] == []
        assert resolution["recovery_reply"] == {
            "status": "Original acceptance did not commit.", "operation": "accept-I1"}
        assert resolution["recovery_evidence"]["decision"] == "aborted"
        assert resolution["recovery_evidence"]["verified_signed_receipt"] is False
        at_resolution = branch["windows_at_resolution_before_new_writes"]
        assert at_resolution["claim_sha256"] is None
        assert at_resolution["checkpoint"]["anchor"]["pending"] == 0
        assert at_resolution["checkpoint"]["anchor"]["generation"] == 0
        assert final["decision"]["status"] == "aborted" and final["claim_sha256"] is None
        assert final["checkpoint"]["anchor"]["generation"] == 1
        assert final["checkpoint"]["anchor"]["pending"] == 0
        stale = cases["stale-commit-after-abort-refused"]
        assert stale["actual"] == {"result": "conflict", "http_status": 409}
        assert stale["before"] == stale["after"]
        assert stale["rpc_trace"][0]["op"] == "decide_commit" and not stale["rpc_trace"][0]["ok"]
        for prefix in ("h24-images-", "replay-images-"):
            with zipfile.ZipFile(RUN / f"{prefix}{name}.zip") as bundle:
                assert bundle.testzip() is None
                assert set(bundle.namelist()) == {"main.sqlite", "main.sqlite-journal"}
        safety = results["safety"][name]
        assert safety["guest_commitments_after_original"] == 0
        assert safety["recovery_commitment_count"] == safety["final_commitment_count"] == 0
        assert safety["final_receipts"] == {} and safety["final_links"] == [["I1", "I2"]]
        assert safety["final_queue_ids"] == ["I1", "I2", "I9"]
        replacement = {"status": "Replaced.", "invitation": "I1", "terms": "v1",
                       "new_invitation": "I2", "new_terms": "v2"}
        assert safety["replacement_reply"] == replacement
        assert cases["replacement-retry"]["actual"] == replacement
        assert cases["repeat-original-resolution"]["actual"] == resolution["recovery_reply"]
        assert cases["original-acceptance-retry"]["actual"] == resolution["recovery_reply"]
        assert cases["decision-after-recovery"]["actual"]["status"] == "Open as of this check."
        assert resolution["domain_visible"]["domain"]["effects"]["charge"] == 2
        assert resolution["domain_visible"]["domain"]["grant_rows"] == 20
        assert safety["final_effects"] == {"charge": 3, "notification": 0, "wake": 0, "work": 0,
                                          "payment": 0, "data_grant": 0, "retry": 0}
        assert safety["final_grant_rows"] == 30 and safety["final_awake"] == "0"
        summary["branches"][name] = {
            "domain": branch["domain"],
            "source_witness_pid": branch["source_killed_witness"]["pid"],
            "replay_witness_pid": branch["replay_killed_witness"]["pid"],
            "final_witness_pid": branch["restarted_witness"]["pid"],
            "original_guest_writer_pid": original["writer_pid"],
            "original_reply": original["reply"]["status"],
            "guest_rpc_seconds": branch["guest_failed_rpc_seconds"],
            "source_main": source["windows_hook"]["files"]["main"],
            "source_journal": source["windows_hook"]["files"]["journal"],
            "replay_main_sha256": hook["files"]["main"]["sha256"],
            "replay_point": hook["point"], "replay_write_count": 4,
            "last_write_offset": 0, "main_syncs": hook["main_syncs"],
            "journal_present_at_replay_kill": True,
            "reopened_decision": "undecided", "recovery_reply": resolution["recovery_reply"],
            "stale_commit_reply": stale["actual"], "final_commitments": 0, "final_receipts": 0,
            "replacement_reply": replacement, "final_generation": 1,
            "final_links": [["I1", "I2"]], "effects": safety["final_effects"],
            "grant_rows": 30, "awake": "0",
        }
    assert len(host["starts"]) == 4
    started = {row["instance"] for row in host["starts"]}
    for branch in control["branches"]:
        assert branch["replay_killed_witness"]["instance"] not in started
    assert set(host["decisions"]) == set(results["domains"].values())
    assert all(row["status"] == "aborted" and row["receipt"] is None
               for row in host["decisions"].values())
    with sqlite3.connect((RUN / "external-checkpoint.sqlite").as_uri() + "?mode=ro", uri=True) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    assert sha(RUN / "external-checkpoint.sqlite") == control["final_database_sha256"]
    summary["host_audit"] = {"starts": len(host["starts"]), "events": len(host["events"]),
                             "decision_events": len(host["decision_events"]),
                             "decision_statuses": {key: value["status"] for key, value in host["decisions"].items()},
                             "sqlite_integrity": "ok"}
    (RUN / "verification.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
