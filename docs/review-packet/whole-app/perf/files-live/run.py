"""Run a command, tee its stdout+stderr to LOG, print wall/user/sys/peak RSS of the child tree (waited descendants)."""
import resource, subprocess, sys, time
label, log = sys.argv[1], sys.argv[2]
t = time.perf_counter()
with open(log, "w") as f:
    r = subprocess.run(sys.argv[3:], stdout=f, stderr=subprocess.STDOUT)
w = time.perf_counter() - t
u = resource.getrusage(resource.RUSAGE_CHILDREN)
print(f"{label} rc {r.returncode} wall {w:.2f} s user {u.ru_utime:.2f} s sys {u.ru_stime:.2f} s maxrss(tree) {u.ru_maxrss/1024:.0f} MB")
