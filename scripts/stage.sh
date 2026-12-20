#!/usr/bin/env bash
set -euo pipefail
git diff --cached --exit-code --quiet
git diff --exit-code --quiet -- patches/
python3 scripts/archive.py check
git add -- patches/ data/ README.md CONTRIBUTIONS.md
git diff --exit-code --quiet
test -z "$(git ls-files --others --exclude-standard)"
git diff --cached --check -- data/ README.md CONTRIBUTIONS.md
if git diff --cached --quiet; then
    echo "changed=false" >> "${GITHUB_OUTPUT:-/dev/null}"
else
    git diff --cached --stat
    echo "changed=true" >> "${GITHUB_OUTPUT:-/dev/null}"
fi
