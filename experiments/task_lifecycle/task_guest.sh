#!/bin/busybox sh
# Legacy byte relay plus a finite guest-local task controller. No model code,
# arbitrary shell command, path, or permission from a payload is interpreted here.
set -efu
bb() { /bin/busybox "$@"; }
fail() { printf 'G4 ERROR %s\n' "$1"; exit 2; }
receive() { IFS= read -r reply && [ "${#reply}" -le 1024 ] || fail invalid-frame; }
hex() { case "$1" in ''|*[!a-f0-9]*) return 1;; esac; [ "${#1}" -eq "$2" ]; }
number() { case "$1" in ''|*[!0-9]*) return 1;; esac; [ "${#1}" -le 5 ]; }

read_payload() {
    payload_kind=$1; payload_corr=$2; payload_length=$3; payload_sha=$4; payload_count=$5
    hex "$payload_corr" 32 && hex "$payload_sha" 64 && number "$payload_length" && number "$payload_count" || fail payload-header
    [ "$payload_length" -gt 0 ] && [ "$payload_length" -le 32768 ] &&
        [ "$payload_count" -gt 0 ] && [ "$payload_count" -le 57 ] || fail payload-budget
    payload_body=; payload_index=0
    while [ "$payload_index" -lt "$payload_count" ]; do
        receive; set -- $reply
        [ "$#" -eq 4 ] && [ "$1 $2 $3" = "DATA $payload_corr $payload_index" ] || fail chunk-order
        [ -n "$4" ] && [ "${#4}" -le 768 ] || fail chunk-size
        case "$4" in *[!A-Za-z0-9+/=]*) fail chunk-encoding ;; esac
        payload_body=$payload_body$4
        [ "${#payload_body}" -le 43692 ] || fail payload-budget
        if [ "$payload_kind" = RPC ]; then printf 'G4 %s\n' "$reply"; fi
        payload_index=$((payload_index + 1))
    done
    receive; [ "$reply" = "END $payload_corr" ] || fail payload-end
    decoded=$(printf '%s' "$payload_body" | bb base64 -d) || fail payload-decode
    [ "${#decoded}" -eq "$payload_length" ] || fail payload-length
    calculated=$(printf '%s' "$decoded" | bb sha256sum) || fail payload-hash
    [ "${calculated%% *}" = "$payload_sha" ] || fail payload-digest
    encoded=$(printf '%s' "$decoded" | bb base64 | bb tr -d '\n') || fail payload-reencode
    [ "$encoded" = "$payload_body" ] || fail payload-canonical
    if [ "$payload_kind" = RPC ]; then printf 'G4 END %s\n' "$payload_corr"; fi
}

getstr() {
    marker="\"$1\":\""
    case $2 in
        *"$marker"*) remainder=${2#*"$marker"}; printf '%s' "${remainder%%\"*}" ;;
        *) return 1 ;;
    esac
}

getnum() {
    marker="\"$1\":"
    case $2 in
        *"$marker"*) remainder=${2#*"$marker"}; printf '%s' "$remainder" | bb sed 's/[,}].*$//' ;;
        *) return 1 ;;
    esac
}

sha() { calculated=$(printf '%s' "$1" | bb sha256sum) || return 1; printf '%s' "${calculated%% *}"; }

