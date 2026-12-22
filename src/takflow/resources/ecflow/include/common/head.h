# =============================================================================
# BEGIN include takflow:ecflow/include/common/head.h
# =============================================================================
# 初始化 ecFlow 作业，登记运行进程并安排异常回调。
date || :
set +x
set -eu

export ECF_PORT="%ECF_PORT%"
export ECF_HOST="%ECF_HOST%"
export ECF_NODE="$ECF_HOST"
export ECF_NAME="%ECF_NAME%"
export ECF_PASS="%ECF_PASS%"
set -x
export ECF_TRYNO="%ECF_TRYNO%"
export ECF_JOBOUT="%ECF_JOBOUT%"
export ECF_RID="${SLURM_JOB_ID:-$$}"
if [ "$ECF_RID" = 0 ]; then
    ECF_RID=$$
fi
if [ -n "${HOME:-}" ]; then
    PATH="$PATH:$HOME/bin"
fi

# --- 安装异常和信号处理 ---
ecf_phase=init
ecf_managed=0
ecf_launching=0
ecf_pending=0
ecf_term=0
ecf_resume=0
ecf_slurm=0
ecf_signals='1 2 3 4 5 6 7 8 10 12 13 15'
ecf_interrupt() {
    if [ "$1" = 15 ]; then ecf_term=1; fi
    echo "received signal $1" >&2
    # Between fork and recording $!, defer exit until cleanup knows which group to stop.
    if [ "$ecf_launching" = 1 ]; then
        ecf_pending=$1
    else
        exit $((128 + $1))
    fi
}
ecf_error() {
    ecf_rc=$?
    trap - 0
    set +e
    for ecf_signal in $ecf_signals; do
        trap "echo 'received signal $ecf_signal during error handling' >&2" "$ecf_signal"
    done
    trap 'ecf_term=1; echo "received signal 15 during error handling" >&2' 15
    if [ "$ecf_rc" -eq 0 ]; then
        ecf_rc=1
    fi
    echo "job failed: phase=$ecf_phase status=$ecf_rc" >&2
    if [ "$ecf_managed" = 1 ]; then
        if ! ecf_stop_group; then
            echo "ecFlow abort deferred: cannot confirm group exit for $ECF_NAME try=$ECF_TRYNO rid=$ECF_RID" >&2
            exit "$ecf_rc"
        fi
    else
        wait
    fi
    if [ "$ecf_phase" = running ]; then
        if [ "$ecf_managed" = 1 ] && [ "$ecf_slurm" = 1 ] && [ "${ecf_mpi_owner:-}" = "$$" ]; then
            set +x
            if ! ecf_mpi_wait failure || ! ecf_mpi_current; then
                echo "ecFlow abort deferred: cannot confirm MPI exit for $ECF_NAME try=$ECF_TRYNO rid=$ECF_RID" >&2
                exit "$ecf_rc"
            fi
            unset ecf_record
            set -x
            if ! ecf_abort_budget; then
                echo "ecFlow abort deferred: MPI cleanup deadline reached for $ECF_NAME try=$ECF_TRYNO rid=$ECF_RID" >&2
                exit "$ecf_rc"
            fi
        elif [ "$ecf_slurm" = 1 ] && [ "$ecf_term" = 1 ]; then
            # MPI already refreshed the job and its requeue flag after cleanup.
            set +x
            ecf_slurm_record || :
            unset ecf_record
            set -x
        fi
        if [ "$ecf_slurm" = 1 ] && [ "$ecf_term" = 1 ]; then
            if [ "$ecf_requeue" != 0 ]; then
                echo "ecFlow abort deferred: requeue=$ecf_requeue task=$ECF_NAME try=$ECF_TRYNO rid=$ECF_RID" >&2
                exit "$ecf_rc"
            fi
            if [ "$ecf_managed" = 1 ] && ! ecf_abort_budget; then
                echo "ecFlow abort deferred: deadline reached task=$ECF_NAME try=$ECF_TRYNO rid=$ECF_RID" >&2
                exit "$ecf_rc"
            fi
        fi
        set -- ecflow_client --abort=trap
        if [ "$ecf_managed" = 1 ]; then
            set -- timeout -k 1 "$ecf_abort_seconds" "$@"
        fi
        "$@" || echo "ecFlow abort failed: status=$? task=$ECF_NAME try=$ECF_TRYNO rid=$ECF_RID" >&2
    fi
    date || :
    exit "$ecf_rc"
}
trap ecf_error 0
for ecf_signal in $ecf_signals; do
    trap "ecf_interrupt $ecf_signal" "$ecf_signal"
done

if [ "${ecf_slurm_owner:-}" = "$$" ] && [ "${SLURM_JOB_ID:-0}:${SLURM_RESTART_COUNT:-0}" != 0:0 ]; then
    ecf_slurm=1
    set +x
    if ! ecf_slurm_start; then
        echo "cannot verify Slurm restart for $ECF_NAME try=$ECF_TRYNO rid=$ECF_RID" >&2
        exit 1
    fi
    unset ecf_record
    set -x
fi
if [ "$ecf_resume" = 0 ]; then
    ecflow_client --init="$ECF_RID"
fi
ecf_phase=running
# =============================================================================
# END include takflow:ecflow/include/common/head.h
# =============================================================================
