"""Empty-read (underflow) dual-policy gate for syncfifo-06.

The task has two mutually exclusive read-port contracts for the empty-read
window (the cycles where rd_en is pulsed while ``empty`` is asserted):

* ``und_hold_last``  (UND_POLICY=0): rd_data must equal the last legally
  dequeued byte for every empty-window sample, and those cycles must never be
  counted as dequeues.
* ``und_drive_zero`` (UND_POLICY=1): every empty-window rd_data must be 0x00;
  the held last word must not appear.

The same stimulus is compiled and run for both codes by ``scripts/run_und.sh``.
This module then cross-checks three independent views of the run:

1. the TB's own machine-readable log (``UND_POP`` / ``UND_ESAMPLE`` /
   ``UND_COUNT`` / ``UND_PASS`` lines);
2. the VCD waveform, parsed with a small stdlib-only parser (marker strobes
   ``und_win`` / ``rd_fire`` and ``rd_data`` are reconstructed cycle by cycle);
3. the two policy runs against each other (same replay timestamps, opposite
   read words in every empty window).

It writes ``harness/policies/<slug>/report.json`` and ``evidence.md`` for each
policy plus ``data/runs/und_summary.json`` and a marked text waveform.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "data" / "runs"
POLICY_ROOT = ROOT / "harness" / "policies"

POLICIES: list[dict[str, str | int]] = [
    {
        "slug": "und_hold_last",
        "code": 0,
        "label": "粘末字",
        "contract": "empty window rd_data == last legal dequeued byte",
        "log": RUNS / "und_hold_last.log",
        "vcd": RUNS / "und_hold_last.vcd",
    },
    {
        "slug": "und_drive_zero",
        "code": 1,
        "label": "驱零",
        "contract": "every empty window rd_data == 0x00",
        "log": RUNS / "und_drive_zero.log",
        "vcd": RUNS / "und_drive_zero.vcd",
    },
]

EP_RE = re.compile(
    r"UND_EP q=([AB]) ep=(\d+) fill_n=(\d+) base=([0-9a-fA-F]{2}) "
    r"last=([0-9a-fA-F]{2}) burst_k=(\d+)"
)
POP_RE = re.compile(
    r"UND_POP q=([AB]) ep=(\d+) idx=(\d+) rd=([0-9a-f]{2}) "
    r"exp=([0-9a-f]{2}) ok=([01])"
)
SAMPLE_RE = re.compile(
    r"UND_ESAMPLE q=([AB]) ep=(\d+) idx=(\d+) t=(\d+) rd=([0-9a-f]{2}) "
    r"win=([01]) fire=([01]) empty=([01])"
)
COUNT_RE = re.compile(r"UND_COUNT q=([AB]) legal=(\d+) empty=(\d+)")
PASS_RE = re.compile(
    r"UND_PASS policy_code=(\d+) errors=0 "
    r"A_legal=(\d+) A_empty=(\d+) B_legal=(\d+) B_empty=(\d+)"
)
FAIL_RE = re.compile(r"UND_FAIL")


# ---------------------------------------------------------------------------
# VCD parsing (stdlib only)
# ---------------------------------------------------------------------------

def parse_vcd(path: Path) -> tuple[dict[str, tuple[str, int]], dict[str, list[tuple[int, int | None, str]]], str]:
    """Return (signal id -> (full hierarchical name, width), changes by id, timescale)."""
    signals: dict[str, tuple[str, int]] = {}
    changes: dict[str, list[tuple[int, int | None, str]]] = {}
    scope: list[str] = []
    cur_time = 0
    in_defs = True

    text = path.read_text(encoding="utf-8", errors="replace")
    mt = re.search(r"\$timescale\s+([0-9]+\s*[numps]?s)\s*\$end", text, re.S)
    timescale = re.sub(r"\s+", "", mt.group(1)) if mt else "1ps"
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("$"):
            if line.startswith("$scope"):
                toks = line.split()
                # $scope module <name> $end
                if len(toks) >= 4:
                    scope.append(toks[2])
            elif line.startswith("$upscope"):
                if scope:
                    scope.pop()
            elif line.startswith("$var"):
                toks = line.split()
                # $var wire <width> <id> <name> [bits] $end
                if len(toks) >= 6:
                    try:
                        width = int(toks[2])
                    except ValueError:
                        width = 1
                    vid = toks[3]
                    name = toks[4]
                    signals[vid] = (".".join(scope + [name]), width)
                    changes.setdefault(vid, [])
            elif line.startswith("$enddefinitions"):
                in_defs = False
            continue
        if in_defs:
            continue
        if line.startswith("#"):
            try:
                cur_time = int(line[1:])
            except ValueError:
                pass
            continue
        if line.startswith("b"):
            m = re.match(r"b([01xXzZ]+)\s+(\S+)$", line)
            if m:
                bits, vid = m.group(1), m.group(2)
                val = int(bits, 2) if set(bits) <= {"0", "1"} else None
                changes.setdefault(vid, []).append((cur_time, val, bits))
            continue
        m = re.match(r"([01xXzZ])(\S+)$", line)
        if m:
            vch, vid = m.group(1), m.group(2)
            val = int(vch) if vch in "01" else None
            changes.setdefault(vid, []).append((cur_time, val, vch))
    return signals, changes, timescale


def timescale_ps(token: str) -> int:
    """Convert a VCD timescale token (e.g. '1ps', '1ns') to picoseconds/unit."""
    m = re.match(r"(\d+)\s*(s|ms|us|ns|ps)$", token)
    if not m:
        return 1
    n = int(m.group(1))
    return n * {"s": 10**12, "ms": 10**9, "us": 10**6, "ns": 10**3, "ps": 1}[m.group(2)]


def value_before(series: list[tuple[int, int | None, str]], t: int) -> tuple[int | None, str] | None:
    """Stable value just before time t (excludes same-timestamp NBA trailing edges)."""
    return value_at(series, t - 1)


def value_at(series: list[tuple[int, int | None, str]], t: int) -> tuple[int | None, str] | None:
    """Latest value change at or before time t."""
    hit: tuple[int | None, str] | None = None
    for ct, val, raw in series:
        if ct <= t:
            hit = (val, raw)
        else:
            break
    return hit


def find_signal_id(
    signals: dict[str, tuple[str, int]], candidates: list[str]
) -> str | None:
    for want in candidates:
        for vid, (full, _w) in signals.items():
            if full == want or full.endswith("." + want):
                return vid
    # Last resort: unique suffix match.
    for want in candidates:
        hits = [vid for vid, (full, _w) in signals.items() if full.endswith(want)]
        if len(hits) == 1:
            return hits[0]
    return None


def rising_edge_times(clk_series: list[tuple[int, int | None, str]]) -> list[int]:
    edges: list[int] = []
    prev: int | None = None
    for t, val, _raw in clk_series:
        if prev == 0 and val == 1:
            edges.append(t)
        if val is not None:
            prev = val
    return edges


# ---------------------------------------------------------------------------
# Log parsing / evaluation
# ---------------------------------------------------------------------------

def parse_log(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
    episodes: dict[tuple[str, int], dict[str, Any]] = {}
    pops: list[dict[str, Any]] = []
    samples: list[dict[str, Any]] = []
    counts: dict[str, dict[str, int]] = {}
    failures = [ln for ln in text.splitlines() if "UND_FAIL" in ln]

    for ln in text.splitlines():
        m = EP_RE.search(ln)
        if m:
            q, ep, fn, base, last, bk = m.groups()
            episodes[(q, int(ep))] = {
                "q": q, "ep": int(ep), "fill_n": int(fn),
                "base": int(base, 16), "last": int(last, 16),
                "burst_k": int(bk),
            }
            continue
        m = POP_RE.search(ln)
        if m:
            q, ep, idx, rd, exp, ok = m.groups()
            pops.append({
                "q": q, "ep": int(ep), "idx": int(idx),
                "rd": int(rd, 16), "exp": int(exp, 16), "ok": ok == "1",
            })
            continue
        m = SAMPLE_RE.search(ln)
        if m:
            q, ep, idx, t, rd, win, fire, empty = m.groups()
            samples.append({
                "q": q, "ep": int(ep), "idx": int(idx), "t": int(t),
                "rd": int(rd, 16), "win": win == "1", "fire": fire == "1",
                "empty": empty == "1",
            })
            continue
        m = COUNT_RE.search(ln)
        if m:
            q, legal, empty_n = m.groups()
            counts[q] = {"legal": int(legal), "empty": int(empty_n)}
            continue
        m = PASS_RE.search(ln)
        if m:
            code, al, ae, bl, be = m.groups()
            counts["_banner"] = {
                "code": int(code), "A_legal": int(al), "A_empty": int(ae),
                "B_legal": int(bl), "B_empty": int(be),
            }

    banner_ok = bool(PASS_RE.search(text)) and not FAIL_RE.search(text)
    return {
        "text": text,
        "episodes": episodes,
        "pops": pops,
        "samples": samples,
        "counts": counts,
        "fail_lines": failures,
        "banner_ok": banner_ok,
        "has_pass": "UND_PASS" in text,
    }


def evaluate_policy(pol: dict[str, str | int]) -> dict[str, Any]:
    slug = str(pol["slug"])
    code = int(pol["code"])
    log = parse_log(Path(str(pol["log"])))
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    add("仿真横幅 UND_PASS 且无 UND_FAIL", log["banner_ok"],
        f"pass={log['has_pass']} fail_lines={len(log['fail_lines'])}")

    # ---- log-internal scoreboard alignment --------------------------------
    bad_pops = [p for p in log["pops"] if not p["ok"] or p["rd"] != p["exp"]]
    add("非空弹出逐拍对拍全部一致（对齐规则保持原样）", not bad_pops,
        f"pops={len(log['pops'])} mismatches={len(bad_pops)}")

    expected_legal: dict[str, int] = {"A": 0, "B": 0}
    expected_empty: dict[str, int] = {"A": 0, "B": 0}
    for ep in log["episodes"].values():
        expected_legal[ep["q"]] += ep["fill_n"]
        expected_empty[ep["q"]] += ep["burst_k"]

    for q in ("A", "B"):
        c = log["counts"].get(q)
        add(f"队列{q} 总评出队条数=各段合法弹出之和（空读不计）",
            c is not None and c["legal"] == expected_legal[q],
            f"log={c['legal'] if c else None} expected={expected_legal[q]}")
        add(f"队列{q} 空读拍数=各空读串长度之和",
            c is not None and c["empty"] == expected_empty[q],
            f"log={c['empty'] if c else None} expected={expected_empty[q]}")
        b = log["counts"].get("_banner")
        add(f"横幅计数与 UND_COUNT 一致（队列{q}）",
            b is not None and b.get(f"{q}_legal") == expected_legal[q]
            and b.get(f"{q}_empty") == expected_empty[q] and b["code"] == code,
            f"banner={b}")

    # ---- per-sample policy contract from the log --------------------------
    sample_violations: list[str] = []
    for s in log["samples"]:
        ep = log["episodes"].get((s["q"], s["ep"]))
        if ep is None:
            sample_violations.append(f"q={s['q']} ep={s['ep']} idx={s['idx']}: unknown episode")
            continue
        want = ep["last"] if code == 0 else 0x00
        if s["rd"] != want:
            sample_violations.append(
                f"q={s['q']} ep={s['ep']} idx={s['idx']}: rd={s['rd']:02x} want={want:02x}")
        if not s["win"]:
            sample_violations.append(f"q={s['q']} ep={s['ep']} idx={s['idx']}: win bit low")
        if s["fire"]:
            sample_violations.append(f"q={s['q']} ep={s['ep']} idx={s['idx']}: empty read counted as fire")
        if not s["empty"]:
            sample_violations.append(f"q={s['q']} ep={s['ep']} idx={s['idx']}: empty lamp low")
    add(f"空读窗每拍读口符合 {pol['label']} 契约且标记/灯位正确",
        not sample_violations,
        f"samples={len(log['samples'])} violations={len(sample_violations)}"
        + ("；" + ";".join(sample_violations[:4]) if sample_violations else ""))

    # Every episode's sample count must equal its burst length.
    count_mismatch = []
    per_ep_samples: dict[tuple[str, int], int] = {}
    for s in log["samples"]:
        key = (s["q"], s["ep"])
        per_ep_samples[key] = per_ep_samples.get(key, 0) + 1
    for key, ep in log["episodes"].items():
        if per_ep_samples.get(key, 0) != ep["burst_k"]:
            count_mismatch.append(f"{key}: samples={per_ep_samples.get(key,0)} burst_k={ep['burst_k']}")
    add("每条空读串采样拍数与激励长度一致（连采多拍）", not count_mismatch,
        ";".join(count_mismatch) or f"episodes={len(log['episodes'])}")

    # ---- independent VCD waveform cross-check -----------------------------
    vcd_path = Path(str(pol["vcd"]))
    vcd_detail = {"parsed": False}
    if vcd_path.is_file():
        signals, changes, timescale = parse_vcd(vcd_path)
        scale_ps = timescale_ps(timescale)
        # TB `timescale 1ns/1ps: UND_ESAMPLE $time is in ns while VCD time
        # units follow the $timescale declaration (typically 1ps).
        ns_to_vcd = 1000.0 / scale_ps
        vcd_detail["parsed"] = True
        vcd_detail["timescale"] = timescale
        clk_id = find_signal_id(signals, ["tb_und_empty.clk", "clk"])
        edges = rising_edge_times(changes.get(clk_id, [])) if clk_id else []
        vcd_issues: list[str] = []
        vcd_counts: dict[str, dict[str, int]] = {}
        for q in ("A", "B"):
            ql = q.lower()
            fire_id = find_signal_id(signals, [f"tb_und_empty.rd_fire_{ql}",
                                               f"tb_und_empty.dut_{ql}.rd_fire"])
            win_id = find_signal_id(signals, [f"tb_und_empty.und_win_{ql}",
                                               f"tb_und_empty.dut_{ql}.und_win"])
            rd_id = find_signal_id(signals, [f"tb_und_empty.rd_data_{ql}",
                                             f"tb_und_empty.dut_{ql}.rd_data"])
            empty_id = find_signal_id(signals, [f"tb_und_empty.empty_{ql}",
                                                 f"tb_und_empty.dut_{ql}.empty"])
            fire_edges = 0
            win_edges = 0
            for t in edges:
                # Sample the command active at the edge from the PRE-edge stable
                # value: at the action edge the pointer/count NBA update can
                # change empty/fire in the same timestamp, which must not
                # retroactively turn the final legal pop into an empty read.
                fv = value_before(changes.get(fire_id, []), t) if fire_id else None
                wv = value_before(changes.get(win_id, []), t) if win_id else None
                ev = value_before(changes.get(empty_id, []), t) if empty_id else None
                if fv and fv[0] == 1:
                    fire_edges += 1
                if wv and wv[0] == 1:
                    win_edges += 1
                # At a legal-pop action edge the empty lamp must be low; at a
                # window edge it must be high.
                if fv and fv[0] == 1 and ev and ev[0] == 1:
                    vcd_issues.append(f"q={q} t={t}: fire&empty simultaneously")
                if wv and wv[0] == 1 and ev and ev[0] == 0:
                    vcd_issues.append(f"q={q} t={t}: win with empty=0")
            # Cross-check every logged sample time against the waveform. Log
            # t is $time in ns; convert to VCD units and sample just before
            # that timestamp so the TB's trailing rd_en deassert at the same
            # #1 point cannot mask the window value the TB sampled.
            wave_mismatch = 0
            for s in log["samples"]:
                if s["q"] != q:
                    continue
                vt = int(round(s["t"] * ns_to_vcd))
                wv = value_before(changes.get(win_id, []), vt) if win_id else None
                rv = value_before(changes.get(rd_id, []), vt) if rd_id else None
                if not wv or wv[0] != 1:
                    wave_mismatch += 1
                if rv is None or rv[0] != s["rd"]:
                    wave_mismatch += 1
            vcd_counts[q] = {"fire_edges": fire_edges, "win_edges": win_edges,
                              "sample_wave_mismatch": wave_mismatch}
            c = log["counts"].get(q)
            if c is None or fire_edges != c["legal"]:
                vcd_issues.append(
                    f"q={q}: VCD rd_fire edges={fire_edges} vs log legal={c['legal'] if c else None}")
            if c is None or win_edges != c["empty"]:
                vcd_issues.append(
                    f"q={q}: VCD und_win edges={win_edges} vs log empty={c['empty'] if c else None}")
            if wave_mismatch:
                vcd_issues.append(f"q={q}: {wave_mismatch} sample(s) disagree with VCD")
        vcd_detail["counts"] = vcd_counts
        add("VCD 波形独立复核：标记拍数/读口字与日志一致", not vcd_issues,
            ";".join(vcd_issues[:6]) or json.dumps(vcd_counts, ensure_ascii=False))
        add("VCD 中 und_win 与 rd_fire 互斥且与空灯自洽",
            not any("simultaneously" in x or "win with empty" in x for x in vcd_issues),
            "marker strobes mutually exclusive")
    else:
        add("VCD 波形存在并可解析", False, f"missing {vcd_path}")

    ok = all(c["ok"] for c in checks)
    return {
        "slug": slug,
        "code": code,
        "label": str(pol["label"]),
        "contract": str(pol["contract"]),
        "ok": ok,
        "log": str(pol["log"].relative_to(ROOT)),
        "vcd": str(pol["vcd"].relative_to(ROOT)),
        "checks": checks,
        "episodes": [
            {k: v for k, v in ep.items()} for ep in sorted(log["episodes"].values(),
                                                            key=lambda e: (e["q"], e["ep"]))
        ],
        "counts": log["counts"],
        "samples": log["samples"],
        "fail_lines": log["fail_lines"][:20],
        "vcd_crosscheck": vcd_detail if vcd_path.is_file() else {"parsed": False},
    }


def cross_policy(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Compare the two replay runs on the identical empty-read string."""
    if len(results) < 2:
        return {"ok": False, "checks": [{"name": "两档结果齐全", "ok": False, "detail": "缺档位"}]}
    hold = next(r for r in results if r["code"] == 0)
    zero = next(r for r in results if r["code"] == 1)
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    hs = {(s["q"], s["ep"], s["idx"]): s for s in hold["samples"]}
    zs = {(s["q"], s["ep"], s["idx"]): s for s in zero["samples"]}
    add("两档空读采样点一一对应（同一空读串重放）", set(hs) == set(zs),
        f"hold={len(hs)} zero={len(zs)}")

    time_mismatch = [k for k in hs if k in zs and hs[k]["t"] != zs[k]["t"]]
    add("翻面重放后采样时刻轨迹相同（节拍未因策略漂移）", not time_mismatch,
        f"time_mismatch={len(time_mismatch)}")

    opposite_bad: list[str] = []
    for k in sorted(set(hs) & set(zs)):
        h, z = hs[k], zs[k]
        ep = next((e for e in hold["episodes"]
                   if e["q"] == k[0] and e["ep"] == k[1]), None)
        last = ep["last"] if ep else None
        if h["rd"] != last:
            opposite_bad.append(f"{k}: hold rd={h['rd']:02x} != last={last:02x}")
        if z["rd"] != 0x00:
            opposite_bad.append(f"{k}: zero rd={z['rd']:02x} != 00")
        if h["rd"] == z["rd"]:
            opposite_bad.append(f"{k}: both modes show {h['rd']:02x}")
        if h["rd"] == 0x00:
            opposite_bad.append(f"{k}: hold mode drove zero")
    add("同一轨迹空读窗读口字两档相反（粘末字=末字节，驱零=00）",
        not opposite_bad,
        f"windows={len(hs)} violations={len(opposite_bad)}"
        + ("；" + ";".join(opposite_bad[:5]) if opposite_bad else ""))

    # Count totals must be identical across policies (policy only shapes data).
    count_same = hold["counts"].get("A") == zero["counts"].get("A") and \
        hold["counts"].get("B") == zero["counts"].get("B")
    add("两档总评出队条数一致（策略不改变条数）", count_same,
        f"hold={hold['counts'].get('A')}/{hold['counts'].get('B')} "
        f"zero={zero['counts'].get('A')}/{zero['counts'].get('B')}")

    # A/B isolation is enforced per run by the VCD counts; here assert the
    # per-queue totals are distinct trajectories and never cross-added.
    iso_ok = (hold["counts"].get("A", {}).get("legal") == 8
              and hold["counts"].get("B", {}).get("legal") == 6
              and zero["counts"].get("A", {}).get("legal") == 8
              and zero["counts"].get("B", {}).get("legal") == 6)
    add("甲(A)8 条 / 乙(B)6 条，队列间对拍条数不串加", iso_ok,
        f"A={hold['counts'].get('A')} B={hold['counts'].get('B')}")

    return {"ok": all(c["ok"] for c in checks), "checks": checks}


