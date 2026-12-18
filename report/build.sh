#!/usr/bin/env sh
set -e
cd "$(dirname "$0")"
docker run --rm -i -v "$PWD":/paper -w /paper texlive/texlive:latest-small sh <<'EOF'
for package in ieeetran pgf booktabs tools cite xcolor helvetic times courier psnfss; do
  tlmgr install "$package" >/dev/null 2>&1 || tlmgr install "$package" >/dev/null 2>&1 || echo "could not install $package"
done
pdflatex -interaction=nonstopmode -halt-on-error main.tex >/dev/null
bibtex main >/dev/null
pdflatex -interaction=nonstopmode -halt-on-error main.tex >/dev/null
pdflatex -interaction=nonstopmode -halt-on-error main.tex >/dev/null
grep -E "Warning|Overfull|Output written" main.log || true
EOF
