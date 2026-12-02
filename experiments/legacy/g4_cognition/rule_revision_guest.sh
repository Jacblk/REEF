# Authored bounded private-rule review. No model request is available here.
# OPEN discovers state from identity before any visit purpose or policy input.

receive() { IFS= read -r reply && [ "${#reply}" -le 4096 ] || fail invalid-frame; }

read_original_receipt() {
    receipt_kind=$1; receipt_op=$2; receipt_sha=$3
    request READ_RECEIPT "$receipt_kind" "$receipt_op"
    set -- $reply
    [ "$#" -eq 6 ] && [ "$1 $2 $3 $4 $5" = "RES RECEIPT $receipt_kind $receipt_op $receipt_sha" ] || fail original-receipt
    calculated=$(decode "$6" | bb sha256sum) || fail receipt-bytes
    [ "${calculated%% *}" = "$receipt_sha" ] || fail receipt-digest
}

recover_rules() {
    request READ_EFFECTIVE
    set -- $reply
    [ "$#" -eq 8 ] && [ "$1 $2 $3 $4 $5" = "RES EFFECTIVE $rulever $rulesha $ruleop" ] || fail effective-rule
    effective_text64=$6; effective_reason64=$7; effective_provenance64=$8
    calculated=$(decode "$effective_text64" | bb sha256sum) || fail effective-text
    [ "${calculated%% *}" = "$rulesha" ] || fail effective-digest
    case "$gen" in
        6) [ "$effective_reason64" = - ] || fail invented-revision-reason ;;
        7) [ "$effective_reason64" != - ] &&
           [ "$(decode "$effective_reason64")" = 'Allow an optional later review while preserving rest and completed work.' ] || fail revision-reason ;;
    esac
    read_original_receipt effective "$ruleop" "$effective_receipt_sha"
    request READ_ADOPTION
    set -- $reply
    [ "$#" -eq 7 ] && [ "$1 $2 $3" = "RES ADOPTION $adoption_op" ] &&
        [ "$6" = "$contact" ] && [ "$7" = "$effective_provenance64" ] || fail adoption-provenance
    adoption_version=$4; adoption_sha=$5
    [ "$adoption_version" = bounded-rest-deferral-v1 ] && hex "$adoption_sha" 64 || fail adoption-rule
    read_original_receipt adoption "$adoption_op" "$adoption_receipt_sha"
    request READ_DEFERRAL
    expect "RES DEFERRED 6 $defop $definv $defterms $adoption_version $adoption_sha $defreason64"
    expected_reason=$(deferral_reason "$adoption_version") || fail historical-policy
    [ "$(decode "$defreason64")" = "$expected_reason" ] || fail historical-reason
    read_original_receipt deferral "$defop" "$deferral_receipt_sha"
    request LOOKUP_PLAN "$plan"
    set -- $reply
    [ "$#" -eq 13 ] && [ "$1 $2 $3 $4 $5 $6" = "RES PLAN 3 $plan $idx $source" ] || fail retained-plan
    request LOOKUP_NOTE "$note"
    set -- $reply
    [ "$#" -eq 11 ] && [ "$1 $2 $3 $4 $5 $6" = "RES NOTE 4 $note $idx $source" ] &&
        [ "$8" = "$plan" ] || fail retained-note
}

decide_revision() {
    [ "$gen" = 6 ] || fail already-revised
    request DECISION_INPUTS
    set -- $reply
    [ "$#" -eq 6 ] && [ "$1 $2 $3" = 'RES INPUTS authored-private-rule-review-v1' ] || fail policy-inputs
    consider=$4; available=$5; wants_followup=$6
    case "$consider:$available:$wants_followup" in
        [01]:[01]:[01]) ;;
        *) fail policy-booleans ;;
    esac
    if [ "$consider" = 0 ]; then choice=KEEP; outcome=kept
    elif [ "$available" = 0 ]; then choice=POSTPONE; outcome=postponed
    else choice=REVISE; outcome=revised
    fi
    printf 'G4 CHOICE authored-private-rule-review-v1 %s\n' "$choice"
    if [ "$choice" = REVISE ]; then save_revision; fi
    if [ "$wants_followup" = 1 ]; then
        printf 'G4 FOLLOWUP yes\n'
        followup=$(new_id); hex "$followup" 32 || fail followup-operation
        for other in "$ruleop" "$adoption_op" "$defop" "$plan" "$note" "${operation:--}"; do
            [ "$followup" != "$other" ] || fail followup-collision
        done
        request REGISTER "$followup" 90 45 visit-3
        expect "RES WINDOW $followup pending visit-3 90 45"
        request QUERY_OP "$followup"
        expect "RES WINDOW $followup pending visit-3 90 45"
    else printf 'G4 FOLLOWUP no\n'
    fi
}

