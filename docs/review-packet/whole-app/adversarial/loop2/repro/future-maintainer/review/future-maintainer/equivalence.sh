#!/bin/sh
# Shows a surviving engine mutant is not equivalent: apply it, regenerate the web fixtures from real engine output,
# count changed values, then restore the source and the fixtures (always, via trap).
# usage: sh review/future-maintainer/equivalence.sh engine/src/weights.rs 'const POWER: f64 = 16.0;' 'const POWER: f64 = 12.0;'
set -eu
cd "$(dirname "$0")/../.."
f=$1; old=$2; new=$3
cp "$f" "$f.orig"
restore() { mv "$f.orig" "$f"; git checkout -- web/src/test/fixtures; }
trap restore EXIT
python3 - "$f" "$old" "$new" <<'PY'
import sys; p, o, n = sys.argv[1:]; s = open(p).read(); assert s.count(o) == 1, o; open(p, "w").write(s.replace(o, n))
PY
(cd engine && SNOW_WRITE_FIXTURES=1 cargo test --locked --test galena write_web_fixtures -q >/dev/null 2>&1)
git diff --numstat -- web/src/test/fixtures
git diff --word-diff=porcelain -U0 -- web/src/test/fixtures/forecast.json | grep -c '^-' || true
