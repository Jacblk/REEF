#!/usr/bin/env python3
"""Check publication edits and preserved experiment evidence without writing files."""

import argparse
import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit


SOURCE = "REEF_Design_Documents/Historical_Archive/Publication_Originals/source-manifest.json"
H27 = "REEF_Design_Documents/Topic_Conclusions/D10_H27_Evidence"
INLINE_LINK = re.compile(
    r"\]\(\s*(?:<([^>\n]+)>|((?:\\.|[^()\s]|\([^()\n]*\))+))"
    r"(?:\s+(?:\"[^\"\n]*\"|'[^'\n]*'|\([^()\n]*\)))?\s*\)"
)
REFERENCE_LINK = re.compile(r"^ {0,3}\[[^\]]+\]:\s*(?:<([^>\n]+)>|(\S+))", re.M)
WINDOWS_PATH = re.compile(r"^(?:[A-Za-z]:[/\\]|\\\\)")


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Verification:
    def __init__(self, root):
        self.root = root.resolve()
        self.failures = []
        self.stats = {}
        self.modified_markdown = []
        self.retained_evidence_exceptions = []

    def fail(self, check, path, message, line=None):
        issue = {"check": check, "path": path, "message": message}
        if line is not None:
            issue["line"] = line
        self.failures.append(issue)

    def path(self, relative):
        normalized = PurePosixPath(relative)
        if normalized.is_absolute() or ".." in normalized.parts or "\\" in relative:
            raise ValueError(f"Invalid manifest path: {relative}")
        candidate = (self.root / relative).resolve()
        if not candidate.is_relative_to(self.root):
            raise ValueError(f"Manifest path leaves the repository: {relative}")
        return candidate

    def read(self, relative):
        try:
            return self.path(relative).read_bytes()
        except (OSError, ValueError) as error:
            self.fail("read", relative, str(error))
            return None

    def load(self, relative, schema):
        data = self.read(relative)
        if data is None:
            return None
        try:
            manifest = json.loads(data)
            if manifest.get("schema") != schema:
                raise ValueError(f"Expected schema {schema}")
            return manifest
        except (ValueError, AttributeError) as error:
            self.fail("manifest", relative, str(error))
            return None

    def matches(self, data, record):
        return len(data) == record["bytes"] and digest(data) == record["sha256"]

    def verify_file(self, record, relative=None):
        relative = relative or record["path"]
        data = self.read(relative)
        if data is not None and not self.matches(data, record):
            self.fail("integrity", relative, "Byte count or SHA-256 differs from the manifest")
            return False
        return data is not None

    def source_snapshot(self):
        manifest = self.load(SOURCE, "reef-publication-source-manifest-v1")
        if manifest is None:
            return
        records = manifest["files"]
        paths = [record["path"] for record in records]
        if len(paths) != len(set(paths)):
            self.fail("manifest", SOURCE, "Duplicate original file paths")
        snapshots = {record["path"]: record for record in records if record["markdown_snapshot"]}
        archive_path = str(PurePosixPath(SOURCE).parent / manifest["archive"]["path"])
        self.verify_file(manifest["archive"], archive_path)
        try:
            with zipfile.ZipFile(self.path(archive_path)) as archive:
                members = archive.namelist()
                if len(members) != len(set(members)) or set(members) != set(snapshots):
                    self.fail("snapshot", archive_path, "ZIP members differ from the original Markdown manifest")
                corrupt = archive.testzip()
                if corrupt is not None:
                    self.fail("snapshot", archive_path, f"CRC failure in {corrupt}")
                for relative, record in snapshots.items():
                    if relative not in members:
                        continue
                    if not self.matches(archive.read(relative), record):
                        self.fail("snapshot", relative, "Original Markdown ZIP bytes differ from the manifest")
        except (OSError, ValueError, KeyError, RuntimeError, zipfile.BadZipFile) as error:
            self.fail("snapshot", archive_path, str(error))
        for record in records:
            if record["markdown_snapshot"]:
                current = self.read(record["path"])
                if current is not None and not self.matches(current, record):
                    self.modified_markdown.append(record["path"])
            else:
                self.verify_file(record)
        self.stats["original_files"] = len(records)
        self.stats["original_markdown_snapshots"] = len(snapshots)
        self.stats["original_non_markdown_files"] = len(records) - len(snapshots)

    def h27_evidence(self):
        retained_documents = set()
        archive_path = f"{H27}/archive-manifest.json"
        manifest = self.load(archive_path, "reef-d10-h27-archive-manifest-v2")
        if manifest is not None:
            for record in manifest["files"]:
                if self.verify_file(record) and record["path"].lower().endswith(".md"):
                    retained_documents.add(record["path"])
            for record in manifest["prior_evidence_zips"]:
                relative = record["path"]
                self.verify_file(record)
                try:
                    with zipfile.ZipFile(self.path(relative)) as archive:
                        members = archive.namelist()
                        if len(members) != len(set(members)) or set(members) != set(record["members"]):
                            self.fail("evidence-zip", relative, "ZIP member list differs from the archive manifest")
                        corrupt = archive.testzip()
                        if corrupt is not None:
                            self.fail("evidence-zip", relative, f"CRC failure in {corrupt}")
                        for member, expected in record["members"].items():
                            if member in members and digest(archive.read(member)) != expected:
                                self.fail("evidence-zip", relative, f"SHA-256 mismatch in {member}")
                except (OSError, ValueError, KeyError, RuntimeError, zipfile.BadZipFile) as error:
                    self.fail("evidence-zip", relative, str(error))
            self.stats["h27_archive_files"] = len(manifest["files"])
            self.stats["h27_prior_evidence_zips"] = len(manifest["prior_evidence_zips"])
        run_path = f"{H27}/run-selfrecovery/evidence-manifest.json"
        run_manifest = self.load(run_path, "reef-d10-h27-selfrecovery-evidence-manifest-v1")
        if run_manifest is not None:
            for record in run_manifest["files"]:
                self.verify_file(record, f"{H27}/{record['path']}")
            self.stats["h27_run_files"] = len(run_manifest["files"])
        return retained_documents

    def markdown_links(self, retained_documents):
        documents = [path for path in self.root.rglob("*.md") if ".git" not in path.relative_to(self.root).parts]
        checked = 0
        for document in sorted(documents):
            relative = document.relative_to(self.root).as_posix()
            try:
                content = document.read_text(encoding="utf-8-sig")
            except (OSError, UnicodeError) as error:
                self.fail("markdown", relative, str(error))
                continue
            for pattern in (INLINE_LINK, REFERENCE_LINK):
                for match in pattern.finditer(content):
                    target = unquote(match.group(1) or match.group(2))
                    line = content.count("\n", 0, match.start()) + 1
                    checked += 1
                    local = bool(WINDOWS_PATH.match(target) or target.lower().startswith("file:") or target.startswith("/"))
                    if local:
                        if relative in retained_documents:
                            self.retained_evidence_exceptions.append({"path": relative, "line": line, "target": target})
                        else:
                            self.fail("local-link", relative, f"Machine-local link: {target}", line)
                        continue
                    if not target or target.startswith("#") or urlsplit(target).scheme:
                        continue
                    target_path = target.split("#", 1)[0].split("?", 1)[0]
                    destination = (document.parent / target_path).resolve()
                    if not destination.is_relative_to(self.root):
                        self.fail("link", relative, f"Link leaves the repository: {target}", line)
                    elif not destination.exists():
                        self.fail("link", relative, f"Missing link target: {target}", line)
        self.stats["current_markdown_files"] = len(documents)
        self.stats["markdown_link_targets_checked"] = checked

    def run(self):
        self.source_snapshot()
        retained_documents = self.h27_evidence()
        self.markdown_links(retained_documents)
        return {
            "status": "FAIL" if self.failures else "PASS",
            "checks": self.stats,
            "modified_original_markdown": self.modified_markdown,
            "retained_evidence_exceptions": self.retained_evidence_exceptions,
            "failures": self.failures,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    args = parser.parse_args()
    try:
        report = Verification(args.root).run()
    except (OSError, ValueError, KeyError, TypeError) as error:
        report = {"status": "FAIL", "failures": [{"check": "manifest", "message": str(error)}]}
    print(json.dumps(report, indent=2, ensure_ascii=True))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