def write_artifacts(results: list[dict[str, Any]], cross: dict[str, Any]) -> dict[str, Any]:
    RUNS.mkdir(parents=True, exist_ok=True)
    overall = {
        "gate": "syncfifo-06-und-hold-or-zero",
        "ok": all(r["ok"] for r in results) and cross["ok"],
        "policies": [{k: v for k, v in r.items() if k not in ("samples",)} for r in results],
        "cross_policy": cross,
    }
    (RUNS / "und_summary.json").write_text(
        json.dumps(overall, ensure_ascii=False, indent=2), encoding="utf-8")

    for r in results:
        pdir = POLICY_ROOT / r["slug"]
        pdir.mkdir(parents=True, exist_ok=True)
        report = {
            "policy": r["slug"],
            "code": r["code"],
            "label": r["label"],
            "contract": r["contract"],
            "ok": r["ok"],
            "artifacts": {"log": r["log"], "vcd": r["vcd"]},
            "counts": r["counts"],
            "checks": r["checks"],
            "vcd_crosscheck": (r.get("vcd_crosscheck") or {}).get("counts"),
        }
        (pdir / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        (pdir / "evidence.md").write_text(render_evidence(r), encoding="utf-8")

    (RUNS / "und_wave_marks.txt").write_text(render_wave_marks(results), encoding="utf-8")
    return overall


def render_evidence(r: dict[str, Any]) -> str:
    lines = [
        f"# 空读策略证据 · {r['slug']}（{r['label']}，UND_POLICY={r['code']}）",
        "",
        f"契约：{r['contract']}",
        f"结论：{'通过' if r['ok'] else '未通过'}",
        "",
        "## 门禁核对",
    ]
    for c in r["checks"]:
        lines.append(f"- [{'x' if c['ok'] else ' '}] {c['name']}" + (f" — {c['detail']}" if c["detail"] else ""))
    lines += ["", "## 空读窗逐拍采样（日志，VCD 已交叉核对）", "",
              "| 队列 | 段 | 拍序 | 时刻 | 读口字 | und_win | rd_fire | empty |",
              "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for s in r["samples"]:
        lines.append(
            f"| {s['q']} | {s['ep']} | {s['idx']} | {s['t']} | "
            f"{s['rd']:02X} | {int(s['win'])} | {int(s['fire'])} | {int(s['empty'])} |")
    lines += ["", f"日志：`{r['log']}`", f"波形：`{r['vcd']}`（含 und_win / rd_fire 标记信号）", ""]
    return "\n".join(lines)


def render_wave_marks(results: list[dict[str, Any]]) -> str:
    out = ["空读窗波形标注（由 tb_und_empty 的 UND_ESAMPLE 与 VCD 交叉生成）",
           "标记信号：und_win=1 表示 rd_en 在空态请求弹出（空读窗）；rd_fire=1 才是合法出队。",
           ""]
    for r in results:
        out.append(f"================ {r['slug']}（{r['label']}） ================")
        for q in ("A", "B"):
            ss = [s for s in r["samples"] if s["q"] == q]
            if not ss:
                continue
            out.append(f"队列 {q}：空读窗 {len(ss)} 拍")
            strip = "".join("█" if s["win"] else "·" for s in ss)
            out.append(f"  窗标记 strip: {strip}   (█=und_win 空读窗)")
            row = "  读口字: " + " ".join(f"{s['rd']:02X}" for s in ss)
            out.append(row)
            times = "  时刻  : " + " ".join(f"{s['t']:>3}" for s in ss)
            out.append(times)
        out.append("")
    return "\n".join(out)


def evaluate() -> dict[str, Any]:
    results = [evaluate_policy(p) for p in POLICIES]
    cross = cross_policy(results)
    overall = write_artifacts(results, cross)
    return overall


def view() -> dict[str, Any]:
    """Read the last written summary for the UI/API (no simulation)."""
    summary_path = RUNS / "und_summary.json"
    if not summary_path.is_file():
        return {
            "title": "空读两档",
            "summary": "尚未运行空读两档核对（请先跑 scripts/run_und.sh 或在页面触发）",
            "lines": [
                "两档：und_hold_last 粘末字 / und_drive_zero 驱零。",
                "同一空读串重放，窗内读口字必须两档相反；空读不得计入对拍条数；甲乙队列不串加。",
            ],
            "table": {"headers": ["档位", "状态"], "rows": [["und_hold_last", "待跑"], ["und_drive_zero", "待跑"]]},
            "ok": False,
        }
    overall = json.loads(summary_path.read_text(encoding="utf-8"))
    rows: list[list[str]] = []
    lines: list[str] = []
    for p in overall["policies"]:
        ca = p.get("counts", {}).get("A", {})
        cb = p.get("counts", {}).get("B", {})
        vcdc = (p.get("vcd_crosscheck") or {}).get("counts", {})
        wa = vcdc.get("A", {}) if isinstance(vcdc, dict) else {}
        wb = vcdc.get("B", {}) if isinstance(vcdc, dict) else {}
        rows.append([
            p["slug"],
            "通过" if p["ok"] else "失败",
            f"A:{ca.get('empty','?')}拍 / B:{cb.get('empty','?')}拍",
            f"A合法{ca.get('legal','?')} B合法{cb.get('legal','?')}",
            f"VCD火拍 A:{wa.get('fire_edges','?')} B:{wb.get('fire_edges','?')}",
            "一致" if p["ok"] else "不一致",
        ])
        lines.append(f"{p['label']}（{p['slug']}）：{'通过' if p['ok'] else '未通过'} — {p['contract']}")
    cp_ok = overall.get("cross_policy", {}).get("ok", False)
    lines.append(f"两档相反/同轨迹/条数一致/甲乙隔离：{'通过' if cp_ok else '未通过'}")
    return {
        "title": "空读两档",
        "summary": "粘末字与驱零两档在同一空读串上相反，条数与波形对外一致"
                   if overall["ok"] else "空读两档核对未通过",
        "lines": lines,
        "table": {
            "headers": ["档位", "结论", "空读窗拍数", "总评出队条数(甲/乙)", "VCD合法火拍", "波形核对"],
            "rows": rows,
        },
        "ok": bool(overall["ok"]),
        "report": "空读两档总评\n" + "\n".join(lines) + ("\n总评：通过" if overall["ok"] else "\n总评：未通过"),
    }


def run_gate(timeout: int = 240) -> dict[str, Any]:
    """Run scripts/run_und.sh (which simulates both policies and evaluates)."""
    script = ROOT / "scripts" / "run_und.sh"
    RUNS.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(["sh", str(script)], cwd=str(ROOT),
                          capture_output=True, text=True, timeout=timeout)
    log = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    (RUNS / "und_gate.log").write_text(log, encoding="utf-8")
    if proc.returncode != 0:
        tail = [ln for ln in log.splitlines() if ln.strip()][-18:]
        return {
            "title": "空读两档",
            "summary": "空读两档仿真/核对脚本未通过",
            "lines": tail or ["（无输出）"],
            "table": {"headers": ["项", "结果"], "rows": [["run_und.sh", "失败"]]},
            "ok": False,
            "log": log,
        }
    evaluate()
    return view()


def main(argv: list[str]) -> int:
    if "--evaluate" in argv:
        overall = evaluate()
        v = view()
        print(v["summary"])
        for ln in v["lines"]:
            print(" -", ln)
        print("UND_GATE", "PASS" if overall["ok"] else "FAIL")
        return 0 if overall["ok"] else 1
    print("usage: python3 harness/undflow.py --evaluate")
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
