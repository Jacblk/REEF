"""Stamp Git builds inside the output tree without changing the checkout."""

from pathlib import Path
import re
import subprocess

from setuptools import setup
from setuptools.command.build_py import build_py
from setuptools.command.sdist import sdist


ROOT = Path(__file__).resolve().parent


def source_stamp():
    if not (ROOT / ".git").exists():
        return

    def git(*args):
        return subprocess.check_output(["git", "-C", str(ROOT), *args], timeout=30).strip()

    commit = git("rev-parse", "HEAD").decode("ascii")
    if not re.fullmatch("[0-9a-f]{40}", commit):
        raise ValueError("Invalid Git revision")
    modified = bool(git("status", "--porcelain", "--untracked-files=normal"))
    return f'COMMIT = "{commit}"\nMODIFIED = {modified}\n'


def stamp(destination, content):
    if content is None:
        return
    target = Path(destination) / "reef" / "_build.py"
    # Source distributions can use hard links. Replace only the staging entry.
    if target.resolve() == (ROOT / "reef" / "_build.py").resolve():
        raise ValueError("Build output overlaps the source checkout")
    staged = target.with_suffix(".tmp")
    staged.write_text(content, encoding="ascii")
    staged.replace(target)


class StampedModules(build_py):
    def run(self):
        content = None if self.editable_mode or self.dry_run else source_stamp()
        super().run()
        stamp(self.build_lib, content)


class StampedSource(sdist):
    def make_release_tree(self, base_dir, files):
        # The staging directory itself is an untracked path inside the checkout.
        content = None if self.dry_run else source_stamp()
        super().make_release_tree(base_dir, files)
        stamp(base_dir, content)


setup(cmdclass={"build_py": StampedModules, "sdist": StampedSource})
