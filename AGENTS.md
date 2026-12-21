# Agent instructions

## Path & Machine Hygiene

No host names, user names, home/drive/cloud-sync paths, mount points, machine IDs or internal run-folder names may appear in any file, commit message, branch name, PR title/body or issue in this repository, on any branch.

**Source hygiene**
- Paths come from environment variables, CLI arguments, or a gitignored local config (`.env`, `.env.local`, `config.local.*`). Commit only `*.example` files with placeholders such as `/path/to/data` or `${DATA_DIR}`.
- Use paths relative to the repository or to a configured base directory. No absolute local paths in code, docs, notebooks, tests or READMEs.
- Describe hardware generically ("a 32-core Linux workstation", "the compute host"), never by host name.
- Raw program output saved as fixtures, examples or logs (solver logs, notebook outputs, tracebacks) must be sanitized first: host names become `compute-host`, user names become `user`, absolute paths become relative paths or `/scratch/...`. Clear or sanitize notebook outputs.
- Commit messages and PR descriptions say what changed, not where it ran.

**Pre-push self-check** (run before every push or PR; matching is case-insensitive):

```bash
git diff --cached | grep -nEi '([A-Za-z]:\\Users\\|/home/[a-z]|/Users/[A-Za-z]|/mnt/|/media/|/workspace/|OneDrive|Dropbox|Google Drive|Host ?name:|@[a-z0-9-]+\.local)'
git log origin/HEAD..HEAD --format=%B | grep -nEi '<same pattern>'
```

Also check the optional private denylist kept outside the repository (`~/.config/leak-denylist.txt`, or `LEAK_DENYLIST_FILE`). Never copy denylist entries into the repository. Any hit must be fixed before pushing; if it is already committed, rebuild the branch as fresh clean commits instead of adding a fixing commit on top, because history keeps the leak.

**Automated checks**
- `python3 .github/scripts/check_path_hygiene.py` runs the same scan in CI (workflow `.github/workflows/path-hygiene.yml`) on every push and pull request, including the private denylist from the `LEAK_DENYLIST` Actions secret when configured.
- Local hooks: `pip install pre-commit && pre-commit install --hook-type pre-commit --hook-type pre-push`.
