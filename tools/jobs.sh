# A pool of background jobs for the check scripts, sourced (bash 3.2: no wait -n). Each job's
# output goes to DIR/NAME.res; job_wait prints them in the order they were started.
#  job_init DIR PATTERN     PATTERN: grep's for a failure line in a job's output
#  job NAME COMMAND ARGS... COMMAND ARGS in the background, at most CHECK_JOBS (12) at once
#  job_wait                 waits for every job, prints their output; 1 when one has PATTERN
job_max="${CHECK_JOBS:-12}"
job_init() { job_dir="$1"; job_bad="$2"; job_running=""; job_order=""; mkdir -p "$job_dir"; }
job_count() { set -- $job_running; echo $#; }
job_pop() { set -- $job_running; wait "$1"; shift; job_running="$*"; }
job() {
	local name="$1"
	shift
	while [ "$(job_count)" -ge "$job_max" ]; do job_pop; done
	("$@") > "$job_dir/$name.res" 2>&1 &
	job_running="$job_running $!"
	job_order="$job_order $name"
}
job_wait() {
	local n rc=0
	wait
	for n in $job_order; do
		cat "$job_dir/$n.res"
		if grep -q "$job_bad" "$job_dir/$n.res"; then rc=1; fi
	done
	job_running=""
	job_order=""
	return $rc
}
