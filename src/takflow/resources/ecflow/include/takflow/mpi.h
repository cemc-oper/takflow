# =============================================================================
# BEGIN include takflow:ecflow/include/takflow/mpi.h
# =============================================================================
# One MPI workload per allocation. Only ever signal this job, never a step ID.
if [[ ${SLURM_JOB_ID:-0} != 0 ]]; then ecf_parallel=1; fi
ecf_slurm_job="%ECF_JOB%"

ecf_mpi_current() {
    [[ ${SLURM_JOB_ID:-} =~ ^[1-9][0-9]*$ && $ECF_RID == "$SLURM_JOB_ID" ]] || return 1
    ecf_record=$(timeout -k 1 2 scontrol show job "$SLURM_JOB_ID" -o) || return 1
    [[ " $ecf_record " == *" JobId=$SLURM_JOB_ID "* &&
       " $ecf_record " == *" Restarts=0 "* &&
       " $ecf_record " != *" JobState=REQUEUED "* &&
       " $ecf_record " == *" Command=$ecf_slurm_job.submit "* ]]
}

ecf_mpi_term() {
    # Slurm may already be cancelling the allocation. Never issue
    # a second cancellation or a job-wide KILL from the callback shell.
    ecf_mpi_current || return 1
    [[ " $ecf_record " == *" JobState=RUNNING "* ]] || return 0
    echo "sending TERM to Slurm job $SLURM_JOB_ID" >&2
    timeout -k 1 2 scancel --signal=TERM "$SLURM_JOB_ID"
}

ecf_mpi_idle() {
    # A local launcher can exit while remote ranks still hold files. Require
    # a live batch and no running work under this allocation.
    local ecf_view ecf_entry ecf_history ecf_batch=0
    ecf_view=$(timeout -k 1 2 squeue --steps --jobs="$SLURM_JOB_ID" --noheader --format="%%i") || return 1
    while read -r ecf_entry; do
        case $ecf_entry in
            "$SLURM_JOB_ID.batch") ecf_batch=1 ;;
            "$SLURM_JOB_ID.extern") ;;
            *) return 1 ;;
        esac
    done <<< "$ecf_view"
    [ "$ecf_batch" = 1 ] || return 1
    # Normal branches may deliberately skip interpolation. On failure require
    # positive evidence of a terminated Slurm-managed launch before retrying.
    [ "$1" = failure ] || return 0
    ecf_history=$(timeout -k 1 2 sacct -nP -j "$SLURM_JOB_ID" -o JobIDRaw,State,End) || return 1
    awk -F '|' -v job="$SLURM_JOB_ID" '
        # Force a string comparison. Numerically, 17.0 equals 17.
        ($1 "") == (job "") { if ($2 == "REQUEUED") exit 1; next }
        $1 == job ".batch" || $1 == job ".extern" { next }
        index($1, job ".") != 1 || substr($1, length(job)+2) !~ /^[0-9]+$/ { exit 1 }
        $2 !~ /^(COMPLETED|FAILED|CANCELLED( by [0-9]+)?|TIMEOUT|OUT_OF_MEMORY|PREEMPTED|NODE_FAIL)$/ { exit 1 }
        $3 !~ /^[0-9-]+T[0-9:]+$/ { exit 1 }
        { ended=1 }
        END { if (!ended) exit 1 }' <<< "$ecf_history"
}

ecf_mpi_wait() {
    if [ "$1" = failure ]; then
        # A nested launcher can give ranks their own process groups. With
        # proctrack/pgid Slurm can report an end while ranks still hold files.
        (
            set -o pipefail
            timeout -k 1 2 scontrol show config | awk '
                $1 == "ProctrackType" { n++; ok = (NF == 3 && $2 == "=" && $3 == "proctrack/cgroup") }
                END { exit !(n == 1 && ok) }'
        ) || { echo "cannot verify Slurm MPI tracking with proctrack/cgroup" >&2; return 1; }
    fi
    local i
    for (( i=0; i<5; i++ )); do
        if [ "$1" = failure ]; then
            ecf_clock && [ $((ecf_deadline - ecf_now)) -gt 5 ] || return 1
        fi
        if ecf_mpi_idle "$1"; then
            echo "Slurm MPI stopped: rid=$ECF_RID restart=0" >&2
            return 0
        fi
        sleep 1
    done
    return 1
}
# =============================================================================
# END include takflow:ecflow/include/takflow/mpi.h
# =============================================================================
