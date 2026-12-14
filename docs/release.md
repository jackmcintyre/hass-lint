# Releasing houselint

Releases go to PyPI from GitHub Actions (`.github/workflows/release.yml`) with
[trusted publishing](https://docs.pypi.org/trusted-publishers/): GitHub proves to PyPI which
workflow is running, and PyPI hands it a short-lived upload token. No PyPI token is stored
anywhere.

The PyPI project is **`ha-houselint`**. `houselint` itself cannot be registered: PyPI strips
separators when it compares names, so it collides with the existing `house-lint` project. The
command, the import name and the pre-commit hook id stay `houselint`.

## One-time setup (the repo owner, before the first release)

1. **On pypi.org**, sign in, open *Your account → Publishing*, and under *Add a new pending
   publisher* choose *GitHub* and enter:

   | Field | Value |
   |---|---|
   | PyPI Project Name | `ha-houselint` |
   | Owner | `jackmcintyre` |
   | Repository name | `houselint` |
   | Workflow name | `release.yml` |
   | Environment name | `pypi` |

   A pending publisher creates the project on its first upload
   ([docs](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/)). If PyPI
   refuses the project name at this step, nothing has been published; pick another name, change
   `name` in `pyproject.toml` and the `url` in `release.yml`, and repeat.

2. **On GitHub**, in the repo's *Settings → Environments*, create an environment named `pypi`
   and add yourself as a *Required reviewer*. Every upload then waits for your approval. PyPI
   recommends the environment; the reviewer rule is what makes a release a deliberate act.

3. **Make the repo public.** The publish job does not run while the repo is private, so a tag
   pushed before launch builds and tests but uploads nothing.

## Each release

1. Set the same version in `pyproject.toml` and `src/houselint/__init__.py`, for example `0.3.1`.
2. Run the tests (`pytest -q`). `tests/test_version.py` fails if the two versions differ.
3. Commit, then tag `v0.3.1` on that commit and run the tests again: with the tag on HEAD,
   `tests/test_version.py` also fails if the tag and the version differ.
4. Push the commit and the tag. The workflow checks the tag against the version again, runs the
   tests, builds and `twine check`s the package, then waits for your approval on the `pypi`
   environment and uploads.
