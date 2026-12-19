"""Run a command; print wall, user, sys, peak RSS of the child (like /usr/bin/time -v)."""
import resource, subprocess, sys, time
label = sys.argv[1]
t = time.perf_counter()
r = subprocess.run(sys.argv[2:], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
w = time.perf_counter() - t
u = resource.getrusage(resource.RUSAGE_CHILDREN)
print(f"{label} rc {r.returncode} wall {w:.2f} s user {u.ru_utime:.2f} s sys {u.ru_stime:.2f} s maxrss {u.ru_maxrss/1024:.0f} MB")