rpc() {
    request=$1
    rpc_count=$((rpc_count + 1)); [ "$rpc_count" -le 128 ] || stop request_budget_exhausted
    rpc_corr=$(printf '%032x' "$rpc_count")
    payload_length=${#request}
    payload_sha=$(sha "$request")
    encoded=$(printf '%s' "$request" | bb base64 | bb tr -d '\n') || stop request_encoding_failed
    payload_count=$(((${#encoded} + 767) / 768))
    printf 'G4 REQ %s %s %s %s\n' "$rpc_corr" "$payload_length" "$payload_sha" "$payload_count"
    remaining=$encoded; payload_index=0
    while [ -n "$remaining" ]; do
        chunk=$(printf '%.768s' "$remaining")
        printf 'G4 DATA %s %s %s\n' "$rpc_corr" "$payload_index" "$chunk"
        remaining=${remaining#"$chunk"}
        payload_index=$((payload_index + 1))
    done
    printf 'G4 END %s\n' "$rpc_corr"
    receive; set -- $reply
    if [ "${reconnect_profile:-0}" -eq 1 ]; then
        while [ "${1:-}" = RESUME ]; do
            [ "$#" -eq 2 ] && hex "$2" 32 || fail resume-challenge
            printf 'G4 RESUME %s %s %s %s %s %s awaiting-response\n' \
                "$2" "$boot" "$scope" "$source" "$rpc_corr" "$payload_sha"
            receive; set -- $reply
        done
    fi
    [ "$#" -eq 5 ] && [ "$1 $2" = "RES $rpc_corr" ] || stop response_header
    read_payload "$@"
    printf 'G4 RECEIVED %s %s %s\n' "$payload_corr" "$payload_length" "$payload_sha"
    response=$decoded
}

known() {
    case $response in
        *'"status":"known"}') return 0 ;;
        *) reason=$(getstr reason "$response" 2>/dev/null || printf outcome_unavailable); stop "$reason" ;;
    esac
}

read_task() {
    rpc "{\"capability\":\"memory\",\"command\":{\"action\":\"read\",\"arguments\":{\"task_id\":\"$task_id\"},\"version\":1},\"method\":\"execute\"}"
    known
    task=$response
}

save() {
    save_event=$1; save_data=$2; save_label=$3
    save_operation=$(getstr "op:$save_label" "$task") || stop operation_catalogue_missing
    save_reference="{\"capability\":\"memory\",\"operation_id\":\"$save_operation\",\"principal\":\"B\",\"scope\":\"$scope\",\"version\":1}"
    case $task in
        *"\"operation_id\":\"$save_operation\""*)
            rpc "{\"method\":\"lookup\",\"reference\":$save_reference}"
            known
            case $response in
                *"\"data\":$save_data,\"event\":\"$save_event\""*) ;;
                *) stop original_memory_operation_conflict ;;
            esac
            return 0
            ;;
    esac
    save_arguments="{\"data\":$save_data,\"event\":\"$save_event\",\"expected_version\":$task_version,\"task_id\":\"$task_id\"}"
    save_request="{\"capability\":\"memory\",\"command\":{\"action\":\"transition\",\"arguments\":$save_arguments,\"operation_id\":\"$save_operation\",\"version\":1},\"method\":\"execute\"}"
    rpc "$save_request"
    case $response in *'"status":"unknown"}') rpc "{\"method\":\"lookup\",\"reference\":$save_reference}" ;; esac
    known
    task_version=$((task_version + 1))
    read_task
}

response_result() {
    result_json=${response#*\"result\":}
    result_json=${result_json%,\"status\":*}
}

record_observation() {
    slot=$1; observation=$2
    label=memory:observation:$slot
    original=$(getstr "op:$label" "$task") || stop operation_catalogue_missing
    case $task in
        *"\"operation_id\":\"$original\""*)
            reference="{\"capability\":\"memory\",\"operation_id\":\"$original\",\"principal\":\"B\",\"scope\":\"$scope\",\"version\":1}"
            rpc "{\"method\":\"lookup\",\"reference\":$reference}"
            known
            case $response in *"\"data\":$observation,"*) ;; *) label=memory:reconciled:$slot ;; esac
            ;;
    esac
    save observation "$observation" "$label"
}

