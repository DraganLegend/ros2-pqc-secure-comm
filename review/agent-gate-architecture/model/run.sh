#!/bin/bash
# Checks the design model, then removes the protections one at a time, several at once.
# Usage: run.sh <tla2tools.jar> [work directory] [longest time in the complete run, default 3]
set -u
jar=$(realpath "$1"); here=$(cd "$(dirname "$0")" && pwd); work=${2:-$(mktemp -d)}; full=${3:-3}; mkdir -p "$work"
cp "$here/ApprovalGate.tla" "$work"; cd "$work"
check() {  # name, removed protections, MaxTime, workers
  mkdir -p "$1"; cp ApprovalGate.tla "$1"; cd "$1"
  cat > gate.cfg <<C
SPECIFICATION Spec
CONSTANTS Off = $2
 MaxTime = $3
 MaxTaps = 2
 MaxReqs = 2
 MaxCrashes = 1
 TTL = 1
 L = 1
INVARIANTS Approved Once Fresh NotRevoked Recorded Supervised RevokedStops NoResume HumanFirst
CHECK_DEADLOCK FALSE
C
  java -XX:+UseParallelGC -Xmx2g -cp "$jar" tlc2.TLC -workers "$4" -config gate.cfg ApprovalGate.tla > log.txt 2>/dev/null
  violated=$(grep -oE 'Invariant [A-Za-z]+ is violated' log.txt | head -1)
  [ -z "$violated" ] && { grep -q 'No error has been found' log.txt && violated='no violation' || violated='DID NOT FINISH'; }
  echo "$1 | $violated | $(grep -oE '[0-9,]+ distinct states found' log.txt | tail -1)"
}
export -f check; export jar
printf '%s\n' display bind epoch once ttl revoke_agent revoke_human log_first lease known_goal revoke_stops latch ask_latch clear_first |
  xargs -P 4 -I{} bash -c 'check without_{} "{\"{}\"}" 3 1'
check complete '{}' "$full" 4
