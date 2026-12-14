"""The version string is in two places; they must agree, and a tagged commit must carry its tag."""

import re
import subprocess
from pathlib import Path

import hass_lint

ROOT = Path(__file__).resolve().parent.parent


def test_init_version_matches_pyproject():
    m = re.search(r'^version = "([^"]+)"', (ROOT / "pyproject.toml").read_text(), re.M)
    assert m and hass_lint.__version__ == m.group(1)


def test_a_tagged_commit_carries_its_tag_as_the_version():
    # Run before pushing a tag: with HEAD on tag vX.Y.Z, the version must be X.Y.Z.
    try:
        tags = subprocess.run(
            ["/usr/bin/git", "-C", str(ROOT), "tag", "--points-at", "HEAD", "v*"],
            capture_output=True, text=True, check=True,
        ).stdout.split()
    except (OSError, subprocess.CalledProcessError):
        return  # not a git checkout (an installed copy)
    for tag in tags:
        assert hass_lint.__version__ == tag.removeprefix("v"), f"{tag} but version {hass_lint.__version__}"
