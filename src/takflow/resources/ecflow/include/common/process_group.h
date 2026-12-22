# =============================================================================
# BEGIN include takflow:ecflow/include/common/process_group.h
# =============================================================================
# Linux 业务进程组。让父 Shell 可以在 wait 期间响应信号。
ecf_prepare_group() {
    : "${ecf_managed:?requires the TakFlow ecFlow head}"
    ecf_child=
    ecf_birth=
    ecf_pending=0
    ecf_launching=1
    case $- in
        *m*) ecf_monitor=on ;;
        *) ecf_monitor=off; set -m ;;
    esac
}

ecf_group_identity() {
    # /proc/<pid>/stat 的 comm 可以含空格或右括号。只解析最后一个右括号后的数字字段。
    IFS= read -r ecf_stat 2>/dev/null < "/proc/$ecf_child/stat" || return 1
    set -- ${ecf_stat##*\) }
    [ "$#" -ge 20 ] && [ "$2" = "$$" ] && [ "$3" = "$ecf_child" ] || return 1
    [ -z "$ecf_birth" ] || [ "$ecf_birth" = "${20}" ] || return 1
    ecf_birth=${20}
}

ecf_register_group() {
    ecf_child=$1
    ecf_managed=1
    if [ "$ecf_monitor" = off ]; then set +m; fi
    # A short-lived child can already be gone. Never signal an unverified group.
    if ! ecf_group_identity && kill -0 "$ecf_child" 2>/dev/null; then
        echo "cannot verify business process group $ecf_child" >&2
        exit 1
    fi
    ecf_launching=0
    if [ "$ecf_pending" -ne 0 ]; then exit $((128 + ecf_pending)); fi
}

ecf_group_alive() {
    kill -0 -- "-$ecf_child" 2>/dev/null
}

ecf_signal_group() {
    [ -n "$ecf_birth" ] && [ "$ecf_child" -gt 1 ] && [ "$ecf_child" != "$$" ] || return 1
    # An orphaned group retains its PGID. A new leader must never be signalled.
    if [ -e "/proc/$ecf_child/stat" ] && ! ecf_group_identity; then
        ! ecf_group_alive
        return
    fi
    echo "sending $1 to business process group $ecf_child" >&2
    kill "-$1" -- "-$ecf_child" 2>/dev/null || ! ecf_group_alive
}

ecf_clock() {
    IFS='. ' read -r ecf_now ecf_unused < /proc/uptime
}

ecf_stop_group() {
    # Total budget includes the callback and timeout's final kill grace.
    ecf_clock || return 1
    ecf_deadline=$((ecf_now + 16))
    ecf_abort_seconds=8
    [ -n "$ecf_child" ] || return 0
    if [ "${ecf_mpi_owner:-}" = "$$" ] && [ "$ecf_slurm" = 1 ] && [ "$ecf_term" = 1 ]; then
        set +x
        ecf_mpi_term || echo "cannot forward TERM to Slurm job $ECF_RID" >&2
        unset ecf_record
        set -x
    fi
    if ecf_group_alive; then
        ecf_signal_group TERM || return 1
        # Keep room for the abort callback inside Slurm's KillWait.
        ecf_tick=0
        while ecf_group_alive; do
            ecf_clock && [ "$ecf_now" -lt "$ecf_deadline" ] || return 1
            case $ecf_tick in
                40) ecf_signal_group KILL || return 1 ;;
                60) return 1 ;;
            esac
            sleep 0.1
            ecf_tick=$((ecf_tick + 1))
        done
    fi
    # Do not block on a process that escaped the group.
    if kill -0 "$ecf_child" 2>/dev/null; then return 1; fi
    wait "$ecf_child" 2>/dev/null || :
    ecf_abort_budget || return 1
    echo "business group stopped and child reaped: $ecf_child" >&2
}

ecf_abort_budget() {
    ecf_clock || return 1
    ecf_left=$((ecf_deadline - ecf_now - 1))
    [ "$ecf_left" -gt 0 ] || return 1
    if [ "$ecf_left" -lt "$ecf_abort_seconds" ]; then ecf_abort_seconds=$ecf_left; fi
}

ecf_release_group() {
    if ecf_group_alive; then
        echo "business process group $ecf_child outlived its leader" >&2
        exit 1
    fi
    ecf_child=
    if [ "${ecf_mpi_owner:-}" = "$$" ] && [ "$ecf_slurm" = 1 ]; then
        # A successful launcher may be followed by a short Slurm teardown.
        # Some valid branches (e.g. equal grids) never launch MPI at all.
        if ! ecf_mpi_wait success; then
            ecf_phase=unconfirmed
            echo "ecFlow complete deferred: cannot confirm MPI exit for $ECF_NAME try=$ECF_TRYNO rid=$ECF_RID" >&2
            exit 1
        fi
    fi
}
# =============================================================================
# END include takflow:ecflow/include/common/process_group.h
# =============================================================================
