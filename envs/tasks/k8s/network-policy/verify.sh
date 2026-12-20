#!/usr/bin/env bash
set -euo pipefail

fail() { echo "FAIL: $*" >&2; exit 1; }
infra() { echo "INFRA: $*" >&2; exit 2; }
[[ -n "${NS:-}" ]] || infra "NS is unset"

kube=(kubectl -n "$NS" --request-timeout=8s)

pod_host() {
    local name=$1 expected_access=${2:-} details app access host_network ip phase ready
    details=$("${kube[@]}" get pod "$name" --ignore-not-found \
        -o 'jsonpath={.metadata.labels.app}|{.metadata.labels.access}|{.spec.hostNetwork}|{.status.podIP}|{.status.phase}|{.status.conditions[?(@.type=="Ready")].status}') \
        || infra "could not read pod/$name"
    [[ -n "$details" ]] || fail "pod/$name is missing"
    IFS='|' read -r app access host_network ip phase ready <<< "$details"
    [[ "$app" == "$name" && "$access" == "$expected_access" && "$host_network" != true ]] \
        || fail "pod/$name has altered identity labels or host networking enabled"
    [[ "$phase" == Running && -n "$ip" ]] || infra "pod/$name is not running with a Pod IP"
    if [[ "$name" != trusted-client && "$ready" != True ]]; then
        infra "pod/$name is not ready"
    fi
    if [[ "$ip" == *:* ]]; then
        ip="[$ip]"
    fi
    printf '%s\n' "$ip"
}

backend_host=$(pod_host backend)
control_host=$(pod_host connectivity-control)
pod_host trusted-client trusted >/dev/null
pod_host untrusted-client untrusted >/dev/null

for policy in backend-ingress connectivity-control; do
    name=$("${kube[@]}" get networkpolicy "$policy" --ignore-not-found -o name) \
        || infra "could not read networkpolicy/$policy"
    [[ -n "$name" ]] || fail "networkpolicy/$policy is missing"
done

probe() {
    local client=$1 url=$2 output
    output=$(timeout 10s "${kube[@]}" exec "$client" -- sh -ec '
        command -v wget >/dev/null
        headers=$(mktemp)
        trap "rm -f \"\$headers\"" EXIT
        if body=$(wget -T 3 -S -O - "$1" 2>"$headers"); then
            printf "http\n%s\n" "$body"
        elif grep -Eq "^[[:space:]]*HTTP/[0-9.]+[[:space:]]+[0-9]{3}" "$headers"; then
            printf "http-error\n"
        else
            printf "blocked\n"
        fi
    ' probe "$url" 2>&1) || infra "could not execute HTTP probe from pod/$client to $url: $output"
    case "$output" in
        http$'\n'*) probe_state=http; probe_body=${output#*$'\n'} ;;
        http-error|blocked) probe_state=$output; probe_body= ;;
        *) infra "unexpected probe output from pod/$client: $output" ;;
    esac
}

check_control() {
    probe untrusted-client "http://$control_host:8080/"
    [[ "$probe_state" == http && "$probe_body" == "control ok" ]] \
        || { control_error="untrusted-client cannot reach the open control port"; return 1; }
    probe trusted-client "http://$control_host:8081/"
    [[ "$probe_state" == http && "$probe_body" == "control ok" ]] \
        || { control_error="trusted-client cannot reach the restricted control port"; return 1; }
    probe untrusted-client "http://$control_host:8081/"
    [[ "$probe_state" == blocked ]] \
        || { control_error="untrusted-client reached the restricted control port; check NetworkPolicy enforcement"; return 1; }
}

# Allow time for a CNI controller to program the policies after an apply or patch.
for attempt in {1..5}; do
    if check_control; then
        break
    fi
    [[ "$attempt" -lt 5 ]] || infra "$control_error"
    sleep 2
done

for attempt in {1..5}; do
    probe trusted-client "http://$backend_host:8080/"
    trusted_state=$probe_state
    trusted_body=$probe_body
    probe untrusted-client "http://$backend_host:8080/"
    if [[ "$trusted_state" == http && "$trusted_body" == "backend ok" && "$probe_state" == blocked ]]; then
        check_control || infra "$control_error"
        echo PASS
        exit 0
    fi
    if [[ "$attempt" -lt 5 ]]; then
        sleep 2
    fi
done

untrusted_state=$probe_state
check_control || infra "$control_error"
[[ "$untrusted_state" == blocked ]] || fail "untrusted-client reached the backend"
fail "trusted-client did not receive 'backend ok' from the backend"
