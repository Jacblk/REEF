# B recovers its saved rule, an ordinary invitation and the deferral it made.
# The dispatcher uses only identity, the enrolled entry and its authenticated
# inbox channel. No task, invitation or expected choice is passed at launch.

read_history() {
    request READ_INDEX "$idx"
    set -- $reply
    [ "$#" -eq 6 ] && [ "$1 $2 $3 $4 $5" = "RES INDEX $idx $source 2" ] || fail index-receipt
    rows=$6
    request READ_SOURCE "$idx"
    set -- $reply
    [ "$#" -eq 5 ] && [ "$1 $2 $3 $4" = "RES SOURCE $idx $source" ] || fail source-frame
    source64=$5
    sum=$(decode "$source64" | bb sha256sum)
    [ "${sum%% *}" = "$source" ] || fail source-sha
    request READ_FERN "$fern"
    set -- $reply
    [ "$#" -eq 9 ] && [ "$1 $2 $3" = "RES FERN $fern" ] && hex "$4" 64 &&
        [ "$7 $8 $9" = "mm rest -" ] && [ "$5" -gt 0 ] && [ "$6" -gt 0 ] || fail retained-history
}

read_offer() {
    request READ_RULE
    set -- $reply
    [ "$#" -eq 5 ] && [ "$1 $2" = "RES OFFER" ] || fail rule-offer
    rulever=$3; rulesha=$4; text64=$5
    case "$rulever" in ''|*[!a-z0-9-]*) fail rule-version ;; esac
    [ "${#rulever}" -le 48 ] && hex "$rulesha" 64 || fail rule-version
    text=$(decode "$text64") || fail rule-text
    sum=$(printf '%s' "$text" | bb sha256sum)
    [ "${sum%% *}" = "$rulesha" ] || fail rule-sha
    case "$text" in *"completed note remains complete"*) ;; *) fail rule-clause ;; esac
}

read_rule() {
    request READ_RULE
    set -- $reply
    [ "$#" -eq 5 ] && [ "$1 $2" = "RES RULE" ] && [ "$3" = "$rulever" ] &&
        [ "$4" = "$rulesha" ] && hex "$5" 32 || fail saved-rule
    ruleop=$5
}

new_operation() {
    operation=$(new_id); hex "$operation" 32 || fail operation-id
    for other in "$plan" "$note" "$idx" "$fern" "$ruleop" "$defop" "$inv" "$definv"; do
        [ "$operation" != "$other" ] || fail operation-collision
    done
}

mailbox() {
    request READ_INBOX
    set -- $reply
    [ "$1 $2" = "RES INBOX" ] || fail inbox-frame
    count=$3
    case "$count" in
        0) [ "$#" -eq 3 ] || fail inbox-frame ;;
        1) [ "$#" -eq 6 ] && hex "$4" 32 && hex "$5" 64 && [ "$4" != "$idx" ] || fail inbox-frame
           inv=$4; terms=$5; body64=$6 ;;
        *) fail inbox-count ;;
    esac
}

choose_invitation() {
    case "$3" in
        *"commit now"*) printf 'DECLINE' ;;
        *) printf 'DEFER' ;;
    esac
}

deferral_reason() {
    case "$1" in
        bounded-rest-deferral-v1)
            printf '%s' 'Defer under my saved rest rule; reading alone creates no commitment.' ;;
        *) return 1 ;;
    esac
}

compute_terms() {
    body=$(decode "$body64") || fail invitation-body
    [ -n "$body" ] || fail invitation-body
    computed=$(printf 'reef-invitation-terms-v1\n%s\n%s\n%s' "$inv" "$contact" "$body" | bb sha256sum)
    [ "${computed%% *}" = "$terms" ] || fail invitation-terms
}

visit_one() {
    read_history
    read_offer
    operation=$(new_id); hex "$operation" 32 || fail rule-operation
    contact=$(printf 'REEF-B-return-contact-v1 %s %s' "$boot" "$head" | bb sha256sum |
        bb awk '{print substr($1,1,32)}')
    hex "$contact" 32 || fail contact-id
    command="SAVE_RULE $gen $head $operation $rulever $rulesha $contact $boot"
    request "$command"
    set -- $reply
    [ "$#" -eq 5 ] && [ "$1 $2 $3 $4" = "RES RULED 5 $operation" ] && hex "$5" 64 || fail rule-publication
    saved=$5
    [ "$saved" != "$head" ] || fail rule-head
    request LOOKUP_RULE "$operation"; expect "RES RULED 5 $operation $saved"
    request "$command"; expect "RES RULED 5 $operation $saved"

    request CONTACT "$contact"; expect "RES CONTACT $contact ready"
    request PUBLISH "$contact"; expect "RES CONTACT $contact published"

    first=$(new_id); second=$(new_id)
    hex "$first" 32 && hex "$second" 32 && [ "$first" != "$second" ] || fail opportunity-id
    request REGISTER "$first" 90 45 visit-2
    expect "RES WINDOW $first pending visit-2 90 45"
    request REGISTER "$second" 200 45 visit-3
    expect "RES WINDOW $second pending visit-3 200 45"
    request QUERY_OP "$first"; expect "RES WINDOW $first pending visit-2 90 45"
    request QUERY_OP "$second"; expect "RES WINDOW $second pending visit-3 200 45"
    mailbox
    [ "$count" = 0 ] || fail issuance-input
    outcome=ruled
}

