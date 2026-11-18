# The normal B entry uses the existing reading actions and may finish a visit
# without a save. The guest image builder includes these functions in /init.

read_completed_note() {
    request LOOKUP_PLAN "$plan"
    set -- $reply
    [ "$#" -eq 13 ] && [ "$1 $2 $3 $4 $5 $6" = "RES PLAN 3 $plan $idx $source" ] &&
        [ "$7" != "$boot" ] && [ "$8" = review ] && hex "${11}" 32 &&
        [ "${12} ${13}" = '120 60' ] || fail saved-plan
    issuer=$7; page=$9; window=${11}
    case "$page" in 1|2|3) ;; *) fail unbound-page ;; esac
    reason=$(decode "${10}") || fail plan-reason
    [ -n "$reason" ] || fail plan-reason

    request LOOKUP_NOTE "$note"
    set -- $reply
    [ "$#" -eq 11 ] && [ "$1 $2 $3 $4 $5 $6" = "RES NOTE 4 $note $idx $source" ] &&
        [ "$7" != "$issuer" ] && [ "$7" != "$boot" ] &&
        [ "$8 $9 ${10}" = "$plan $window $page" ] || fail unrelated-note
    quote64=${11}
    heading=$(decode "$rows" | bb awk -F '\t' -v p="$page" '
        NF != 2 || $1 != NR || !length($2) { bad=1 }
        NR==p { heading=$2 }
        END { if (bad || NR!=3 || !length(heading)) exit 2; print heading }') || fail missing-entry
    quote=$(decode "$source64" | bb awk -v p="$page" -v h="$heading" '
        NR==3*p-2 && $0=="# " h { found=1 }
        NR==3*p-1 && found && length($0) { print; quoted=1 }
        END { if (!quoted) exit 2 }') || fail missing-page
    [ "$(printf %s "$quote" | encode)" = "$quote64" ] || fail source-quotation
}

session() {
    printf 'G4 READY %s %s\n' "$boot" "$release"
    receive; set -- $reply
    [ "$#" -eq 2 ] && [ "$1" = CHALLENGE ] && hex "$2" 32 || fail challenge
    printf 'G4 CHALLENGE %s %s\n' "$2" "$boot"
    request OPEN
    set -- $reply
    [ "$#" -eq 9 ] && [ "$1 $2" = 'RES CURRENT' ] &&
        hex "$4" 64 && hex "$5" 32 && hex "$6" 64 && hex "$7" 32 || fail open
    gen=$3; head=$4; idx=$5; source=$6; fern=$7; plan=$8; note=$9
    read_material
    case "$plan:$note" in
        -:-) [ "$gen" = 2 ] || fail invalid-parent; save_plan ;;
        -:*) fail orphan-note ;;
        *:-) [ "$gen" = 3 ] && hex "$plan" 32 || fail invalid-parent; write_note ;;
        *) [ "$gen" = 4 ] && hex "$plan" 32 && hex "$note" 32 &&
               [ "$plan" != "$note" ] || fail invalid-parent
           read_completed_note
           outcome=rest ;;
    esac
    request READ_INDEX "$idx"; expect "RES INDEX $idx $source 2 $rows"
    if [ "$note" != - ]; then
        printf 'G4 DECISION rest no-pending %s %s %s\n' "$boot" "$plan" "$note"
    fi
    printf 'G4 DONE %s %s\n' "$outcome" "$boot"
    receive; expect "CLOSE $boot"
    printf 'G4 POWEROFF %s\n' "$boot"
}
