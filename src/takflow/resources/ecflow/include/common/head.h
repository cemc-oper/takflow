# =============================================================================
# BEGIN include takflow:ecflow/include/common/head.h
# =============================================================================
date || :
set +vx
set -eu
export ECF_PORT="%ECF_PORT%"
export ECF_HOST="%ECF_HOST%"
export ECF_NODE="$ECF_HOST"
export ECF_NAME="%ECF_NAME%"
export ECF_PASS="%ECF_PASS%"
export ECF_TRYNO="%ECF_TRYNO%"
export ECF_JOBOUT="%ECF_JOBOUT%"
if [[ -n ${HOME:-} ]]; then PATH="$PATH:$HOME/bin"; fi

ecf_phase=init
ecf_signal=0
ecf_launching=0
ecf_cleaning=0
ecf_managed=0

ecf_interrupt() {
    ecf_signal=$1
    if (( ecf_cleaning )); then
        echo "received signal $1 during error handling" >&2
        return
    fi
    echo "received signal $1" >&2
    # A signal between fork and recording $! must not strand a running child.
    if (( ! ecf_launching )); then exit $((128 + $1)); fi
}

ecf_error() {
    local rc=$?
    ecf_cleaning=1
    trap - EXIT
    set +ex
    (( rc )) || rc=1
    echo "job failed: phase=$ecf_phase status=$rc" >&2
    if (( ecf_managed )); then
        ecf_cleanup || exit "$rc"
        set -- timeout -k 1 "$ecf_abort_seconds"
    else
        # A second trapped signal can interrupt wait before the child exits.
        until wait; do :; done
        set --
    fi
    if [[ $ecf_phase == running ]]; then
        "$@" ecflow_client --abort=trap ||
            echo "ecFlow abort failed: status=$? task=$ECF_NAME try=$ECF_TRYNO rid=$ECF_RID" >&2
    fi
    date || :
    exit "$rc"
}

trap ecf_error EXIT
for ecf_trap in 1 2 3 4 5 6 7 8 10 12 13 15; do
    trap "ecf_interrupt $ecf_trap" "$ecf_trap"
done
# Only a Slurm job owns the allocation ID and restart count. Legacy
# slsubmit6 jobs have no Orvix variable and keep their Slurm defaults.
ecf_backend="%ORVIX_SCHEDULER:slurm%"
export ECF_RID=$$
if [[ $ecf_backend == slurm ]]; then
    if [[ ${SLURM_JOB_ID:-0} != 0 ]]; then ECF_RID=$SLURM_JOB_ID; fi
    if [[ ${SLURM_RESTART_COUNT:-0} != 0 ]]; then
        echo "refusing Slurm restart for $ECF_NAME try=$ECF_TRYNO rid=$ECF_RID" >&2
        exit 1
    fi
fi
ecflow_client --init="$ECF_RID"
ecf_phase=running
set -x
# =============================================================================
# END include takflow:ecflow/include/common/head.h
# =============================================================================
