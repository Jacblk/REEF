"""An isolated host network shared by all fixture profiles, including CLI runs."""

from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from reef.habitats._impl import network


@contextmanager
def isolated_network(parent):
    with (patch.object(network, "host_directory", return_value=Path(parent) / "host-ports"),
          patch.object(network, "_ephemeral_range", return_value=(32768, 60999)),
          patch.object(network, "bound_ports", return_value=set()),
          patch.object(network, "block_bindable", return_value=True),
          patch.object(network, "descriptor_limit", return_value=4096)):
        yield


if __name__ == "__main__":
    import runpy
    import sys

    with isolated_network(Path(sys.argv[2]).parent):
        runpy.run_module("reef.core", run_name="__main__")
