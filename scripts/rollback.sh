#!/usr/bin/env bash
# One-command rollback on the compose host (Phase 2, 2M).
#
#   ./scripts/rollback.sh <previous-git-sha>
#
# Images are immutable and SHA-tagged, so rollback = redeploy the previous tag for ALL
# services together (django_api + relay + worker + beat + frontend + nginx) — partial
# rollbacks are forbidden because Django and the relay share the voice/TwiML contract.
# Migrations are NOT reversed here: Phase 2 migrations are additive, so old code runs
# safely against the newer schema (irreversible cases → forward-fix per
# docs/operations/ROLLBACK.md). Feature-flag rollback (kill switches) needs no deploy at
# all — see /api/admin/flags.
set -euo pipefail

TAG="${1:?usage: rollback.sh <previous-git-sha>}"
: "${REGISTRY:?REGISTRY required (e.g. ghcr.io/<owner>/ai-calling)}"

cd "$(dirname "$0")/.."
export REGISTRY TAG

docker compose -f docker-compose.yml -f docker-compose.prod.yml pull
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d

sleep 5
curl -fsS http://localhost/api/health/ready
api_sha=$(curl -fsS http://localhost/api/meta | python3 -c 'import sys,json;print(json.load(sys.stdin)["git_sha"])')
relay_sha=$(curl -fsS http://localhost/voice/meta | python3 -c 'import sys,json;print(json.load(sys.stdin)["git_sha"])')
test "$api_sha" = "$TAG" && test "$relay_sha" = "$TAG"
echo "Rolled back to $TAG (api+relay verified)"