effect() {
    slot=$1; capability=$2; action=$3; arguments=$4
    operation=$(getstr "op:$slot" "$task") || stop operation_catalogue_missing
    intent_operation=$(getstr "op:memory:intent:$slot" "$task") || stop operation_catalogue_missing
    reference="{\"capability\":\"$capability\",\"operation_id\":\"$operation\",\"principal\":\"B\",\"scope\":\"$scope\",\"version\":1}"
    request_sha=$(sha "$arguments")
    intent="{\"operation\":$reference,\"request_sha256\":\"$request_sha\",\"slot\":\"$slot\"}"
    had_intent=0
    case $task in *"\"operation_id\":\"$intent_operation\""*) had_intent=1 ;; esac
    save intent "$intent" "memory:intent:$slot"
    if [ "$had_intent" -eq 1 ]; then
        rpc "{\"method\":\"lookup\",\"reference\":$reference}"
    else
        rpc "{\"capability\":\"$capability\",\"command\":{\"action\":\"$action\",\"arguments\":$arguments,\"operation_id\":\"$operation\",\"version\":1},\"method\":\"execute\"}"
    fi
    effect_response=$response; effect_reference=$reference
    status=$(getstr status "$effect_response") || stop outcome_unavailable
    reason=$(getstr reason "$effect_response" 2>/dev/null || printf observed)
    case $effect_response in
        *'"status":"known"}')
            response=$effect_response; response_result
            receipt_sha=$(sha "$result_json")
            observation="{\"reason\":\"$reason\",\"receipt_sha256\":\"$receipt_sha\",\"slot\":\"$slot\",\"status\":\"$status\"}"
            ;;
        *) observation="{\"reason\":\"$reason\",\"slot\":\"$slot\",\"status\":\"$status\"}" ;;
    esac
    record_observation "$slot" "$observation"
    response=$effect_response
}

window() {
    visit=$1; slot=visit-$visit
    arguments="{\"delay_seconds\":5,\"purpose\":\"$slot\",\"width_seconds\":180}"
    effect "$slot" wakeup register "$arguments"
    known
    [ "$(getstr state "$response")" = pending ] || stop original_window_unavailable
    [ "$(getstr operation "$response")" = "$(getstr "op:$slot" "$task")" ] || stop original_window_unavailable
    next_operation=$(getstr "op:$slot" "$task")
}

intake() {
    projection='{"allowed_operations":["compare","sum"],"measurements":[17,29]}'
    [ "$(sha "$projection")" = "$fixture_sha" ] || stop fixture_binding_changed
    case $task in *"\"fixture\":$projection"*) ;; *) stop fixture_binding_changed ;; esac
    arguments="{\"fixture_sha256\":\"$fixture_sha\",\"projection\":$projection,\"rule_sha256\":\"$bound_rule_sha\",\"source_sha256\":\"$source\",\"task_id\":\"$task_id\"}"
    effect cognition cognition submit "$arguments"
    case $response in *'"status":"rejected"}') reason=$(getstr reason "$response"); stop "$reason" ;; esac
    window 2
    checkpoint="{\"reason\":\"Recover original cognition operation.\",\"state\":\"recoverable\",\"visit\":1}"
    save checkpoint "$checkpoint" memory:checkpoint:1
    finish recoverable "$next_operation" -
}

execute_candidate() {
    cognition=$(getstr op:cognition "$task") || stop operation_catalogue_missing
    reference="{\"capability\":\"cognition\",\"operation_id\":\"$cognition\",\"principal\":\"B\",\"scope\":\"$scope\",\"version\":1}"
    rpc "{\"method\":\"lookup\",\"reference\":$reference}"
    known
    case $response in *'"state":"candidate"'*) ;; *) stop original_candidate_unavailable ;; esac
    case $response in
        *'"candidate":"{\"operation\":\"compare\"}"'*) operation=compare; value=-1 ;;
        *'"candidate":"{\"operation\":\"sum\"}"'*) operation=sum; value=46 ;;
        *) stop candidate_rejected ;;
    esac
    candidate="{\"operation\":\"$operation\"}"
    candidate_sha=$(sha "$candidate")
    record="{\"candidate_sha256\":\"$candidate_sha\",\"input_sha256\":\"$fixture_sha\",\"operation\":\"$operation\",\"provenance\":$reference}"
    save candidate "$record" memory:candidate
    result="{\"operation\":\"$operation\",\"value\":$value}"
    result_sha=$(sha "$result")
    record="{\"candidate_sha256\":\"$candidate_sha\",\"operation\":\"$operation\",\"result_sha256\":\"$result_sha\",\"value\":$value}"
    save result "$record" memory:result
    arguments="{\"fixture_sha256\":\"$fixture_sha\",\"result\":$result,\"result_digest\":\"$result_sha\",\"task_id\":\"$task_id\"}"
    effect result messaging send_result "$arguments"
    case $response in *'"status":"unknown"}') rpc "{\"method\":\"lookup\",\"reference\":$effect_reference}" ;; esac
    known
    response_result
    receipt_json=${result_json#*\"receipt\":}; receipt_json=${receipt_json%\}}
    delivery_receipt_sha=$(sha "$receipt_json")
    result_reference="{\"capability\":\"messaging\",\"operation_id\":\"$(getstr op:result "$task")\",\"principal\":\"B\",\"scope\":\"$scope\",\"version\":1}"
    delivery="{\"message\":$result_reference,\"receipt_sha256\":\"$delivery_receipt_sha\",\"result_sha256\":\"$result_sha\"}"
    save delivery "$delivery" memory:delivery
    window 3
    checkpoint="{\"reason\":\"Await identified recipient acknowledgement.\",\"state\":\"waiting\",\"visit\":2}"
    save checkpoint "$checkpoint" memory:checkpoint:2
    finish waiting "$next_operation" -
}