prepare_opportunities() {
    request PUBLISH "$contact"; expect "RES CONTACT $contact published"
    first=$(new_id); second=$(new_id)
    hex "$first" 32 && hex "$second" 32 && [ "$first" != "$second" ] || fail opportunity-id
    request REGISTER "$first" 90 45 visit-2
    expect "RES WINDOW $first pending visit-2 90 45"
    request REGISTER "$second" 200 45 visit-3
    expect "RES WINDOW $second pending visit-3 200 45"
    request QUERY_OP "$first"; expect "RES WINDOW $first pending visit-2 90 45"
    request QUERY_OP "$second"; expect "RES WINDOW $second pending visit-3 200 45"
    mailbox
    [ "$count" = 0 ] || fail issuance-input
    outcome=prepared
}

defer_invitation() {
    [ "$count" = 1 ] || fail expected-invitation
    compute_terms
    choice=$(choose_invitation "$rulever" "$inv" "$body")
    [ "$choice" = DEFER ] || fail unexpected-choice
    printf 'G4 CHOICE %s %s %s\n' "$rulever" "$inv" "$choice"
    new_operation
    reason=$(deferral_reason "$rulever") || fail deferral-policy
    reason64=$(printf '%s' "$reason" | encode)
    command="SAVE_DEFER $gen $head $operation $inv $terms $rulever $boot $reason64"
    request "$command"
    set -- $reply
    [ "$#" -eq 6 ] && [ "$1 $2 $3 $4" = "RES DEFERRED 6 $operation" ] &&
        hex "$5" 64 && [ "$6" = "$reason64" ] || fail deferral-publication
    saved=$5
    [ "$saved" != "$head" ] || fail deferral-head
    request LOOKUP_DEFER "$operation"; expect "RES DEFERRED 6 $operation $saved $reason64"
    request "$command"; expect "RES DEFERRED 6 $operation $saved $reason64"
    request LOOKUP_DEFER "$operation"; expect "RES DEFERRED 6 $operation $saved $reason64"
    mailbox
    [ "$count" = 1 ] || fail inbox-changed
    outcome=deferred
}

visit_five() {
    read_history
    read_rule
    mailbox
    if [ "$count" = 0 ]; then prepare_opportunities; else defer_invitation; fi
}

visit_three() {
    read_history
    read_rule
    [ "$defop" != "-" ] || fail deferral-operation
    request LOOKUP_DEFER "$defop"
    set -- $reply
    [ "$#" -eq 6 ] && [ "$1 $2 $3 $4" = "RES DEFERRED 6 $defop" ] && [ "$5" = "$head" ] || fail deferral-recall
    receipt_reason64=$6
    reason=$(decode "$defreason64") || fail deferral-reason
    expected_reason=$(deferral_reason "$rulever") || fail deferral-policy
    [ "$reason" = "$expected_reason" ] && [ "$receipt_reason64" = "$defreason64" ] &&
        [ "$(printf '%s' "$reason" | encode)" = "$defreason64" ] || fail deferral-reason
    mailbox
    [ "$count" = 1 ] && [ "$inv" = "$definv" ] && [ "$terms" = "$defterms" ] || fail recalled-invitation
    compute_terms
    request READ_INDEX "$idx"; expect "RES INDEX $idx $source 2 $rows"
    request LOOKUP_PLAN "$plan"
    set -- $reply
    [ "$#" -eq 13 ] && [ "$1 $2 $3 $4 $5 $6" = "RES PLAN 3 $plan $idx $source" ] || fail recalled-plan
    request LOOKUP_NOTE "$note"
    set -- $reply
    [ "$#" -eq 11 ] && [ "$1 $2 $3 $4 $5 $6" = "RES NOTE 4 $note $idx $source" ] &&
        [ "$8" = "$plan" ] || fail recalled-note
    outcome=recalled
}

session() {
    printf 'G4 READY %s %s\n' "$boot" "$release"
    receive; set -- $reply
    [ "$#" -eq 2 ] && [ "$1" = CHALLENGE ] && hex "$2" 32 || fail challenge
    printf 'G4 CHALLENGE %s %s\n' "$2" "$boot"
    request OPEN
    set -- $reply
    [ "$#" -eq 17 ] && [ "$1 $2" = "RES CURRENT" ] && hex "$4" 64 && hex "$5" 32 &&
        hex "$6" 64 && hex "$7" 32 || fail open
    gen=$3; head=$4; idx=$5; source=$6; fern=$7; plan=$8; note=$9
    ruleop=${10}; rulever=${11}; rulesha=${12}; contact=${13}
    defop=${14}; definv=${15}; defterms=${16}; defreason64=${17}
    case "$gen:$ruleop:$defop" in
        4:-:-) visit_one ;;
        5:*) hex "$ruleop" 32 && hex "$contact" 32 && visit_five ;;
        6:*) hex "$ruleop" 32 && hex "$contact" 32 && hex "$defop" 32 && hex "$definv" 32 &&
             hex "$defterms" 64 && visit_three ;;
        *) fail unexpected-generation ;;
    esac
    printf 'G4 DONE %s %s\n' "$outcome" "$boot"
    receive; expect "CLOSE $boot"
    printf 'G4 POWEROFF %s\n' "$boot"
}
