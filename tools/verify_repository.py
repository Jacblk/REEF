#!/usr/bin/env python3
"""Verify the implementation tree without running experiments or historical code.

The default run checks layout, Markdown links, and import direction. It does not
read the design branch. ``--provenance`` hashes pinned design and implementation blobs and runs the
experiment source-layout seal. That seal stays off the default path, so editing
reef or tests does not require rewriting experiments/source-layout.json.
"""

import argparse
import ast
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parent.parent
REGISTRY = "docs/provenance/design-sources.json"
IMPLEMENTATION = "docs/provenance/implementation-sources.json"
MIGRATION = "docs/provenance/migration-map.json"
SOURCE_REPOSITORY = "https://github.com/Jacblk/REEF"
CODE_ROOTS = ("reef", "experiments", "verification", "tests")
DOCUMENT_ROOTS = (*CODE_ROOTS, "docs", "tools")
RETIRED = ("prototypes", "REEF_Design_Documents")
PUBLIC_MODULES = {"capabilities", "members", "memories", "brains", "habitats", "core"}
HEX40 = re.compile(r"[0-9a-f]{40}\Z")
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
INLINE_LINK = re.compile(
    r"\]\(\s*(?:<([^>\n]+)>|((?:\\.|[^()\s]|\([^()\n]*\))+))"
    r"(?:\s+(?:\"[^\"\n]*\"|'[^'\n]*'|\([^()\n]*\)))?\s*\)"
)
REFERENCE_LINK = re.compile(r"^ {0,3}\[[^\]]+\]:\s*(?:<([^>\n]+)>|(\S+))", re.M)
OLD_PATH = re.compile(r"(?:\bprototypes(?:[/\\.]|\Z)|\bREEF_Design_Documents\b)")


def safe_relative(value):
    if type(value) is not str or not value or "\\" in value or ":" in value:
        raise ValueError("Expected a repository-relative POSIX path")
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or str(path) != value:
        raise ValueError("Unsafe or noncanonical repository path")
    return path


