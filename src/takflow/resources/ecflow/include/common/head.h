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
ecf_signals='1 2 3 4 5 6 7 8 10 12 13 15'
ecf_interrupt() {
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

ecflow_client --init="$ECF_RID"
ecf_phase=running
# =============================================================================
# END include takflow:ecflow/include/common/head.h
# =============================================================================
