#!/bin/sh
# Remember the running image before a deploy; put it back when the post-deploy smoke test fails.
#   rollback_previous.sh record  <deployment> <container> <namespace>
#   rollback_previous.sh restore <deployment> <container> <namespace>
# The image goes to ./.previous-image-<deployment>. `kubectl rollout undo` is not used because
# some deploys delete and recreate the Deployment, which throws its revision history away.
set -u
action="${1:-}"; deployment="${2:-}"; container="${3:-}"; namespace="${4:-default}"
[ -n "$action" ] && [ -n "$deployment" ] && [ -n "$container" ] || { echo "usage: $0 record|restore <deployment> <container> [namespace]" >&2; exit 2; }
file=".previous-image-$deployment"

case "$action" in
  record)
    rm -f "$file"
    image="$(kubectl get deployment "$deployment" -n "$namespace" -o "jsonpath={.spec.template.spec.containers[?(@.name==\"$container\")].image}" 2>/dev/null || true)"
    if [ -n "$image" ]; then
      printf '%s' "$image" > "$file"
      echo "recorded previous image for $deployment: $image"
    else
      echo "no running $deployment to record (first deploy?)"
    fi
    ;;
  restore)
    if [ ! -s "$file" ]; then
      echo "no previous image recorded for $deployment; cannot roll back" >&2
      exit 1
    fi
    image="$(cat "$file")"
    echo "rolling $deployment back to $image"
    kubectl set image "deployment/$deployment" "$container=$image" -n "$namespace" || exit 1
    kubectl rollout status "deployment/$deployment" -n "$namespace" --timeout=300s || { echo "rollback did not become ready" >&2; exit 1; }
    echo "rollback complete"
    ;;
  *)
    echo "unknown action: $action" >&2; exit 2 ;;
esac
