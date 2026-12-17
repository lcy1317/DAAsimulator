#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
python -m simulator.compare --tau 120 --asert-half-life 1800 --h-net 100 --h-csp 100 \
  --entry-eq-hash 100 --exit-eq-hash 180 --reentry-eq-hash 130 \
  --cost-multiplier 1.4 --reps 1000 --blocks 100000 --csv -j 20 --grid-size 800 "$@"
