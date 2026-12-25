---
name: kubernetes-troubleshoot
description: Triage CrashLoopBackOff, Pending pods, OOMKilled, and ingress issues in a namespace.
triggers: kubernetes, k8s, pod, crashloop, pending, oomkilled, deployment, ingress
---
# Kubernetes Troubleshoot Runbook

1. Namespace snapshot: `<k8s namespace="<ns>" />` (or `default` when unspecified).
2. For a failing pod name, describe events and last state via `<bash>kubectl describe pod <pod> -n <ns></bash>`.
3. CrashLoop / exit codes: pull container logs `<bash>kubectl logs <pod> -n <ns> --previous 2>/dev/null || kubectl logs <pod> -n <ns></bash>`.
4. Pending scheduling: check node resources (`kubectl describe node`) and PVC binding (`kubectl get pvc -n <ns>`).
5. OOMKilled: raise limits/requests or fix leaks — correlate with host `<gpu />` / memory on GPU nodes if applicable.
6. Do not delete production workloads without backup/scale plan; prefer `kubectl rollout undo` for bad deploys.