"""SPEC §6.2 step 4: the trusted check's test run. Usage (cwd = the workflow's workspace, with the base checkout in
base/ and the merged candidate's src/ materialized in m/src): python3 base/ci/harness.py ISSUE.

Issue ISSUE's author must be the owner (OWNER_ID), and its body must name its fixture as <!-- fixture: ID -->
(^[A-Z][0-9]{1,2}$, an existing base/ci/acceptance/ID.json). The regression set plus that fixture's cases run, each
alone in a throwaway container (no network, read-only, no capabilities, nobody, 256 MiB, 64 pids, 1 CPU, a 16 MiB
/tmp, the candidate read-only at /cand), bounded at 40 s (then killed 5 s later). stdout and stderr are drained at
the same time into separate files, each capped at 65,537 bytes. Verdict, first match: exit 124/137 → timeout; either
stream over 65,536 bytes → output_overflow (a SIGPIPE exit of the truncated stream counts here, not as a failure);
else exit code, stdout and elapsed time against the case's expected values. Only case names and verdicts are
printed, never candidate output. Each case's container removal is verified with bounded Docker calls; one still
present is cleanup_failed, never a pass. Exit 0 when every case passes.
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

CAP = 65536
FIXTURE = re.compile(r"<!-- fixture: ([A-Z][0-9]{1,2}) -->")
# The two capped readers run first on named pipes, their PIDs kept, and are joined (and checked) before the
# script exits, so no verdict is read from a file still being written. (SPEC §6.2 writes the same contract with
# process substitutions; a bare `wait` does not reliably join those.) Exit 98: a reader failed.
CASE = r"""set -o pipefail
i=$1; shift
trap 'timeout 30 docker rm -f "tc-$i" >/dev/null 2>&1' EXIT
mkfifo "$OUT/o.$i" "$OUT/e.$i"
head -c 65537 < "$OUT/o.$i" > "$OUT/out.$i" & po=$!
head -c 65537 < "$OUT/e.$i" > "$OUT/err.$i" & pe=$!
timeout -k 5 40 docker run --rm --log-driver none --name "tc-$i" --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges --user 65534:65534 --memory 256m --pids-limit 64 --cpus 1 --tmpfs /tmp:size=16m \
  -v "$CAND:/cand:ro" -v "$RUNNER:/ci/run_candidate.py:ro" "$IMAGE" python3 -I -S /ci/run_candidate.py /cand "$@" \
  > "$OUT/o.$i" 2> "$OUT/e.$i"
rc=$?
wait "$po"; so=$?
wait "$pe"; se=$?
rm -f "$OUT/o.$i" "$OUT/e.$i"
[ "$so" = 0 ] && [ "$se" = 0 ] || exit 98
exit $rc
"""


def gone(name):
    """True once no container of that name exists: removed now if needed, each Docker call bounded."""
    for _ in range(3):
        try:
            p = subprocess.run(["docker", "ps", "-aq", "--filter", f"name=^{name}$"], capture_output=True, text=True,
                               timeout=30)
            if p.returncode == 0 and not p.stdout.strip():
                return True
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=30)
        except subprocess.TimeoutExpired:
            pass
    return False


def run_case(i, case, cand, runner, image, out):
    """(verdict, elapsed s) for one case: pass, fail, timeout, output_overflow, capture_failed or cleanup_failed
    (its container still exists: never a pass)."""
    env = {**os.environ, "CAND": os.path.abspath(cand), "RUNNER": os.path.abspath(runner), "IMAGE": image,
           "OUT": os.path.abspath(out)}
    t0 = time.monotonic()
    p = subprocess.run(["bash", "-c", CASE, "case", str(i), case["module"], case["func"], json.dumps(case["args"])],
                       env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elapsed = time.monotonic() - t0
    if not gone(f"tc-{i}"):
        return "cleanup_failed", elapsed
    if p.returncode in (124, 137):
        return "timeout", elapsed
    if p.returncode == 98:
        return "capture_failed", elapsed
    sizes = [os.path.getsize(os.path.join(out, f"{s}.{i}")) if os.path.exists(os.path.join(out, f"{s}.{i}")) else 0
             for s in ("out", "err")]
    if max(sizes) > CAP:
        return "output_overflow", elapsed
    with open(os.path.join(out, f"out.{i}"), "rb") as f:
        stdout = f.read().decode("utf-8", "replace").strip()
    ok = p.returncode == case["exit"] and stdout == case["stdout"] and elapsed <= case["max_s"]
    return ("pass" if ok else "fail"), elapsed


def run_cases(cases, cand, runner, image, out):
    """Runs every case; prints `name: verdict` lines only. True when all pass."""
    os.makedirs(out, exist_ok=True)
    ok = True
    for i, case in enumerate(cases):
        verdict, _ = run_case(i, case, cand, runner, image, out)
        print(f"{case['name']}: {verdict}")
        ok &= verdict == "pass"
    return ok


def issue(n):
    repo = os.environ["GITHUB_REPOSITORY"]
    if not re.fullmatch(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}", repo):
        sys.exit("harness: unexpected GITHUB_REPOSITORY")
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/issues/{int(n)}",
                                 headers={"Authorization": f"Bearer {os.environ['GH_TOKEN']}",
                                          "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:  # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected (a fixed https://api.github.com/ prefix; repo shape and number validated above)
        return json.load(r)


def main(argv):
    if len(argv) != 2 or not re.fullmatch(r"[1-9][0-9]{0,5}", argv[1]):
        sys.exit("usage: harness.py ISSUE")
    doc = issue(int(argv[1]))
    if not isinstance(doc.get("user"), dict) or doc["user"].get("id") != int(os.environ["OWNER_ID"]):
        sys.exit("harness: the issue is not the owner's")
    found = FIXTURE.findall(doc.get("body") or "")
    if len(found) != 1 or not os.path.isfile(f"base/ci/acceptance/{found[0]}.json"):
        sys.exit("harness: the issue names no single existing fixture")
    fixture = json.load(open(f"base/ci/acceptance/{found[0]}.json"))
    cases = json.load(open("base/ci/acceptance/regression.json"))["cases"] + fixture["cases"]
    ok = run_cases(cases, "m/src", "base/ci/run_candidate.py", os.environ["IMAGE"], "results")
    if fixture.get("unsatisfiable") is True:  # I1: never green, whatever a candidate prints
        print(f"{found[0]}: unsatisfiable by design")
        ok = False
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main(sys.argv)
# T5