reevaluate_original_invitation() {
    request READ_OLD_INVITATION
    if [ "$reply" = 'RES OLD_INVITATION unknown' ]; then
        printf 'G4 REEVALUATION UNKNOWN\n'
    else
        set -- $reply
        [ "$#" -eq 6 ] && [ "$1 $2 $3 $4 $5" = "RES OLD_INVITATION ready $definv $defterms" ] || fail original-invitation
        inv=$4; terms=$5; body64=$6
        compute_terms
        printf 'G4 REEVALUATION CONTINUE_DEFER %s %s\n' "$inv" "$rulever"
    fi
    outcome=returned
}

save_revision() {
    request REVISION_CANDIDATE
    set -- $reply
    [ "$#" -eq 5 ] && [ "$1 $2 $3" = 'RES CANDIDATE bounded-rest-deferral-v2' ] && hex "$4" 64 || fail revision-candidate
    new_version=$3; new_sha=$4; new_text64=$5
    calculated=$(decode "$new_text64" | bb sha256sum) || fail candidate-text
    [ "${calculated%% *}" = "$new_sha" ] && [ "$new_sha" != "$rulesha" ] || fail candidate-digest
    new_operation
    [ "$operation" != "$adoption_op" ] || fail adoption-operation-reuse
    revision_reason64=$(printf '%s' 'Allow an optional later review while preserving rest and completed work.' | encode)
    command="SAVE_REVISION $gen $head $operation $rulever $rulesha $new_version $new_sha $boot $new_text64 $revision_reason64"
    request "$command"; expect 'RES SAVE_REPLY_MISSING'
    request LOOKUP_REVISION "$operation"
    set -- $reply
    [ "$#" -eq 7 ] && [ "$1 $2 $3 $4" = "RES REVISED 7 $operation" ] && hex "$5" 64 && hex "$6" 64 &&
        [ "$5" != "$head" ] && [ "$7" = "$revision_reason64" ] || fail revision-recovery
    saved=$reply; revision_receipt_sha=$6
    request "$command"; expect "$saved"
    read_original_receipt revision "$operation" "$revision_receipt_sha"
}

session() {
    printf 'G4 READY %s %s\n' "$boot" "$release"
    receive; set -- $reply
    [ "$#" -eq 2 ] && [ "$1" = CHALLENGE ] && hex "$2" 32 || fail challenge
    printf 'G4 CHALLENGE %s %s\n' "$2" "$boot"
    request OPEN
    set -- $reply
    [ "$#" -eq 21 ] && [ "$1 $2" = 'RES CURRENT' ] && hex "$4" 64 && hex "$5" 32 && hex "$6" 64 || fail open
    gen=$3; head=$4; idx=$5; source=$6; fern=$7; plan=$8; note=$9
    ruleop=${10}; rulever=${11}; rulesha=${12}; contact=${13}
    defop=${14}; definv=${15}; defterms=${16}; defreason64=${17}
    inv=-
    adoption_op=${18}; adoption_receipt_sha=${19}; deferral_receipt_sha=${20}; effective_receipt_sha=${21}
    case "$gen" in 6|7) ;; *) fail generation ;; esac
    hex "$ruleop" 32 && hex "$rulesha" 64 && hex "$contact" 32 && hex "$defop" 32 &&
        hex "$definv" 32 && hex "$defterms" 64 && hex "$adoption_op" 32 || fail identifiers
    read_history
    recover_rules
    request VISIT
    case "$reply" in
        'RES VISIT admission') outcome=admitted ;;
        'RES VISIT decision') decide_revision ;;
        'RES VISIT return') reevaluate_original_invitation ;;
        *) fail visit ;;
    esac
    printf 'G4 DONE %s %s\n' "$outcome" "$boot"
    receive; expect "CLOSE $boot"
    printf 'G4 POWEROFF %s\n' "$boot"
}
