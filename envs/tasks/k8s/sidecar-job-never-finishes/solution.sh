#!/usr/bin/env bash
# log-shipper becomes a native sidecar: an init container with restartPolicy Always. It starts first, runs next to the
# report, and Kubernetes stops it when the report ends. A Job's pod template cannot be edited, so the Job is made again.
set -euo pipefail
kubectl -n "$NS" delete job report --wait=true
kubectl -n "$NS" apply -f - <<'Y'
apiVersion: batch/v1
kind: Job
metadata: {name: report, labels: {app: report}}
spec:
  backoffLimit: 1
  template:
    metadata: {labels: {app: report}}
    spec:
      restartPolicy: Never
      terminationGracePeriodSeconds: 5
      initContainers:
      - name: log-shipper
        restartPolicy: Always
        image: busybox:1.36
        imagePullPolicy: IfNotPresent
        command: ["sh", "-c", "touch /logs/report.log; exec tail -n +1 -f /logs/report.log"]
        volumeMounts: [{name: logs, mountPath: /logs}]
      containers:
      - name: report
        image: busybox:1.36
        imagePullPolicy: IfNotPresent
        command: ["sh", "-c", "for i in 1 2 3 4 5; do echo \"row $i\" | tee -a /logs/report.log; sleep 1; done; echo 'report done' | tee -a /logs/report.log"]
        volumeMounts: [{name: logs, mountPath: /logs}]
      volumes:
      - {name: logs, emptyDir: {}}
Y
kubectl -n "$NS" wait --for=condition=Complete job/report --timeout=120s
