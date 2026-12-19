"""Run snotel.py with given args, counting real HTTP calls (confused-client review). Usage: snotel_probe.py ARGS..."""
import io, runpy, sys, urllib.request, contextlib, json
real = urllib.request.urlopen
calls = []
def counted(req, *a, **k):
    calls.append(getattr(req, "full_url", req))
    if len(calls) > 6:
        raise RuntimeError("probe call cap reached")
    return real(req, *a, **k)
urllib.request.urlopen = counted
sys.argv = ["snotel.py"] + sys.argv[1:]
out, err = io.StringIO(), io.StringIO()
code = 0
with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
    try:
        runpy.run_path(".claude/skills/snotel-data/scripts/snotel.py", run_name="__main__")
    except SystemExit as e:
        code = e.code
    except Exception as e:
        code = f"{type(e).__name__}: {str(e)[:150]}"
print(json.dumps({"args": sys.argv[1:], "exit": code, "calls": len(calls), "stdout_lines": len(out.getvalue().splitlines()),
                  "stdout_head": out.getvalue()[:200], "stderr": err.getvalue()[-200:]}, indent=1))
