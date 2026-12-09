# 纹深（syncfifo）

同步队列器件观测台：波形仿真通过 ∧ 综合无锁存器 ∧ 读写对拍与满空灯位一致。

任务 `syncfifo-06-und-hold-or-zero` 额外要求排空后连续空读的两档相反契约：
`und_hold_last`（空读窗读口粘住最后一个合法出队字节，空读不计出队）与
`und_drive_zero`（每次空读读口全零）。两档由同一套 `tb/tb_und_empty.v`
以 `-DUND_POLICY_SEL=0/1` 各跑一遍，`harness/undflow.py` 对日志、VCD 波形与
两档差分做独立复核，产物落在 `harness/policies/<slug>/report.json`、
`evidence.md` 与 `data/runs/und_summary.json`。

## 目录

- `rtl/` 器件与参数头（存储体、指针、灯位、顶层、空读策略）
- `tb/` 主激励 + 水位刻度激励 + 空读两档激励
- `scripts/` 仿真 / 综合 / 刻度 / 空读两档脚本
- `harness/` 合取门禁、日志与 VCD 解析、空读两档复核
- `backend/` 控制面（只回摘要字段）
- `frontend/` 中文观测页
- `data/fixtures/` 水位真值与用例名
- `data/runs/` 运行日志（挂载卷）
- `harness/policies/` 各策略档位的报告与证据

## 起栈

```bash
docker compose up -d --build
```

- 观测页 http://127.0.0.1:9800
- 控制面 http://127.0.0.1:14800/api/health

## 门禁脚本

```bash
sh scripts/run_sim.sh     # 主对拍 6 场景 + 水位刻度 17 步
sh scripts/run_synth.sh   # Yosys 综合 + 锁存器标记 grep
sh scripts/run_und.sh     # 空读两档双跑 + 日志/VCD/差分复核（退出码即门禁）
```

控制面新增 `GET /api/und`（读上次结论）与 `POST /api/und`（重跑两档）；
合取总评 `POST /api/suite` 现在也把“空读两档”计入总评。

## 导航

器件一览 · 波形节选 · 读写对拍 · 空读两档 · 满空灯位 · 水位刻度 · 综合体检 · 合取总评 · 对照说明

