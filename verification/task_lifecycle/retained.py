"""Bounded byte ingestion for task proofs and frozen recovery source trees."""

from hashlib import file_digest, sha256


LIMIT = 64 << 20


def _chunks(path, budget):
    if not 0 <= budget <= LIMIT or path.stat().st_size > budget:
        raise ValueError("Proof exceeds its retained-byte ceiling")
    with path.open("rb") as source:
        while block := source.read(min(budget + 1, 64 << 10)):
            if len(block) > budget:
                raise ValueError("Proof exceeds its retained-byte ceiling")
            budget -= len(block)
            yield block


def read(path, limit=LIMIT):
    """Repeat the bound on later reads, even when file metadata has changed."""
    return b"".join(_chunks(path, limit))


def seal(members, locate):
    """Check exact membership sizes before any body, then hash as bytes arrive."""
    total = 0
    for value in members.values():
        if type(value) is not dict or type(value.get("bytes")) is not int or value["bytes"] < 0:
            raise ValueError("Invalid proof member size")
        total += value["bytes"]
        if total > LIMIT:
            raise ValueError("Proof exceeds its retained-byte ceiling")
    for name, expected in members.items():
        digest, count = sha256(), 0
        for block in _chunks(locate(name), expected["bytes"]):
            digest.update(block)
            count += len(block)
        if expected != {"bytes": count, "sha256": digest.hexdigest()}:
            raise ValueError("Proof member bytes differ from the sealed manifest")


def seal_recovery(members, actual):
    """Budget frozen sources together. Other recovery artifacts have separate formats."""
    if any(path.is_symlink() or path.resolve() != path for path in actual.values()):
        raise ValueError("Redirected recovery proof member")
    sources = {name: item for name, item in members.items() if name.startswith("source/")}
    seal(sources, actual.__getitem__)
    for name, path in actual.items():
        if name in sources:
            continue
        size = path.stat().st_size
        if name == "source-manifest.json" and size > LIMIT:
            raise ValueError("Source inventory exceeds its retained-byte ceiling")
        with path.open("rb") as source:
            digest = file_digest(source, "sha256").hexdigest()
        if members[name] != {"bytes": size, "sha256": digest}:
            raise ValueError("Proof member bytes differ from the sealed manifest")
