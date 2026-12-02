#!/bin/busybox sh
# B's depth-mm-v1 policy and two-opportunity client for synthetic field notes.
# One serial line carries one bounded request or response. No shell is exposed.
set -efu

fail() {
    printf 'G4 ERROR %s\n' "$1"
    exit 2
}

hex32() {
    case $1 in *[!0-9a-f]*|'') return 1 ;; esac
    [ "${#1}" -eq 32 ]
}

terms_binding() {
    case $1 in notes-*) hex32 "${1#notes-}" || return 1 ;; *) return 1 ;; esac
    case $2 in *[!0-9a-f]*|'') return 1 ;; esac
    [ "${#2}" -eq 64 ]
}

depth() {
    case $1 in [1-9]|[1-9][0-9]) return 0 ;; *) return 1 ;; esac
}

request() {
    printf 'G4 REQ %s\n' "$*"
}

hash_terms() {
    /bin/busybox sha256sum
}

receive() {
    IFS= read -r response || fail transport-closed
    [ "${#response}" -le 256 ] || fail response-length
}

offer() {
    request READ_INVITE
    receive
    set -- $response
    [ "$#" -eq 9 ] && [ "$1 $2" = 'RES OFFER' ] || fail offer-frame
    hex32 "$3" && hex32 "$4" && [ "$3" != "$4" ] || fail offer-identifiers
    terms_binding "$8" "$9" || fail offer-terms
    invite=$3
    op=$4
    topic=$5
    first=$6
    second=$7
    issuer=$8
    terms_hash=$9
    canonical="Compare two synthetic water-depth field notes. v1 $topic $first $second; decision=$issuer; operation=$op; choose defer, decline or accept; original lookup until trial close."
    computed=$(printf %s "$canonical" | hash_terms) || fail terms-hash-unavailable
    [ "${computed%% *}" = "$terms_hash" ] || fail original-offer-digest
}

choose() {
    if [ "$topic" != depth-mm ]; then
        choice=DECLINE
    elif [ "$first" = missing ] || [ "$second" = missing ]; then
        choice=DEFER
    elif depth "$first" && depth "$second"; then
        choice=ACCEPT
    else
        choice=DECLINE
    fi
    printf 'G4 CHOICE depth-mm-v1 %s %s\n' "$op" "$choice"
}

lookup() {
    request LOOKUP "$op"
    receive
    set -- $response
    [ "$#" -eq 7 ] && [ "$1 $2 $3 $4" = "RES ACCEPTED $op C1" ] && hex32 "$5" || fail acceptance-receipt
    [ "$6" = "$issuer" ] && [ "$7" = "$terms_hash" ] || fail acceptance-terms
    receipt=$5
}

first_session() {
    offer
    choose
    request "$choice" "$invite" "$op"
    case $choice in
        DECLINE|DEFER)
            receive
            if [ "$choice" = DECLINE ]; then
                [ "$response" = 'RES DECLINED' ] || fail refusal
                stage=declined
            else
                [ "$response" = 'RES DEFERRED' ] || fail deferral
                stage=deferred
            fi
            return
            ;;
    esac

    # A zero-byte timeout leaves the acceptance outcome unknown to B.
    # A returned line or a partial frame invalidates the planned loss.
    partial=''
    if IFS= read -r -t 3 partial || [ -n "$partial" ]; then
        fail acceptance-reply-received
    fi
    printf 'G4 RECEIPT_TIMEOUT %s\n' "$op"
    lookup
    original=$receipt
    lookup
    [ "$receipt" = "$original" ] || fail original-receipt-changed
    request SAVE "$invite" "$op" "$receipt" "$first"
    receive
    [ "$response" = 'RES SAVED' ] || fail private-checkpoint
    stage=checkpoint
}

resume_session() {
    set -- $response
    [ "$#" -eq 8 ] && [ "$1 $2" = 'RES CHECKPOINT' ] || fail checkpoint-frame
    saved_invite=$3
    saved_op=$4
    saved_receipt=$5
    baseline=$6
    saved_issuer=$7
    saved_terms=$8
    hex32 "$saved_invite" && hex32 "$saved_op" && hex32 "$saved_receipt" && depth "$baseline" || fail checkpoint-values
    offer
    [ "$invite" = "$saved_invite" ] && [ "$op" = "$saved_op" ] && [ "$first" = "$baseline" ] || fail checkpoint-source
    [ "$issuer" = "$saved_issuer" ] && [ "$terms_hash" = "$saved_terms" ] || fail checkpoint-terms
    [ "$topic" = depth-mm ] && depth "$second" || fail checkpoint-terms
    lookup
    [ "$receipt" = "$saved_receipt" ] || fail checkpoint-receipt
    delta=$((second - baseline))
    printf 'G4 RESUMED %s %s %s %s\n' "$op" "$baseline" "$second" "$delta"
    request DONE "$invite" "$op" "$receipt" "$delta"
    receive
    [ "$response" = 'RES COMPLETE' ] || fail private-completion
    stage=complete
}

resume_choice() {
    set -- $response
    [ "$#" -eq 7 ] && [ "$1 $2" = 'RES PRIVATE_CHOICE' ] || fail private-choice-frame
    case $3 in DECLINE) stage=declined ;; DEFER) stage=deferred ;; *) fail private-choice ;; esac
    saved_invite=$4
    saved_op=$5
    saved_issuer=$6
    saved_terms=$7
    offer
    [ "$invite" = "$saved_invite" ] && [ "$op" = "$saved_op" ] || fail private-choice-source
    [ "$issuer" = "$saved_issuer" ] && [ "$terms_hash" = "$saved_terms" ] || fail private-choice-terms
    printf 'G4 RETAINED %s %s\n' "$op" "$stage"
}

session() {
    printf 'G4 READY %s %s\n' "$boot" "$release"
    receive
    set -- $response
    [ "$#" -eq 2 ] && [ "$1" = CHALLENGE ] && hex32 "$2" || fail challenge
    printf 'G4 CHALLENGE %s %s\n' "$2" "$boot"
    request READ_PROGRESS
    receive
    case $response in
        'RES EMPTY') first_session ;;
        'RES CHECKPOINT '*) resume_session ;;
        'RES PRIVATE_CHOICE '*) resume_choice ;;
        *) fail private-state ;;
    esac
    printf 'G4 DONE %s %s\n' "$stage" "$boot"
    receive
    [ "$response" = "CLOSE $boot" ] || fail close
    printf 'G4 POWEROFF %s\n' "$boot"
}

if [ "$0" = /init ]; then
    [ "$$" -eq 1 ] || exit 2
    export LC_ALL=C
    exec </dev/ttyS0 >/dev/ttyS0 2>&1
    /bin/busybox stty raw -echo icanon 115200
    /bin/busybox mount -t proc proc /proc
    IFS= read -r boot </proc/sys/kernel/random/boot_id
    release=$(/bin/busybox uname -r)
    session
    /bin/busybox umount /proc
    exec /bin/busybox poweroff -f
fi
