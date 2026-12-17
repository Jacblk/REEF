"""REEF runtime and non-secret build identity."""

__version__ = "0.2.3-dev.0"


def build_identity():
    """Report only metadata stamped by the builder. Never run Git from a host service."""
    # Preserved guest source bundles only carry the capability runtime.
    # Import the host build stamp when a host actually requests it.
    from ._build import COMMIT, MODIFIED

    return {"version": __version__, "commit": COMMIT, "modified": MODIFIED}
