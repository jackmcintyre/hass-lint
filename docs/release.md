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

Do these in order. Each step depends on the one before it.

0. **Create the new repo empty, then its `pypi` environment.** hass-lint is published from a fresh
   repo, `jackmcintyre/hass-lint`, filled from the scrubbed history. The old private repo is
   archived, not rewritten in place: GitHub keeps old commits reachable by SHA, so a force-push
   would not remove them. Create `jackmcintyre/hass-lint` private, with no README, licence or other
   files. Then, before anything is pushed to it, create the environment: *Settings → Environments →
   New environment*, named `pypi`. If a workflow names an environment that does not exist, GitHub
   creates it with no protection, so it has to exist first.

   The environment cannot have a required reviewer yet. On GitHub Free, Pro and Team plans,
   required reviewers work only in public repos
   ([docs](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments#required-reviewers)).
   **While the repo is private, what stops an upload is the publish job's own guard**
   (`if: ${{ !github.event.repository.private }}` in `release.yml`): in a private repo the job is
   skipped, whatever tag is pushed.

1. **Push the scrubbed history** to the new repo, in one push of `main` and the old tags v0.1.0
   to v0.2.1 (the `--push-to` option of the scrub script). GitHub creates no tag events when more
   than three tags are pushed at once
   ([docs](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#push)),
   so the old tags start no release runs, and the private-repo guard would skip their upload
   anyway.

2. **Add the trusted publisher on pypi.org.** If the `hass-lint` project already exists on PyPI (a
   placeholder upload, say), open the project's *Manage → Publishing* page
   ([docs](https://docs.pypi.org/trusted-publishers/adding-a-publisher/)). Otherwise open *Your
   account → Publishing* and use *Add a new pending publisher*. Either way, choose *GitHub* and enter:

   | Field | Value |
   |---|---|
   | PyPI Project Name | `hass-lint` |
   | Owner | `jackmcintyre` |
   | Repository name | `hass-lint` |
   | Workflow name | `release.yml` |
   | Environment name | `pypi` |

   A pending publisher creates the project on its first upload
   ([docs](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/)).

3. **Make the repo public, then straight away add yourself as the `pypi` environment's required
   reviewer** (*Settings → Environments → pypi → Required reviewers*). From the moment the repo is
   public, the private-repo guard no longer applies, so push no tag until the reviewer is set.
   From then on, every upload waits for your approval.

4. **Make the first release from a fresh tag**, v0.4.1, pushed after step 3. The old tags were
   never releases of the public repo, and a run skipped while the repo was private cannot be re-run
   into a publish. Follow *Each release* below.

## Each release

1. Set the same version in `pyproject.toml` and `src/hass_lint/__init__.py`, for example `0.4.1`.
2. Run the tests
   (`uv run --no-project --python 3.12 --with pyyaml --with pytest --with jinja2==3.1.6 pytest -q`).
   `tests/test_version.py` fails if the two versions differ.
3. Commit, then tag `v0.4.1` on that commit and run the tests again: with the tag on HEAD,
   `tests/test_version.py` also fails if the tag and the version differ.
4. Push the commit and the tag. The workflow checks the tag against the version again, runs the
   tests, builds and `twine check`s the package, then waits for your approval on the `pypi`
   environment and uploads.