def json_object(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate JSON key: " + key)
            result[key] = value
        return result
    return json.loads(raw, object_pairs_hook=unique)


def markdown_targets(content):
    for pattern in (INLINE_LINK, REFERENCE_LINK):
        for match in pattern.finditer(content):
            yield unquote(match.group(1) or match.group(2)), content.count("\n", 0, match.start()) + 1


def markdown_anchors(content):
    anchors = set(re.findall(r"(?:id|name)=[\"']([^\"']+)[\"']", content))
    counts = {}
    fenced = False
    for line in content.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
        match = re.match(r"^ {0,3}#{1,6}\s+(.+?)\s*#*\s*$", line)
        if fenced or not match:
            continue
        heading = re.sub(r"<[^>]*>", "", match.group(1)).lower()
        heading = re.sub(r"[^\w\- ]", "", heading).replace(" ", "-")
        count = counts.get(heading, 0)
        counts[heading] = count + 1
        anchors.add(heading + ("-" + str(count) if count else ""))
    return anchors


class Verification:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.failures = []
        self.stats = {}
        self.sources = {}
        self.implementation_lines = {}
        self._trees = {}
        self._provenance_loaded = False

    def fail(self, check, path, message, line=None):
        item = {"check": check, "path": str(path), "message": message}
        if line is not None:
            item["line"] = line
        self.failures.append(item)

    def git(self, *args):
        result = subprocess.run(["git", "-C", str(self.root), *args], capture_output=True, timeout=30)
        if result.returncode:
            raise ValueError("Required Git source object or reference is unavailable: " + " ".join(args))
        return result.stdout

    def file(self, relative):
        safe_relative(relative)
        path = self.root.joinpath(*PurePosixPath(relative).parts)
        if path.is_symlink() or not path.resolve().is_relative_to(self.root) or not path.is_file():
            raise ValueError("Missing, redirected or non-file repository path: " + relative)
        return path

    def tree(self, commit):
        if not HEX40.fullmatch(commit):
            raise ValueError("Source commit must be a complete lowercase Git SHA")
        if commit not in self._trees:
            self.git("cat-file", "-e", commit + "^{commit}")
            records = {}
            for row in self.git("ls-tree", "-rz", "--full-tree", commit).split(b"\0"):
                if not row:
                    continue
                metadata, name = row.split(b"\t", 1)
                mode, kind, object_id = metadata.decode().split()
                records[name.decode("utf-8")] = (mode, kind, object_id)
            self._trees[commit] = records
        return self._trees[commit]

    def layout(self):
        for name in RETIRED:
            if (self.root / name).exists():
                self.fail("layout", name, "Retired tree must remain on the design baseline, not the implementation tree")
        if (self.root / "tools/verify_publication.py").exists():
            self.fail("layout", "tools/verify_publication.py", "Full archive verification belongs to design")
        required = ("README.md", "PUBLICATION_NOTES.md", "docs/architecture.md", "docs/contracts.md",
                    "docs/development.md", "docs/validation.md", "docs/reliability-timeouts.md",
                    "docs/adr/0006-wait-unknown-and-member-lifetime.md", REGISTRY, MIGRATION, IMPLEMENTATION,
                    "reef/capabilities/__init__.py", "reef/capabilities/contracts.py",
                    "reef/members/__init__.py", "reef/memories/__init__.py", "reef/memories/contracts.py",
                    "reef/brains/__init__.py", "reef/brains/contracts.py",
                    "reef/habitats/__init__.py", "reef/core/__init__.py")
        for name in required:
            try:
                self.file(name)
            except ValueError as error:
                self.fail("layout", name, str(error))
        self.stats["required_files"] = len(required)

    def provenance(self):
        try:
            registry = json_object(self.file(REGISTRY).read_bytes())
            if registry["format"] != "reef-design-sources-v1" or registry["repository"] != SOURCE_REPOSITORY:
                raise ValueError("Unknown source registry format or repository")
            baseline = registry["baseline_commit"]
            self.tree(baseline)
            # A clone may only have the fetched branch. Never silently omit this check.
            design_ref = None
            for candidate in ("refs/heads/design", "refs/remotes/origin/design"):
                try:
                    self.git("show-ref", "--verify", candidate)
                    design_ref = candidate
                    break
                except ValueError:
                    pass
            if design_ref is None:
                raise ValueError("The design preservation branch is unavailable; fetch origin design")
            self.git("merge-base", "--is-ancestor", baseline, design_ref)
            entries = registry["sources"]
            if not isinstance(entries, list) or not entries:
                raise ValueError("A nonempty source registry is required")
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
            self.fail("provenance", REGISTRY, str(error))
            return
        self._provenance_loaded = True
        self.stats["verified_source_blobs"] = self._verify_sources(entries)
        try:
            migration = json_object(self.file(MIGRATION).read_bytes())
            if migration["format"] != "reef-structure-migration-v1" or migration["baseline_commit"] != baseline:
                raise ValueError("Migration and source register disagree on the baseline")
            targets = set()
            for row in migration["files"]:
                old, new = row["source"], row["target"]
                safe_relative(old)
                self.file(new)
                if new in targets:
                    raise ValueError("Duplicate migration destination: " + new)
                targets.add(new)
                source = self.sources.get((baseline, old))
                if source is None or source.get("current_path") != new:
                    raise ValueError("Migration source/destination lacks verified provenance: " + old)
            self.stats["migration_targets"] = len(targets)
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.fail("migration", MIGRATION, str(error))

        try:
            register = json_object(self.file(IMPLEMENTATION).read_bytes())
            entries = register["sources"]
            if (register["format"] != "reef-implementation-sources-v1"
                    or register["repository"] != SOURCE_REPOSITORY or not isinstance(entries, list) or not entries):
                raise ValueError("Invalid implementation source registry")
            self.stats["verified_implementation_blobs"] = self._verify_sources(entries, implementation=True)
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.fail("provenance", IMPLEMENTATION, str(error))

    def _verify_sources(self, entries, *, implementation=False):
        verified = 0
        for record in entries:
            path = record.get("source_path", "<missing>") if isinstance(record, dict) else "<invalid>"
            try:
                safe_relative(path)
                commit, blob = record["source_commit"], record["git_blob"]
                key = (commit, path)
                if key in self.sources:
                    raise ValueError("Duplicate source identity")
                if not HEX40.fullmatch(blob) or not HEX64.fullmatch(record["sha256"]):
                    raise ValueError("Invalid Git blob or SHA-256 digest")
                if type(record["bytes"]) is not int or record["bytes"] < 0:
                    raise ValueError("Invalid source byte count")
                item = self.tree(commit).get(path)
                if item is None or item[:2] not in (("100644", "blob"), ("100755", "blob")) or item[2] != blob:
                    raise ValueError("Source path does not identify the recorded regular Git blob")
                raw = self.git("cat-file", "blob", blob)
                computed_blob = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
                if computed_blob != blob or len(raw) != record["bytes"] or hashlib.sha256(raw).hexdigest() != record["sha256"]:
                    raise ValueError("Source bytes differ from the recorded Git blob, length or SHA-256")
                if implementation:
                    if "current_path" in record:
                        raise ValueError("An implementation citation cannot register a migration")
                    self.implementation_lines[key] = len(raw.splitlines())
                if "current_path" in record:
                    self.file(record["current_path"])
                self.sources[key] = record
                verified += 1
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
                self.fail("provenance", path, str(error))
        return verified

    def source_layout(self):
        """Inventory the recorded source-layout marker in a child process.

        The marker file is left unchanged. Product edits are not required to
        refresh it; callers opt in through ``--provenance``.
        """
        script = "\n".join((
            "import sys",
            "sys.path.insert(0, sys.argv[1])",
            "from experiments.task_lifecycle.task_evidence import source_inventory",
            "print(len(source_inventory(sys.argv[1])))",
        ))
        try:
            result = subprocess.run(
                [sys.executable, "-I", "-B", "-c", script, str(self.root)],
                capture_output=True, timeout=180, cwd=str(self.root))
            if result.returncode:
                detail = (result.stderr or result.stdout).decode("utf-8", "replace").strip()
                valued = [line for line in detail.splitlines() if line.startswith("ValueError:")]
                raise ValueError(valued[-1] if valued else detail[-500:])
            count = int(result.stdout.decode().strip())
            if count < 1:
                raise ValueError("Source layout seal produced an empty inventory")
            self.stats["sealed_source_files"] = count
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            self.fail("source-layout", "experiments/source-layout.json", str(error))

    def markdown_links(self):
        documents = list(self.root.glob("*.md"))
        for name in DOCUMENT_ROOTS:
            documents.extend((self.root / name).rglob("*.md"))
        count = 0
        for document in sorted(set(documents)):
            relative = document.relative_to(self.root).as_posix()
            try:
                text = document.read_text(encoding="utf-8-sig")
                for target, line in markdown_targets(text):
                    count += 1
                    parsed = urlsplit(target)
                    if re.match(r"^[A-Za-z]:[/\\]", target) or target.startswith(("/", "\\\\")) or parsed.scheme == "file":
                        self.fail("link", relative, "Machine-local link: " + target, line)
                        continue
                    prefix = SOURCE_REPOSITORY + "/blob/"
                    if target.startswith(prefix):
                        source = urlsplit(target).path.split("/blob/", 1)[1]
                        commit, separator, path = source.partition("/")
                        if not separator or not HEX40.fullmatch(commit):
                            self.fail("source-link", relative,
                                      "Use a pinned commit, not a moving blob reference: " + target, line)
                        elif self._provenance_loaded and (commit, path) not in self.sources:
                            self.fail("source-link", relative, "Link lacks verified pinned provenance: " + target, line)
                        elif parsed.fragment and (commit, path) in self.implementation_lines:
                            span = re.fullmatch(r"L([1-9][0-9]{0,9})(?:-L([1-9][0-9]{0,9}))?", parsed.fragment)
                            if not span or not (int(span[1]) <= int(span[2] or span[1])
                                                <= self.implementation_lines[commit, path]):
                                self.fail("source-link", relative, "Invalid pinned line range: " + target, line)
                        continue
                    if target.startswith(SOURCE_REPOSITORY + "/tree/"):
                        self.fail("source-link", relative, "Use a pinned file source link, not a moving tree reference", line)
                        continue
                    if parsed.scheme or parsed.netloc:
                        continue
                    destination = (document.parent / parsed.path).resolve() if parsed.path else document
                    if not destination.is_relative_to(self.root) or not destination.is_file():
                        self.fail("link", relative, "Missing or escaping local file: " + target, line)
                    elif destination.suffix.lower() == ".md" and parsed.fragment:
                        if parsed.fragment not in markdown_anchors(destination.read_text(encoding="utf-8-sig")):
                            self.fail("link-anchor", relative, "Missing Markdown heading: " + target, line)
            except (OSError, ValueError, UnicodeError) as error:
                self.fail("markdown", relative, str(error))
        self.stats["markdown_files"] = len(set(documents))
        self.stats["markdown_links"] = count

    def imports(self, path, node):
        parts = list(path.with_suffix("").parts)
        package = parts[:-1]
        if isinstance(node, ast.Import):
            return [alias.name for alias in node.names]
        if not isinstance(node, ast.ImportFrom):
            return []
        if node.level:
            if node.level > len(package):
                return ["<escaping-relative-import>"]
            prefix = package[:len(package) - node.level + 1]
            module = ".".join(prefix + ([node.module] if node.module else []))
        else:
            module = node.module or ""
        return [module, *[module + "." + alias.name for alias in node.names]]

    def architecture(self):
        checked = 0
        for folder in CODE_ROOTS:
            for file in sorted((self.root / folder).rglob("*.py")):
                path = file.relative_to(self.root)
                relative = path.as_posix()
                parts = path.parts
                owner = parts[1] if len(parts) > 1 and parts[1] in PUBLIC_MODULES and folder in ("reef", "tests") else None
                try:
                    tree = ast.parse(file.read_text(encoding="utf-8-sig"), filename=relative)
                    for node in ast.walk(tree):
                        for module in self.imports(path, node):
                            imported = module.split(".")
                            dependency = imported[0]
                            violation = None
                            if dependency in RETIRED or dependency == "<escaping-relative-import>":
                                violation = "Retired or escaping import"
                            elif folder == "reef" and dependency in {"experiments", "verification", "tests"}:
                                violation = "Core must not depend on experiments, auditors or tests"
                            elif (folder == "reef" and owner == "capabilities"
                                  and (dependency not in sys.stdlib_module_names | {"reef"}
                                       or (dependency == "reef" and len(imported) > 1
                                           and imported[1] != "capabilities"))):
                                violation = "Capability kernel may use only its own module and the standard library"
                            elif (folder == "reef" and owner == "members"
                                  and imported[:2] == ["reef", "brains"]):
                                violation = "Member lifecycle must not depend on brain execution"
                            elif (folder == "reef" and owner != "core"
                                  and imported[:2] == ["reef", "core"]):
                                violation = "Lower-level modules must not depend on core orchestration"
                            elif folder == "verification" and dependency in {"reef", "experiments", "tests"}:
                                violation = "Independent auditors must not import runtime business logic or test fixtures"
                            elif (folder == "verification" and dependency not in sys.stdlib_module_names | {"verification"}
                                  and not (file.parent / (dependency + ".py")).is_file()):
                                violation = "Independent auditors may use only the standard library and other auditors"
                            elif folder == "experiments" and dependency in {"verification", "tests"}:
                                violation = "Runtime experiments must not import audit verdict logic or tests"
                            elif imported[:2] == ["reef", "_foundation"] and folder not in ("reef", "tests"):
                                violation = "Foundation is internal to reef"
                            elif dependency == "reef" and len(imported) >= 3 and imported[1] in PUBLIC_MODULES:
                                if imported[2] == "_impl" and owner != imported[1]:
                                    violation = "Use the peer module's public interface, not _impl"
                                elif imported[2].startswith("_") and imported[2] not in {"_impl", "__init__"}:
                                    violation = "Private peer module import"
                            if violation:
                                self.fail("dependency", relative, violation + ": " + module, node.lineno)
                        if folder != "tests" and isinstance(node, ast.Constant) and isinstance(node.value, str) and OLD_PATH.search(node.value):
                            self.fail("runtime-path", relative, "Retired path in active source literal", node.lineno)
                    checked += 1
                except (OSError, SyntaxError, UnicodeError) as error:
                    self.fail("syntax", relative, str(error))
        for folder in ("reef", "experiments", "verification"):
            for file in (self.root / folder).rglob("*"):
                if file.is_file() and (file.suffix in {".sh", ".service"} or file.name == "guest-init"):
                    for number, line in enumerate(file.read_text(encoding="utf-8-sig").splitlines(), 1):
                        if OLD_PATH.search(line):
                            self.fail("runtime-path", file.relative_to(self.root), "Retired path in runtime script", number)
        self.stats["python_files_checked"] = checked

    def run(self, *, provenance=False):
        self.layout()
        if provenance:
            self.provenance()
            self.source_layout()
        self.markdown_links()
        self.architecture()
        # De-duplicate ImportFrom module/attribute observations while preserving order.
        unique = {json.dumps(row, sort_keys=True): row for row in self.failures}
        self.failures = list(unique.values())
        return {"format": "reef-repository-verification-v1", "status": "FAIL" if self.failures else "PASS",
                "checks": self.stats, "failures": self.failures}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--provenance", action="store_true",
                        help="Hash pinned design blobs and seal experiments/source-layout.json. "
                             "Requires the fetched design branch.")
    args = parser.parse_args()
    result = Verification(args.root).run(provenance=args.provenance)
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
