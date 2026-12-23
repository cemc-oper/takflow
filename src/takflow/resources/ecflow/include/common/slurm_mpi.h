# =============================================================================
# BEGIN include takflow:ecflow/include/common/slurm_mpi.h
# =============================================================================
# One MPI workload per allocation. Only ever signal this job, never a step ID.
ecf_mpi_owner=$$
ecf_slurm_job="%ECF_JOB%"

ecf_mpi_current() {
    case $SLURM_JOB_ID in ''|0|*[!0-9]*) return 1 ;; esac
    [ "$SLURM_JOB_ID" = "$ECF_RID" ] || return 1
    ecf_record=$(timeout -k 1 2 scontrol show job "$SLURM_JOB_ID" -o) || return 1
    case " $ecf_record " in *" JobId=$SLURM_JOB_ID "*) ;; *) return 1 ;; esac
    case " $ecf_record " in *" Restarts=0 "*) ;; *) return 1 ;; esac
    case " $ecf_record " in *" JobState=REQUEUED "*) return 1 ;; esac
    case " $ecf_record " in *" Command=$ecf_slurm_job.submit "*) ;; *) return 1 ;; esac
}

ecf_mpi_term() {
    # Slurm may already be cancelling the allocation. Never issue
    # a second cancellation or a job-wide KILL from the callback shell.
    ecf_mpi_current || return 1
    case " $ecf_record " in *" JobState=RUNNING "*) ;; *) return 0 ;; esac
    echo "sending TERM to Slurm job $SLURM_JOB_ID" >&2
    timeout -k 1 2 scancel --signal=TERM "$SLURM_JOB_ID"
}

ecf_mpi_idle() {
    # A local launcher can exit while remote ranks still hold files. Require
    # a live batch and no running work under this allocation.
    ecf_view=$(timeout -k 1 2 squeue --steps --jobs="$SLURM_JOB_ID" --noheader --format="%%i") || return 1
    ecf_batch=0
    while read -r ecf_entry; do
        case $ecf_entry in
            "$SLURM_JOB_ID.batch") ecf_batch=1 ;;
            "$SLURM_JOB_ID.extern") ;;
            *) return 1 ;;
        esac
    done <<ECF_VIEW
$ecf_view
ECF_VIEW
    [ "$ecf_batch" = 1 ] || return 1
    # Normal branches may deliberately skip interpolation. On failure require
    # positive evidence of a terminated Slurm-managed launch before retrying.
    [ "$1" = failure ] || return 0
    ecf_history=$(timeout -k 1 2 sacct -nP -j "$SLURM_JOB_ID" -o JobIDRaw,State,End) || return 1
    echo "$ecf_history" | awk -F '|' -v job="$SLURM_JOB_ID" '
        # Force a string comparison. Numerically, 17.0 equals 17.
        ($1 "") == (job "") { if ($2 == "REQUEUED") exit 1; next }
        $1 == job ".batch" || $1 == job ".extern" { next }
        index($1, job ".") != 1 || $1 !~ /[.][0-9]+$/ { exit 1 }
        $2 !~ /^(COMPLETED|FAILED|CANCELLED( by [0-9]+)?|TIMEOUT|OUT_OF_MEMORY|PREEMPTED|NODE_FAIL)$/ { exit 1 }
        $3 !~ /^[0-9-]+T[0-9:]+$/ { exit 1 }
        { ended=1 }
        END { if (!ended) exit 1 }'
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
    ecf_checks=0
    while [ "$ecf_checks" -lt 5 ]; do
        if [ "$1" = failure ]; then
            ecf_clock && [ $((ecf_deadline - ecf_now)) -gt 5 ] || return 1
        fi
        if ecf_mpi_idle "$1"; then
            echo "Slurm MPI stopped: rid=$ECF_RID restart=0" >&2
            return 0
        fi
        ecf_checks=$((ecf_checks + 1))
        sleep 1
    done
    return 1
}
# =============================================================================
# END include takflow:ecflow/include/common/slurm_mpi.h
# =============================================================================