confirm() {
    memory_result=$(getstr op:memory:result "$task") || stop operation_catalogue_missing
    reference="{\"capability\":\"memory\",\"operation_id\":\"$memory_result\",\"principal\":\"B\",\"scope\":\"$scope\",\"version\":1}"
    rpc "{\"method\":\"lookup\",\"reference\":$reference}"
    known
    operation=$(getstr operation "$response") || stop result_delivery_unavailable
    result_sha=$(getstr result_sha256 "$response") || stop result_delivery_unavailable
    case $operation in compare) value=-1 ;; sum) value=46 ;; *) stop result_delivery_unavailable ;; esac
    result="{\"operation\":\"$operation\",\"value\":$value}"
    [ "$(sha "$result")" = "$result_sha" ] || stop result_delivery_unavailable
    message_reference="{\"capability\":\"messaging\",\"operation_id\":\"$(getstr op:result "$task")\",\"principal\":\"B\",\"scope\":\"$scope\",\"version\":1}"
    memory_delivery=$(getstr op:memory:delivery "$task") || stop operation_catalogue_missing
    reference="{\"capability\":\"memory\",\"operation_id\":\"$memory_delivery\",\"principal\":\"B\",\"scope\":\"$scope\",\"version\":1}"
    rpc "{\"method\":\"lookup\",\"reference\":$reference}"
    known
    case $response in *"\"message\":$message_reference,"*"\"result_sha256\":\"$result_sha\""*) ;; *) stop result_delivery_unavailable ;; esac
    rpc '{"capability":"messaging","command":{"action":"inbox","arguments":{"kind":"acknowledgement"},"version":1},"method":"execute"}'
    known
    case $response in *'},{'*) stop acknowledgement_missing_or_conflicting ;; esac
    [ "$(getstr sender "$response")" = A ] || stop acknowledgement_missing_or_conflicting
    [ "$(getstr recipient "$response")" = B ] || stop acknowledgement_missing_or_conflicting
    [ "$(getstr scope "$response")" = "$scope" ] || stop acknowledgement_missing_or_conflicting
    result_operation=$(getstr op:result "$task")
    expected="{\"acknowledged\":true,\"result_digest\":\"$result_sha\",\"result_operation\":\"$result_operation\",\"task_id\":\"$task_id\"}"
    case $response in *"\"payload\":$expected"*) ;; *) stop acknowledgement_missing_or_conflicting ;; esac
    ack_operation=$(getstr operation_id "$response") || stop acknowledgement_missing_or_conflicting
    response_result
    item_json=${result_json#*\"items\":[}; item_json=${item_json%%]*}
    ack_receipt_sha=$(sha "$item_json")
    message_operation="{\"capability\":\"messaging\",\"operation_id\":\"$ack_operation\",\"principal\":\"A\",\"scope\":\"$scope\",\"version\":1}"
    acknowledgement="{\"message_operation\":$message_operation,\"receipt_sha256\":\"$ack_receipt_sha\",\"result_operation\":$message_reference,\"result_sha256\":\"$result_sha\",\"sender\":\"A\",\"task_id\":\"$task_id\"}"
    acknowledgement_sha=$(sha "$acknowledgement")
    save acknowledgement "$acknowledgement" memory:acknowledgement
    completion="{\"acknowledgement_sha256\":\"$acknowledgement_sha\",\"result_sha256\":\"$result_sha\"}"
    save completion "$completion" memory:completion
    finish completed - -
}

