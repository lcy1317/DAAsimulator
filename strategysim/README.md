# ASERT 数值求解

在仓库根目录运行以下命令。仿真和数值求解共用等效算力阈值，换算关系为 `eq_hash = D / tau`，`u = h_net / eq_hash`。

```bash
python -m strategysim.scripts.main asert-theory --exit-eq-hash 150 --grid-size 600 --idle-grid-size 600
python -m strategysim.scripts.main compare --exit-eq-hash 150 --reentry-eq-hash 100 --reps 20 --blocks 5000 -j 4 --grid-size 600 --idle-grid-size 600
python -m strategysim.scripts.main optimize-thresholds --entry-min-eq-hash 105 --entry-max-eq-hash 110 --exit-min-eq-hash 130 --exit-max-eq-hash 140 --eq-hash-step 5 --grid-size 320 --idle-grid-size 320 --normalized-cost 1.2 --reward-per-block 30
```

`compare` 使用 [PulseMiningSimulator](../simulator/pulse.py) 生成持续挖矿与等待交替出现的样本。每个样本的完整周期统计量保存在 `strategysim/results/<sim-output-dir>/`，相对误差按 `(仿真值 − 理论值) / 理论值` 计算。原命令名 `compare-daasim` 仍然可用。

## 从单步核到周期收益

[theory.py](theory.py) 用指数分布模拟出块间隔对应的随机状态转移。令 `m` 为当前总算力相对于背景算力的倍数，`a = 2^(-tau/tau_half)`。当 `z <= a*u` 时，转移到不超过 `z` 的概率为零。其余情况的累积概率为

```text
F(z | u, m) = 1 - (a*u/z) ^ (m*u*tau_half / (tau*ln(2)))
```

每个网格区间的转移概率由两端的累积概率相减得到。活跃阶段与等待阶段分别用 A 和 B 表示。设 AA、BB 为阶段内的转移矩阵，AB、BA 为跨阶段转移矩阵。完整周期的转移矩阵由以下线性方程构成。

```text
(I - AA) X = AB
(I - BB) Y = BA
K = X @ Y
```

`_stationary_distribution` 从再入场阈值所在格点开始迭代，求出周期起点的平稳分布。求解器保留跨过阈值的幅度，用该分布加权各起点的期望利润和时间。长期收益率为期望周期净利润除以期望周期时长。

- `discrete_cycle_report` 返回活跃、等待和完整周期的期望区块数和时长。
- `discrete_profit_rate_report` 额外返回利润和收益率。这里的 `reward_per_block` 是活跃时提供商每个网络区块的期望奖励，等于网络区块奖励乘以提供商算力份额。
- `threshold_profit_grid` 在给定的阈值网格上比较每小时利润，并把表格和热力图写入 `strategysim/results/`。

增大半衰期或退出阈值会减小相对于格距的单步变化。若所有活跃格点都无法跨过退出边界，求解器会抛出 `UnreachableExitError`。此时应加密网格并检查收敛性。能跨过边界只说明这个离散模型存在退出路径。
