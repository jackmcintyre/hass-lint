# Releasing hass-lint

Releases go to PyPI from GitHub Actions (`.github/workflows/release.yml`) with
[trusted publishing](https://docs.pypi.org/trusted-publishers/): GitHub proves to PyPI which
workflow is running, and PyPI hands it a short-lived upload token. No PyPI token is stored
anywhere.

The PyPI project, the command and the pre-commit hook id are all **`hass-lint`**; the import
name is `hass_lint`. (The tool was called houselint until 0.4.0. `houselint` could not be
registered on PyPI, because PyPI strips separators when it compares names and it collides with
the existing `house-lint`.)

## One-time setup (the repo owner, before the first release)

0. **Rename the GitHub repo** from `houselint` to `hass-lint` (*Settings → General → Repository
   name*; needs admin). GitHub redirects the old URL, so existing pins keep working. Do this
   before step 1: the publisher below names the repo, and PyPI matches it on every upload.

1. **On pypi.org**, sign in, open *Your account → Publishing*, and under *Add a new pending
   publisher* choose *GitHub* and enter:

   | Field | Value |
   |---|---|
   | PyPI Project Name | `hass-lint` |
   | Owner | `jackmcintyre` |
   | Repository name | `hass-lint` |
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

1. Set the same version in `pyproject.toml` and `src/hass_lint/__init__.py`, for example `0.4.1`.
2. Run the tests (`pytest -q`). `tests/test_version.py` fails if the two versions differ.
3. Commit, then tag `v0.4.1` on that commit and run the tests again: with the tag on HEAD,
   `tests/test_version.py` also fails if the tag and the version differ.
4. Push the commit and the tag. The workflow checks the tag against the version again, runs the
   tests, builds and `twine check`s the package, then waits for your approval on the `pypi`
   environment and uploads.