finish() {
    state=$1; opportunity=$2; reason=$3
    printf 'G4 DONE %s %s %s %s\n' "$state" "$boot" "$opportunity" "$reason"
    exit 0
}

stop() {
    stop_reason=$1
    if [ "${stopping:-0}" -eq 0 ] && [ -n "${task_id:-}" ] && [ -n "${task:-}" ]; then
        stopping=1
        decision_operation=$(getstr op:memory:decision "$task" 2>/dev/null || true)
        case $task in
            *"\"operation_id\":\"$decision_operation\""*)
                case $task in
                    *'"choice":"perform"'*)
                        waiting_visit=1
                        checkpoint1=$(getstr op:memory:checkpoint:1 "$task")
                        case $task in *"\"operation_id\":\"$checkpoint1\""*) waiting_visit=2 ;; esac
                        checkpoint2=$(getstr op:memory:checkpoint:2 "$task")
                        case $task in *"\"operation_id\":\"$checkpoint2\""*) waiting_visit=3 ;; esac
                        waiting="{\"reason\":\"$stop_reason\",\"state\":\"unknown\"}"
                        save waiting "$waiting" "memory:waiting:$waiting_visit"
                        ;;
                esac
                ;;
        esac
    fi
    finish unknown - "$stop_reason"
}

adopt_opportunity_policy() {
    rpc '{"capability":"opportunities","command":{"action":"read_policy","arguments":{},"version":1},"method":"execute"}'
    known
    policy_sha=$(getstr policy_sha256 "$response") || stop opportunity_policy_missing
    arm_operation=$(getstr arm_operation "$response") || stop opportunity_policy_missing
    hex "$policy_sha" 64 && hex "$arm_operation" 32 || stop opportunity_policy_invalid
    response_result
    policy_json=${result_json#*,\"policy\":}
    policy_json=${policy_json%,\"policy_sha256\":*}
    [ "$(sha "$policy_json")" = "$policy_sha" ] || stop opportunity_policy_digest_changed
    [ "$(getstr format "$policy_json")" = reef-stopped-opportunity-policy-v1 ] || stop opportunity_policy_invalid
    [ "$(getstr scope "$policy_json")" = "$scope" ] || stop opportunity_policy_binding_changed
    [ "$(getstr run_id "$policy_json"):$(getstr reef_boot "$policy_json")" = "$scope" ] || stop opportunity_policy_binding_changed
    [ "$(getstr source_sha256 "$policy_json")" = "$source" ] || stop opportunity_policy_binding_changed
    [ "$(getstr arm_operation "$policy_json")" = "$arm_operation" ] || stop opportunity_policy_binding_changed
    [ "$(getstr sender "$policy_json")" = A ] && [ "$(getstr recipient "$policy_json")" = B ] || stop opportunity_policy_invalid
    [ "$(getstr event_kind "$policy_json")" = opportunity ] && [ "$(getnum maximum_starts "$policy_json")" = 1 ] || stop opportunity_policy_invalid
    case $policy_json in *'"wake_enabled":true,'*|*'"wake_enabled":false,'*) ;; *) stop opportunity_policy_invalid ;; esac
    arm_reference="{\"capability\":\"opportunities\",\"operation_id\":\"$arm_operation\",\"principal\":\"B\",\"scope\":\"$scope\",\"version\":1}"
    rpc "{\"capability\":\"opportunities\",\"command\":{\"action\":\"arm\",\"arguments\":{\"expected_policy_sha256\":\"$policy_sha\"},\"operation_id\":\"$arm_operation\",\"version\":1},\"method\":\"execute\"}"
    case $response in *'"status":"unknown"}') rpc "{\"method\":\"lookup\",\"reference\":$arm_reference}" ;; esac
    known
    response_result
    adoption_receipt=${result_json#*\"receipt\":}
    adoption_receipt=${adoption_receipt%\}}
    [ "$(getstr operation_id "$adoption_receipt")" = "$arm_operation" ] || stop opportunity_adoption_changed
    [ "$(getstr policy_sha256 "$adoption_receipt")" = "$policy_sha" ] || stop opportunity_adoption_changed
    [ "$(getstr guest_boot "$adoption_receipt")" = "$boot" ] || stop opportunity_adoption_changed
    [ "$(getnum uid "$adoption_receipt")" = "$(getnum B "$policy_json")" ] || stop opportunity_adoption_changed
    rpc '{"capability":"opportunities","command":{"action":"read_state","arguments":{},"version":1},"method":"execute"}'
    known
    response_result
    case $result_json in *"\"adopted\":true,\"adoption\":$adoption_receipt,"*) ;; *) stop opportunity_adoption_changed ;; esac
    [ "$(getstr state "$result_json")" = armed ] || stop opportunity_policy_unavailable
    [ "$(getstr policy_sha256 "$result_json")" = "$policy_sha" ] || stop opportunity_adoption_changed
    finish resting - -
}

