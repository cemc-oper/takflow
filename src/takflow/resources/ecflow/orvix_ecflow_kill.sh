#!/usr/bin/env bash
# ecFlow invokes this script on the server. Force only jobs cancelled
# before they ran. Running jobs own their callbacks.
set -uo pipefail

usage() {
    echo 'Usage: orvix_ecflow_kill.sh --info FILE --host HOST --port PORT --task /suite/task --try-no N [--scheduler slurm|donau]'
    exit "$1"
}

# Definitions built before Donau support used this helper only for Slurm.
expected_scheduler=slurm
info='' host='' port='' task='' try_no='' job_id=''
while (( $# )); do
    [[ $1 == --help ]] && usage 0
    [[ $# -ge 2 && -n $2 ]] || usage 2 >&2
    case "$1" in
        --scheduler) expected_scheduler=$2 ;;
        --info)      info=$2 ;;
        --host)      host=$2 ;;
        --port)      port=$2 ;;
        --task)      task=$2 ;;
        --try-no)    try_no=$2 ;;
        *) usage 2 >&2 ;;
    esac
    shift 2
done
[[ $expected_scheduler =~ ^(slurm|donau)$ &&
   $task =~ ^(/[a-zA-Z0-9_.-]+)+$ && $try_no =~ ^[1-9][0-9]*$ &&
   $host =~ ^[a-zA-Z0-9_.-]+$ && $port =~ ^[1-9][0-9]{0,4}$ && $port -le 65535 &&
   $info == /*"$task.job$try_no.info.yaml" ]] || usage 2 >&2

finish() {
    echo "decision=$2 reason=$3 try=$try_no job_id=$job_id"
    exit "$1"
}

# Lock the sidecar only. Neither the original script nor its credentials are needed.
[[ -f $info && -O $info && ! -L $info ]] || finish 3 review invalid-info
exec 9< "$info" || finish 3 review unreadable-info
flock -n -E 73 9 || {
    [[ $? == 73 ]] && finish 0 skip attempt-locked
    finish 3 review lock-failed
}
stamp() { stat -Lc '%d:%i:%s:%y:%z' -- "$info"; }
original=$(stamp) || finish 3 review invalid-info
unchanged() {
    [[ ! -L $info && $info -ef /proc/$$/fd/9 && $(stamp) == "$original" ]] ||
        finish 3 review info-changed
}
unchanged
echo "phase=cancelling try=$try_no"
timeout -k 1 75 orvix kill "$info" || finish 4 failed cancel-failed

# Accounting can briefly lag the cancellation. Only status is retried.
deadline=$((SECONDS + 12))
reason=unknown
while (( SECONDS < deadline )); do
    unchanged
    remaining=$((deadline - SECONDS))
    (( remaining > 0 )) || break
    if row=$(timeout -k 1 "$remaining" orvix status --format tsv "$info"); then
        IFS=$'\t' read -r current scheduler state terminal started <<< "$row"
        # read collapses empty tab-separated fields, including leading and trailing ones.
        printf -v parsed '%s\t%s\t%s\t%s\t%s' "$current" "$scheduler" "$state" "$terminal" "$started"
        [[ $row == "$parsed" && $current =~ ^[0-9]+$ &&
           $scheduler == "$expected_scheduler" && $state =~ ^[A-Z]+$ && $terminal =~ ^(true|false)$ &&
           $started =~ ^(true|false|null)$ ]] || finish 3 review invalid-status
        [[ -z $job_id || $job_id == "$current" ]] || finish 3 review job-changed
        job_id=$current
        case "$state/$terminal/$started" in
            CANCELLED/true/false) reason=never-started; break ;;
            */*/true) finish 0 skip started ;;
            COMPLETED/true/*|FAILED/true/*|TIMEOUT/true/*) finish 0 skip other-terminal ;;
            *) reason=unconfirmed ;;
        esac
    else
        reason=status-failed
    fi
    echo "phase=waiting reason=$reason try=$try_no"
    sleep 1
done
[[ $reason == never-started ]] || finish 3 review "$reason"

# Query and force are separate requests. Recheck the sidecar immediately
# before the write, and never retry an ambiguous write.
unchanged
client=(timeout -k 1 5 ecflow_client --host="$host" --port="$port")
matched=$("${client[@]}" --query trigger "$task" "$task == submitted and $task:ECF_TRYNO == $try_no") ||
    finish 4 failed query-failed
case "$matched" in
    false) finish 0 skip attempt-changed ;;
    true) ;;
    *) finish 3 review invalid-query ;;
esac
unchanged
"${client[@]}" --force=aborted "$task" || finish 4 failed force-failed
finish 0 applied cancelled-before-start
