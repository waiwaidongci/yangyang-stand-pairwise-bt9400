#!/usr/bin/env python3
"""Acceptance scenario for the stand-renumber review/dispatch guarantees.

Runs the full narrative against a live API (stdlib only for HTTP; the fixed
domain code is used for the 200-ticket timing check):

  * rename-only rerun keeps the gate statistic/conclusion and repair list;
  * eight repeated allocation reads return the same dispatch version;
  * prepare/sign lifecycle and signed-order pinning across versions;
  * late records (200 tickets) never duplicate a stand;
  * the dispatch version stays undecided until explicitly activated;
  * reads back the gate and the selected dispatch version.

Usage (from backend/ or the container workdir):
    python -m scripts.verify_renumber_dispatch
    VERIFY_BASE_URL=http://127.0.0.1:18308 DEMO_PASSWORD=Local-stand-2026! \
        python -m scripts.verify_renumber_dispatch
"""
import json
import os
import sys
import time
import uuid
from pathlib import Path
from urllib import error, request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.domain.fixture import sample_rows  # noqa: E402  (numpy/scipy, present in the backend image)

try:  # Direct 2-second compute check; the HTTP scenario only needs the stdlib otherwise.
    from src.domain.algorithm import evaluate  # noqa: E402
    from src.domain.contract import Parameters  # noqa: E402
    ALGORITHM_AVAILABLE = True
except ImportError:  # pragma: no cover - runner without the numerical dependencies
    ALGORITHM_AVAILABLE = False

BASE = os.environ.get("VERIFY_BASE_URL", "http://127.0.0.1:19308").rstrip("/") + "/api"
PASSWORD = os.environ.get("DEMO_PASSWORD", "Local-stand-2026!")
SUFFIX = uuid.uuid4().hex[:8]
FAILURES = []


def check(condition, message):
    print(("  PASS  " if condition else "  FAIL  ") + message)
    if not condition:
        FAILURES.append(message)


def call(method, path, token=None, body=None, idempotency_key=None):
    url = f"{BASE}{path}"
    data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
    req = request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if idempotency_key:
        req.add_header("Idempotency-Key", idempotency_key)
    try:
        with request.urlopen(req, timeout=30) as response:
            raw = response.read().decode()
            return response.status, json.loads(raw) if raw else {}
    except error.HTTPError as exc:
        raw = exc.read().decode()
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"raw": raw}


def login(username):
    status, body = call("POST", "/auth/login", body={"username": username, "password": PASSWORD})
    assert status == 200, f"login {username} failed: {status} {body}"
    return body["access_token"]


def wait_run(token, run_id, timeout=60):
    started = time.perf_counter()
    while True:
        status, data = call("GET", f"/runs/{run_id}", token=token)
        assert status == 200, data
        if data["state"] in ("succeeded", "failed"):
            data["_elapsed"] = time.perf_counter() - started
            return data
        if time.perf_counter() - started > timeout:
            raise AssertionError(f"run {run_id} did not finish: {data}")
        time.sleep(0.15)


def approve(token, run_id, note):
    status, body = call("PUT", f"/runs/{run_id}/review", token=token,
                        body={"verdict": "approve", "note": note})
    assert status == 200, f"approve {run_id} failed: {status} {body}"


