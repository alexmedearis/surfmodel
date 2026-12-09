#!/usr/bin/env bash
# Run a job in the cloud now and wait for it:  deploy/run_job.sh prod all
# (calls the Cloud Run API directly: `gcloud run jobs execute --args` sends a field Cloud Run rejects)
set -euo pipefail
cd "$(dirname "$0")/.."
ENV_NAME=${1:?usage: deploy/run_job.sh staging|prod JOB}
JOB=${2:?usage: deploy/run_job.sh staging|prod JOB}
# shellcheck disable=SC1090
source "deploy/$ENV_NAME.env"
URL="https://run.googleapis.com/v2/projects/$PROJECT/locations/$REGION/jobs/surf-nightly:run"
BODY="{\"overrides\":{\"containerOverrides\":[{\"args\":[\"$JOB\"]}]}}"
EXE=$(curl -sf -X POST -H "Authorization: Bearer $(gcloud auth print-access-token)" \
        -H "Content-Type: application/json" "$URL" -d "$BODY" |
      python3 -c "import json,sys; print(json.load(sys.stdin)['metadata']['name'].rsplit('/', 1)[-1])")
echo "started $EXE ($JOB)"
while true; do
  STATE=$(gcloud run jobs executions describe "$EXE" --project="$PROJECT" --region="$REGION" \
          --format='value(status.succeededCount,status.failedCount)')
  read -r OK BAD <<< "$STATE"
  if [ "${OK:-0}" -gt 0 ]; then echo "$EXE succeeded"; exit 0; fi
  if [ "${BAD:-0}" -gt 0 ]; then echo "$EXE failed: gcloud run jobs executions describe $EXE --region=$REGION"; exit 1; fi
  sleep 30
done
