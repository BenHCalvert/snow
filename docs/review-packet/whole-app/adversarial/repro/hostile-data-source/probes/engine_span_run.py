import resource, subprocess, sys, time
y = sys.argv[1]
t = time.time()
r = subprocess.run([sys.argv[2], "build", "--input", f"in{y}.json", "--out", f"out{y}"], capture_output=True, text=True, timeout=500)
ru = resource.getrusage(resource.RUSAGE_CHILDREN)
print(f"years={y} {time.time()-t:.1f}s maxrss={ru.ru_maxrss/1024:.0f}MB rc={r.returncode} {r.stderr.strip()[:200]}")
