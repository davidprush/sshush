# Publishing SSHush (you run these; nothing was pushed)

The clean export is a separate git repository with one commit, `main`, tag `v0.6.0`, and no remote. Its history contains no personal data.

The project URLs point at `https://github.com/davidprush/sshush` (`pyproject.toml`, `PROJECT_URL` in `src/sshush/__init__.py`, `README.md`).

## Option A: GitHub CLI (zsh)

```zsh
cd sshush-github-export
gh auth status || gh auth login
gh repo create sshush --private --source . --remote origin --description "Keyboard-first TUI for an SSH mesh of Macs you own"
git push -u origin main
git push origin v0.6.0
```

Use `--public` instead of `--private` for a public repository.

## Option B: an empty repository created on github.com (zsh)

```zsh
cd sshush-github-export
GH_USER='davidprush'
git remote add origin "git@github.com:${GH_USER}/sshush.git"
git push -u origin main
git push origin v0.6.0
```

## After pushing

- Open the Actions tab. `.github/workflows/ci.yml` (ubuntu and macos, Python 3.11 to 3.13: ruff, mypy, pytest, package smoke) has not run on GitHub yet, so check the first run.
- Optionally create a release for `v0.6.0` and attach the wheel and sdist from `dist/`.
- Others can then install with `pipx install --python python3.13 "git+https://github.com/davidprush/sshush@v0.6.0"`.