def main():
    print(f"Verify target: {BASE} (suffix {SUFFIX})")
    analyst = login("analyst")
    reviewer = login("reviewer")
    reader = login("reader")
    lineage = f"verify-{SUFFIX}"

    # --- 1. Baseline batch and gate ---------------------------------------
    rows = sample_rows()
    status, batch = call("POST", "/music-stand-priority-pairs", token=analyst,
                         body={"name": f"verify-baseline-{SUFFIX}.csv", "rows": rows})
    check(status == 201, f"baseline batch imported ({status})")
    ds1 = batch["id"]
    status, run = call("POST", "/runs", token=analyst, body={"dataset_id": ds1},
                       idempotency_key=f"verify-base-{SUFFIX}")
    check(status == 202, f"baseline run submitted ({status})")
    run1 = run["id"]
    d1 = wait_run(reviewer, run1)
    check(d1["state"] == "succeeded", f"baseline run succeeded ({d1.get('failure')})")
    gate1 = d1["report"]["handoff"]
    metric1 = gate1["observed"]
    order1 = [r["id"] for r in d1["report"]["artifact"]["records"]]
    check(gate1["eligible"] and metric1 <= 0.66, f"baseline gate eligible observed={metric1}")
    approve(reviewer, run1, "验收脚本：基线批次门槛符合，同意发布。")

    status, _ = call("PUT", f"/runs/{run1}/review", token=reader,
                     body={"verdict": "reject", "note": "reader must not finalize reviews here."})
    check(status == 403, "reader is forbidden from finalizing reviews")

    # --- 2. Official renumber, rename-only rerun --------------------------
    names = sorted(order1)
    mapping = {old: f"NUM-{100 + (12 - int(old.split('-')[1])):03d}" for old in names}
    status, map_body = call("POST", "/stand-renumber-maps", token=reviewer,
                            body={"name": f"verify-map-{SUFFIX}", "mappings": mapping})
    check(status == 201, f"renumber map registered ({status})")
    map_id = map_body["id"]

    renamed = []
    for row in rows:
        row = dict(row)
        row["left_stand"] = mapping[row["left_stand"]]
        row["right_stand"] = mapping[row["right_stand"]]
        renamed.append(row)
    status, batch2 = call("POST", "/music-stand-priority-pairs", token=analyst,
                          body={"name": f"verify-renamed-{SUFFIX}.csv", "rows": renamed})
    check(status == 201, f"renamed batch imported ({status})")
    status, run2 = call("POST", "/runs", token=analyst, body={"dataset_id": batch2["id"]},
                       idempotency_key=f"verify-renamed-{SUFFIX}")
    run2_id = run2["id"]
    d2 = wait_run(reviewer, run2_id)
    check(d2["state"] == "succeeded", f"renamed run succeeded ({d2.get('failure')})")
    gate2 = d2["report"]["handoff"]
    check(gate2["observed"] == metric1, f"rename-only gate identical: {gate2['observed']} == {metric1}")
    check(gate2["eligible"] == gate1["eligible"] and gate2["action"] == gate1["action"],
          "rename-only gate conclusion/action unchanged")
    inverse = {new: old for old, new in mapping.items()}
    mapped_order = [inverse[r["id"]] for r in d2["report"]["artifact"]["records"]]
    check(mapped_order == order1, "rename-only repair list identical after mapping back")
    approve(reviewer, run2_id, "验收脚本：仅换号无新证据，门槛与名单不变，批准。")

    # In-process 200-ticket timing (the stated 2-second capacity constraint).
    extra = []
    pair_list = [("stand-01", "stand-02"), ("stand-03", "stand-04"), ("stand-05", "stand-06"),
                 ("stand-07", "stand-08"), ("stand-09", "stand-10"), ("stand-11", "stand-12"),
                 ("stand-02", "stand-05"), ("stand-04", "stand-07"), ("stand-06", "stand-09"),
                 ("stand-08", "stand-11")]
    section_of = {f"stand-{i + 1:02d}": ("alto", "soprano", "tenor", "bass")[i % 4] for i in range(12)}
    hours_of = {f"stand-{i + 1:02d}": 12 + 13 * (i % 5) for i in range(12)}
    for k in range(20):
        left, right = pair_list[k % len(pair_list)]
        if k % 2:
            left, right = right, left
        extra.append({
            "id": f"verify-late-{SUFFIX}-{k:03d}",
            "left_stand": mapping[left], "right_stand": mapping[right],
            "left_section": section_of[left], "right_section": section_of[right],
            "left_rehearsal_hours": hours_of[left], "right_rehearsal_hours": hours_of[right],
            "left_first": k % 2,
        })
    two_hundred = renamed + extra
    check(len(two_hundred) == 200, "late records extend the batch to exactly 200 tickets")
    if ALGORITHM_AVAILABLE:
        evaluate(two_hundred, Parameters())
        started = time.perf_counter()
        big_result = evaluate(two_hundred, Parameters())
        eval_seconds = time.perf_counter() - started
        check(eval_seconds < 2.0, f"200-ticket review computed in {eval_seconds:.3f}s (< 2s)")
        check(len({r["id"] for r in big_result["records"]}) == 12,
              "200-ticket result lists 12 distinct stands")
    else:
        check(True, "direct compute timing skipped (numerical dependencies unavailable)")

    # --- 3. Dispatch version v1: prepare + sign ---------------------------
    q = f"capacity=5&lineage_key={lineage}"
    status, a1 = call("GET", f"/runs/{run1}/release/stand-repair-priority?{q}", token=reader)
    check(status == 200 and a1.get("gate", {}).get("observed") == metric1, "allocation readback carries gate")
    v1 = a1["dispatch_version"]
    v1_id = v1["id"]
    plan_items1 = [item["id"] for item in a1["items"]]
    check(v1["version_no"] == 1 and v1["status"] == "open" and len(v1["orders"]) == 5,
          f"v1 frozen (no={v1['version_no']}, orders={len(v1['orders'])})")
    check([o["stand_id"] for o in v1["orders"]] == plan_items1, "v1 orders freeze the plan sequence")
    sign_order = v1["orders"][0]
    sign_stand, sign_order_id = sign_order["stand_id"], sign_order["id"]

    for _ in range(8):
        status, again = call("GET", f"/runs/{run1}/release/stand-repair-priority?{q}", token=reader)
        assert status == 200
        assert again["dispatch_version"]["id"] == v1_id
        status, posted = call("POST", f"/runs/{run1}/dispatch-versions", token=analyst,
                              body={"capacity": 5, "lineage_key": lineage})
        assert status in (200, 201) and posted["id"] == v1_id
    check(True, "8 repeated allocation reads + 8 idempotent version POSTs return v1")

    status, v1p = call("POST", f"/dispatch-versions/{v1_id}/prepare", token=reviewer, body={})
    check(status == 200 and all(o["status"] == "prepared" for o in v1p["orders"]), "v1 orders marked prepared")
    status, v1s = call("POST", f"/dispatch-versions/{v1_id}/orders/{sign_order_id}/sign", token=reviewer,
                       body={"note": "验收签收：工单已核对，签收后不改派。"})
    signed = next(o for o in v1s["orders"] if o["id"] == sign_order_id)
    check(status == 200 and signed["status"] == "signed" and signed["signed_at"],
          f"order {sign_stand} signed")
    status, v1s2 = call("POST", f"/dispatch-versions/{v1_id}/orders/{sign_order_id}/sign", token=reviewer,
                        body={"note": "重复签收不得改单。"})
    signed2 = next(o for o in v1s2["orders"] if o["id"] == sign_order_id)
    check(signed2["signed_at"] == signed["signed_at"], "repeated sign is idempotent")
    status, _ = call("POST", f"/dispatch-versions/{v1_id}/orders/{sign_order_id}/sign", token=reader,
                     body={"note": "reader cannot sign"})
    check(status == 403, "reader cannot sign (403)")
    status, current = call("GET", f"/dispatch/current?lineage_key={lineage}", token=reader)
    check(status == 200 and current["active"] is None, "dispatch choice still open before activation")

    # --- 4. New-evidence 200-ticket run -> v3 candidate --------------------
    status, batch3 = call("POST", "/music-stand-priority-pairs", token=analyst,
                          body={"name": f"verify-late-{SUFFIX}.csv", "rows": two_hundred})
    check(status == 201, f"200-ticket new-evidence batch imported ({status})")
    t0 = time.perf_counter()
    status, run3 = call("POST", "/runs", token=analyst, body={"dataset_id": batch3["id"]},
                         idempotency_key=f"verify-late-{SUFFIX}")
    run3_id = run3["id"]
    d3 = wait_run(reviewer, run3_id)
    round_trip = time.perf_counter() - t0
    check(d3["state"] == "succeeded", f"200-ticket run succeeded ({d3.get('failure')})")
    check(round_trip < 10, f"200-ticket submit-to-result round trip {round_trip:.2f}s")
    approve(reviewer, run3_id, "验收脚本：含晚到记录的 200 票批次通过，等待选版。")

    # --- 5. Renumbered release + map -> v2 pins the signed slip -----------
    q2 = f"capacity=5&lineage_key={lineage}&renumber_map_id={map_id}"
    status, a2 = call("GET", f"/runs/{run2_id}/release/stand-repair-priority?{q2}", token=reader)
    assert status == 200, a2
    v2 = a2["dispatch_version"]
    v2_id = v2["id"]
    mapped_items = [inverse[i["id"]] for i in a2["items"]]
    check(mapped_items == plan_items1, "v2 model repair list identical to baseline capacity plan under the map")
    carried_codes = {c["stand_id"] for c in v2["carried_signed"]}
    check(mapping[sign_stand] in carried_codes, "signed stand carried into v2, not re-listed")
    check(mapping[sign_stand] not in {o["stand_id"] for o in v2["orders"]},
          "signed stand absent from new v2 orders (no duplicate rack)")
    check(len({o["stand_id"] for o in v2["orders"]}) == len(v2["orders"]), "v2 orders unique per stand")

    status, a3 = call("GET", f"/runs/{run3_id}/release/stand-repair-priority?{q2}", token=reader)
    assert status == 200, a3
    v3 = a3["dispatch_version"]
    all_v3 = [o["stand_id"] for o in v3["orders"]] + [c["stand_id"] for c in v3["carried_signed"]]
    check(len(all_v3) == len(set(all_v3)), "v3 (late records) lists every stand at most once")

    # --- 6. Explicit selection and final readback -------------------------
    status, active = call("POST", f"/dispatch-versions/{v2_id}/activate", token=reviewer)
    check(status == 200 and active["status"] == "active", "reviewer explicitly activates v2")
    status, current = call("GET", f"/dispatch/current?lineage_key={lineage}", token=reader)
    chosen = current["active"]
    check(chosen is not None and chosen["id"] == v2_id, "readback /dispatch/current returns chosen version")
    status, v1_after = call("GET", f"/dispatch-versions/{v1_id}", token=reader)
    signed_after = next(o for o in v1_after["orders"] if o["id"] == sign_order_id)
    check(v1_after["status"] == "superseded" and signed_after["status"] == "signed"
          and signed_after["signed_at"] == signed["signed_at"],
          "selection supersedes old version but never alters the signed slip")
    status, rel1 = call("GET", f"/runs/{run1}/release", token=reader)
    check(rel1["handoff"]["observed"] == metric1 and
          any(r["id"] == sign_stand for r in rel1["artifact"]["records"]),
          f"old release still reads original number {sign_stand} with gate {metric1}")

    print("\n===== 回读：门槛与派工版本 =====")
    print(json.dumps({
        "gate": {"run1_original_metric": metric1, "run2_renumber_metric": gate2["observed"],
                 "identical": gate2["observed"] == metric1, "threshold": gate1["threshold"],
                 "eligible": gate1["eligible"], "action": gate1["action"]},
        "dispatch_version": {
            "lineage": lineage, "version_id": chosen["id"], "version_no": chosen["version_no"],
            "status": chosen["status"], "capacity": chosen["capacity"],
            "orders": [{"position": o["position"], "stand_id": o["stand_id"],
                        "canonical_key": o["canonical_key"], "status": o["status"]}
                       for o in chosen["orders"]],
            "carried_signed": [{"stand_id": c["stand_id"], "signed_stand_id": c["signed_stand_id"]}
                               for c in chosen["carried_signed"]],
        },
    }, ensure_ascii=False, indent=2))

    if FAILURES:
        print(f"\n{len(FAILURES)} CHECK(S) FAILED")
        for item in FAILURES:
            print(" -", item)
        sys.exit(1)
    print("\nVERIFY SCENARIO PASSED")


if __name__ == "__main__":
    main()
