#!/usr/bin/env bash
# Disposable B.5 only: ten unique ten-job batches with one minute cadence.
set -euo pipefail

repo_root=$(git rev-parse --show-toplevel)
fixture="$repo_root/backend/tests/integration/crawler_b5_container_db.py"
preflight="$repo_root/backend/scripts/postgres_ci.py"
test_url=postgresql+asyncpg://levi_gate_1b1_ci:ephemeral_ci_only_password@postgres:5432/levi_gate_1b1_ci

db_action() {
  docker run --rm --network levi-b5-disposable \
    -v "$fixture:/app/crawler_b5_container_db.py:ro" \
    -v "$preflight:/app/scripts/postgres_ci.py:ro" \
    -e PYTHONPATH=/app -e "TEST_DATABASE_URL=$test_url" \
    levi-b5-worker:disposable python /app/crawler_b5_container_db.py "$@"
}

date -u '+campaign_start=%Y-%m-%dT%H:%M:%SZ'
for cycle in {0..9}; do
  date -u "+cycle=$cycle at=%Y-%m-%dT%H:%M:%SZ"
  db_action seed-cycle "$cycle"
  sleep 5
  db_action stats
  docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}} {{.PIDs}}' \
    levi-b5-worker-1 levi-b5-worker-2 levi-b5-worker-3 levi-b5-worker-4
  for worker in levi-b5-worker-1 levi-b5-worker-2 levi-b5-worker-3 levi-b5-worker-4; do
    docker exec "$worker" sh -c 'cat /sys/fs/cgroup/cpu.stat; cat /sys/fs/cgroup/pids.current; ls /proc/1/fd | wc -l' \
      | tr '\n' ' '
    printf ' %s\n' "$worker"
  done
  if [[ "$cycle" -lt 9 ]]; then sleep 55; fi
done
date -u '+campaign_end=%Y-%m-%dT%H:%M:%SZ'
