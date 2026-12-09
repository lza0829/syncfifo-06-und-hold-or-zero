# 空读策略证据 · und_hold_last（粘末字，UND_POLICY=0）

契约：empty window rd_data == last legal dequeued byte
结论：通过

## 门禁核对
- [x] 仿真横幅 UND_PASS 且无 UND_FAIL — pass=True fail_lines=0
- [x] 非空弹出逐拍对拍全部一致（对齐规则保持原样） — pops=14 mismatches=0
- [x] 队列A 总评出队条数=各段合法弹出之和（空读不计） — log=8 expected=8
- [x] 队列A 空读拍数=各空读串长度之和 — log=8 expected=8
- [x] 横幅计数与 UND_COUNT 一致（队列A） — banner={'code': 0, 'A_legal': 8, 'A_empty': 8, 'B_legal': 6, 'B_empty': 6}
- [x] 队列B 总评出队条数=各段合法弹出之和（空读不计） — log=6 expected=6
- [x] 队列B 空读拍数=各空读串长度之和 — log=6 expected=6
- [x] 横幅计数与 UND_COUNT 一致（队列B） — banner={'code': 0, 'A_legal': 8, 'A_empty': 8, 'B_legal': 6, 'B_empty': 6}
- [x] 空读窗每拍读口符合 粘末字 契约且标记/灯位正确 — samples=14 violations=0
- [x] 每条空读串采样拍数与激励长度一致（连采多拍） — episodes=4
- [x] VCD 波形独立复核：标记拍数/读口字与日志一致 — {"A": {"fire_edges": 8, "win_edges": 8, "sample_wave_mismatch": 0}, "B": {"fire_edges": 6, "win_edges": 6, "sample_wave_mismatch": 0}}
- [x] VCD 中 und_win 与 rd_fire 互斥且与空灯自洽 — marker strobes mutually exclusive

## 空读窗逐拍采样（日志，VCD 已交叉核对）

| 队列 | 段 | 拍序 | 时刻 | 读口字 | und_win | rd_fire | empty |
| --- | --- | --- | --- | --- | --- | --- | --- |
| B | 1 | 0 | 226 | 13 | 1 | 0 | 1 |
| B | 1 | 1 | 236 | 13 | 1 | 0 | 1 |
| B | 1 | 2 | 246 | 13 | 1 | 0 | 1 |
| B | 1 | 3 | 256 | 13 | 1 | 0 | 1 |
| A | 1 | 0 | 266 | C4 | 1 | 0 | 1 |
| A | 1 | 1 | 276 | C4 | 1 | 0 | 1 |
| A | 1 | 2 | 286 | C4 | 1 | 0 | 1 |
| A | 1 | 3 | 296 | C4 | 1 | 0 | 1 |
| A | 1 | 4 | 306 | C4 | 1 | 0 | 1 |
| A | 1 | 5 | 316 | C4 | 1 | 0 | 1 |
| B | 2 | 0 | 356 | 71 | 1 | 0 | 1 |
| B | 2 | 1 | 366 | 71 | 1 | 0 | 1 |
| A | 2 | 0 | 456 | E2 | 1 | 0 | 1 |
| A | 2 | 1 | 466 | E2 | 1 | 0 | 1 |

日志：`data/runs/und_hold_last.log`
波形：`data/runs/und_hold_last.vcd`（含 und_win / rd_fire 标记信号）
