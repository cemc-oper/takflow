# =============================================================================
# BEGIN include takflow:ecflow/include/common/tail.h
# =============================================================================
# Business calls have already checked their own exit codes. Drain any auxiliary jobs.
wait || exit "$?"
ecf_phase=complete
ecflow_client --complete
trap - EXIT
date || :
exit 0
# =============================================================================
# END include takflow:ecflow/include/common/tail.h
# =============================================================================
