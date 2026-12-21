# =============================================================================
# BEGIN include takflow:ecflow/include/common/slurm_requeue.h
# =============================================================================
# Include immediately before head.h for a serial Orvix/Slurm job using process_group.
ecf_slurm_owner=$$
ecf_slurm_job="%ECF_JOB%"

ecf_slurm_record() {
    # Requeue=true in a template may just inherit the cluster default.
    ecf_requeue=unknown
    ecf_record=$(timeout -k 1 2 scontrol show job "$SLURM_JOB_ID" -o) || return 1
    case " $ecf_record " in
        *" JobId=$SLURM_JOB_ID "*) ;;
        *) return 1 ;;
    esac
    case " $ecf_record " in
        *" Requeue=0 "*) ecf_requeue=0 ;;
        *" Requeue=1 "*) ecf_requeue=1 ;;
        *) return 1 ;;
    esac
}

ecf_same_attempt() {
    # Called with xtrace disabled. Never print the original or queried credential.
    # The caller may have set -a. Keep comparison output confined to this subshell.
    (
        set +a
        ecf_value=$(timeout -k 1 3 ecflow_client --query variable "$ECF_NAME:$1") || exit 1
        [ "$ecf_value" = "$2" ]
    )
}

ecf_slurm_start() {
    case ${SLURM_JOB_ID:-} in ''|0|*[!0-9]*) return 1 ;; esac
    ecf_restart=${SLURM_RESTART_COUNT:-0}
    case $ecf_restart in ''|*[!0-9]*) return 1 ;; esac
    if ! ecf_slurm_record; then
        echo "cannot read Slurm policy for $ECF_NAME rid=$ECF_RID" >&2
        [ "$ecf_restart" = 0 ]
        return
    fi
    case " $ecf_record " in
        *" Restarts=$ecf_restart "*) ;;
        *) return 1 ;;
    esac
    [ "$ecf_restart" != 0 ] || return 0
    case " $ecf_record " in
        *" Command=$ecf_slurm_job.submit "*) ;;
        *) return 1 ;;
    esac
    ecf_state=$(timeout -k 1 3 ecflow_client --query state "$ECF_NAME") || return 1
    ecf_same_attempt ECF_JOB "$ecf_slurm_job" || return 1
    ecf_same_attempt ECF_TRYNO "$ECF_TRYNO" || return 1
    ecf_same_attempt ECF_PASS "$ECF_PASS" || return 1
    case $ecf_state in
        active)
            ecf_same_attempt ECF_RID "$ECF_RID" || return 1
            ecf_resume=1
            echo "resuming active ecFlow attempt $ECF_NAME try=$ECF_TRYNO rid=$ECF_RID restart=$ecf_restart" >&2
            ;;
        submitted)
            # Preemption before the first init can leave an unstarted attempt.
            ecf_same_attempt ECF_RID "" || return 1
            ;;
        *) return 1 ;;
    esac
}
# =============================================================================
# END include takflow:ecflow/include/common/slurm_requeue.h
# =============================================================================