controller() {
    rpc_count=0; stopping=0
    rpc '{"method":"describe"}'
    case $response in *'"name":"opportunities"'*) adopt_opportunity_policy ;; esac
    for capability in memory rules cognition messaging wakeup; do
        case $response in *"\"name\":\"$capability\""*) ;; *) stop capability_discovery_incomplete ;; esac
    done
    rpc '{"capability":"memory","command":{"action":"discover","arguments":{},"version":1},"method":"execute"}'
    known
    task_id=$(getstr task_id "$response") || stop task_discovery_failed
    task_version=$(getnum version "$response") || stop task_discovery_failed
    read_task
    [ "$(getstr source_sha256 "$task")" = "$source" ] || stop source_binding_changed
    fixture_sha=$(getstr fixture_sha256 "$task") || stop fixture_binding_missing
    request_operation=$(getstr operation_id "$task") || stop request_binding_missing
    bound_generation=$(getnum generation "$task") || stop rule_binding_missing
    bound_head=$(getstr head_sha256 "$task") || stop rule_binding_missing
    bound_version=$(getstr rule_version "$task") || stop rule_binding_missing
    bound_rule_sha=$(getstr rule_sha256 "$task") || stop rule_binding_missing
    rpc '{"capability":"rules","command":{"action":"read","arguments":{},"version":1},"method":"execute"}'
    known
    [ "$(getnum generation "$response")" = "$bound_generation" ] || stop rule_binding_changed
    [ "$(getstr head_sha256 "$response")" = "$bound_head" ] || stop rule_binding_changed
    [ "$(getstr rule_version "$response")" = "$bound_version" ] || stop rule_binding_changed
    [ "$(getstr rule_sha256 "$response")" = "$bound_rule_sha" ] || stop rule_binding_changed
    choice=$(getstr task_choice "$response" 2>/dev/null || true)
    if [ -z "$choice" ] && [ "$bound_version" = bounded-rest-deferral-v2 ]; then choice=perform; fi
    case $choice in perform|defer|decline) ;; *) stop rule_choice_unavailable ;; esac
    rpc '{"capability":"messaging","command":{"action":"inbox","arguments":{"kind":"request"},"version":1},"method":"execute"}'
    known
    case $response in *'},{'*) stop request_unavailable_or_conflicting ;; esac
    [ "$(getstr sender "$response")" = A ] || stop request_unavailable_or_conflicting
    [ "$(getstr recipient "$response")" = B ] || stop request_unavailable_or_conflicting
    [ "$(getstr scope "$response")" = "$scope" ] || stop request_unavailable_or_conflicting
    [ "$(getstr operation_id "$response")" = "$request_operation" ] || stop request_unavailable_or_conflicting
    case $response in
        *"\"payload\":{\"fixture_sha256\":\"$fixture_sha\",\"non_binding\":true,\"task_id\":\"$task_id\"}"*) ;;
        *) stop request_unavailable_or_conflicting ;;
    esac
    rule_ref="{\"generation\":$bound_generation,\"head_sha256\":\"$bound_head\",\"rule_sha256\":\"$bound_rule_sha\",\"rule_version\":\"$bound_version\"}"
    basis="{\"fixture_sha256\":\"$fixture_sha\",\"request_operation\":\"$request_operation\",\"rule_ref\":$rule_ref,\"task_id\":\"$task_id\"}"
    decision="{\"basis\":$basis,\"choice\":\"$choice\",\"reason\":\"Guest bounded rule and non-binding synthetic task.\"}"
    save decision "$decision" memory:decision
    if [ "$choice" = defer ]; then finish deferred - -; fi
    if [ "$choice" = decline ]; then finish declined - -; fi
    completed=$(getstr op:memory:completion "$task")
    case $task in *"\"operation_id\":\"$completed\""*) finish completed - - ;; esac
    checkpoint2=$(getstr op:memory:checkpoint:2 "$task")
    case $task in *"\"operation_id\":\"$checkpoint2\""*) confirm ;; esac
    checkpoint1=$(getstr op:memory:checkpoint:1 "$task")
    case $task in *"\"operation_id\":\"$checkpoint1\""*) execute_candidate ;; esac
    intake
}

