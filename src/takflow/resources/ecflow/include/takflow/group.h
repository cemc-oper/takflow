# Independent Linux process group for each business invocation.
ecf_parallel=0
ecf_child=

ecf_prepare_group() {
    ecf_birth=
    ecf_launching=1
    ecf_monitor=$-
    set -m
}

ecf_group_identity() {
    # /proc/<pid>/stat can have spaces and closing parentheses in the comm field.
    local stat fields
    IFS= read -r stat 2>/dev/null < "/proc/$ecf_child/stat" || return 1
    read -ra fields <<< "${stat##*) }"
    [[ ${#fields[@]} -ge 20 && ${fields[1]} == "$$" && ${fields[2]} == "$ecf_child" ]] || return 1
    [[ -z $ecf_birth || $ecf_birth == "${fields[19]}" ]] || return 1
    ecf_birth=${fields[19]}
}

ecf_register_group() {
    ecf_child=$1
    ecf_managed=1
    if [[ $ecf_monitor != *m* ]]; then set +m; fi
    # A short-lived child may already have exited. Never signal an unverified group.
    if ! ecf_group_identity && kill -0 "$ecf_child" 2>/dev/null; then
        echo "cannot verify business process group $ecf_child" >&2
        exit 1
    fi
    ecf_launching=0
    if (( ecf_signal )); then exit $((128 + ecf_signal)); fi
}

ecf_group_alive() {
    kill -0 -- "-$ecf_child" 2>/dev/null
}

ecf_signal_group() {
    [[ -n $ecf_birth && $ecf_child -gt 1 && $ecf_child != "$$" ]] || return 1
    # An orphaned group retains its PGID. A new leader must never be signalled.
    if [[ -e /proc/$ecf_child/stat ]] && ! ecf_group_identity; then
        ! ecf_group_alive
        return
    fi
    echo "sending $1 to business process group $ecf_child" >&2
    kill "-$1" -- "-$ecf_child" 2>/dev/null || ! ecf_group_alive
}

ecf_clock() {
    IFS='. ' read -r ecf_now _ < /proc/uptime
}

ecf_stop_group() {
    local tick=0
    [[ -n $ecf_child ]] || return 0
    if ecf_group_alive; then
        ecf_signal_group TERM || return 1
        while ecf_group_alive; do
            ecf_clock && (( ecf_now < ecf_deadline )) || return 1
            case $tick in
                40) ecf_signal_group KILL || return 1 ;;
                60) return 1 ;;
            esac
            sleep 0.1
            (( ++tick ))
        done
    fi
    # Do not block on a process that escaped the group.
    if kill -0 "$ecf_child" 2>/dev/null; then return 1; fi
    wait "$ecf_child" 2>/dev/null || :
    echo "business group stopped and child reaped: $ecf_child" >&2
}

ecf_defer() {
    echo "ecFlow abort deferred: $1 for $ECF_NAME try=$ECF_TRYNO rid=$ECF_RID" >&2
}

ecf_cleanup() {
    # Reserve time for the callback and timeout's final kill grace inside KillWait.
    local ecf_deadline ecf_now ecf_record
    if ! ecf_clock; then
        ecf_defer "clock unavailable"
        return 1
    fi
    ecf_deadline=$((ecf_now + 16))
    if (( ecf_parallel && ecf_signal == 15 )); then
        ecf_mpi_term || echo "cannot forward TERM to Slurm job $ECF_RID" >&2
    fi
    if ! ecf_stop_group; then
        ecf_defer "cannot confirm group exit"
        return 1
    fi
    if (( ecf_parallel )) && [[ $ecf_phase == running ]]; then
        if ! ecf_mpi_wait failure || ! ecf_mpi_current; then
            ecf_defer "cannot confirm MPI exit"
            return 1
        fi
    fi
    if ! ecf_clock || (( ecf_now + 1 >= ecf_deadline )); then
        ecf_defer "deadline reached"
        return 1
    fi
    ecf_abort_seconds=$((ecf_deadline - ecf_now - 1))
    if (( ecf_abort_seconds > 8 )); then ecf_abort_seconds=8; fi
}

ecf_release_group() {
    if ecf_group_alive; then
        echo "business process group $ecf_child outlived its leader" >&2
        exit 1
    fi
    ecf_child=
    # A successful branch may deliberately skip MPI. Never complete over live ranks.
    if (( ecf_parallel )) && ! ecf_mpi_wait success; then
        ecf_phase=unconfirmed
        echo "ecFlow complete deferred: cannot confirm MPI exit for $ECF_NAME try=$ECF_TRYNO rid=$ECF_RID" >&2
        exit 1
    fi
}
