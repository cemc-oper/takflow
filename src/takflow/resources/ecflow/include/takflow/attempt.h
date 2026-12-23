# A direct job reports its own PID. A Slurm attempt always uses a fresh job ID.
export ECF_RID="${SLURM_JOB_ID:-$$}"
if [[ $ECF_RID == 0 ]]; then ECF_RID=$$; fi
if [[ ${SLURM_RESTART_COUNT:-0} != 0 ]]; then
    echo "refusing Slurm restart for $ECF_NAME try=$ECF_TRYNO rid=$ECF_RID" >&2
    exit 1
fi