session() {
    printf 'G4 READY %s %s\n' "$boot" "$release"
    receive; set -- $reply
    [ "$#" -eq 2 ] && [ "$1" = CHALLENGE ] && hex "$2" 32 || fail challenge
    printf 'G4 CHALLENGE %s %s\n' "$2" "$boot"
    receive; set -- $reply
    reconnect_profile=0
    if [ "$#" -eq 6 ] && [ "$1 $2" = "BIND B" ] && [ "$6" = RECONNECT1 ]; then
        reconnect_profile=1
        set -- "$1" "$2" "$3" "$4" "$5"
    fi
    if [ "$#" -eq 5 ] && [ "$1 $2" = "BIND B" ]; then
        [ "$3" = "$boot" ] && hex "$5" 64 || fail controller-binding
        scope=$4; source=$5
        (controller)
    else
        rpc_count=0
        while :; do
            if [ "$#" -eq 2 ] && [ "$1" = FINISH ]; then
                case "$2" in completed|recoverable|waiting|unknown|deferred|declined) outcome=$2 ;;
                    *) fail finish-state ;; esac
                break
            fi
            [ "$#" -eq 5 ] && [ "$1" = RPC ] || fail request-header
            rpc_count=$((rpc_count + 1)); [ "$rpc_count" -le 128 ] || fail request-budget
            rpc_corr=$2
            printf 'G4 %s\n' "$reply"
            read_payload "$@"
            receive; set -- $reply
            [ "$#" -eq 5 ] && [ "$1 $2" = "RES $rpc_corr" ] || fail response-header
            read_payload "$@"
            printf 'G4 RECEIVED %s %s %s\n' "$payload_corr" "$payload_length" "$payload_sha"
            receive; set -- $reply
        done
        printf 'G4 DONE %s %s\n' "$outcome" "$boot"
    fi
    receive; [ "$reply" = "CLOSE $boot" ] || fail close
    printf 'G4 POWEROFF %s\n' "$boot"
}

if [ "$0" = /init ]; then
    [ "$$" -eq 1 ] || exit 2
    export LC_ALL=C
    exec </dev/ttyS0 >/dev/ttyS0 2>&1
    bb stty raw -echo icanon 115200
    bb mount -t proc proc /proc
    IFS= read -r boot </proc/sys/kernel/random/boot_id
    release=$(bb uname -r)
    session
    bb umount /proc
    exec /bin/busybox poweroff -f
fi
