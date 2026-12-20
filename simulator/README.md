# simulator

`simulator` 提供逐块仿真、策略切换和收益统计。

## 目标

- 支持默认的脉冲挖矿策略和自定义的进退场函数
- 支持可插拔 DAA
- 统一使用 `eq_hash = D / tau` 作为外部阈值口径
- 输出周期收益、净收益、active/idle 周期和绘图轨迹

## 选择网络或自定义算法

在 DAAsimulator 根目录运行以下命令。`simulator.main` 用于逐块实验，`simulator.advisor` 使用同一组预设生成英文收益报告、H_in / H_out 表和热力图。

```bash
python -m simulator.main --list-networks
python -m simulator.main --network quantus --reps 4 --blocks 50000 -j 2 --csv
python -m simulator.main --daa wtema --tau 194 --wtema-half-life 604800 --reps 2 --blocks 50000 -j 1
python -m simulator.advisor --network bitcoin --background 100 --current 100 --reward-usd 100 --capacity 80 --loads 40 80 --pool-pct 2 --unit-cost 3 --minutes 30 --out results/advisor/bitcoin-example
```

| `--network` | 算法 | 间隔 | 关键参数 |
|---|---|---:|---|
| `quantus` | QPoW | 12 s | 10 s 分档，最短计时 500 ms，难度增量除数 2,048 |
| `pearl` | WTEMA | 194 s | 时间常数 604,800 s，每块更新目标值 |
| `bitcoin` / `btc` | Bitcoin 周期调整 | 600 s | 每 2,016 块按首尾时间戳之差调整，跨度为 2,015 个间隔，比例限制为 0.25 到 4 |
| `monero` / `xmr` | Monero 滑动窗口 | 120 s | 滞后 15 块，窗口 720，两端各裁剪 60，实际跨度 599 个间隔 |
| `kryvon` | ASERT | 60 s | 从高度 10,626 起的规则，半衰期 1,800 s |
| `xcb` / `core` | Cryptore | 7 s 参考值 | 5 s 分档，除数 2,048，默认父块无叔块。`--xcb-parent-uncles` 模拟每个父块都包含叔块 |
| `bch` | ASERT | 600 s | 半衰期 172,800 s |

- `--network` 自动设置算法和间隔。要修改参数，请单独使用 `--daa`、`--tau` 和对应选项。原通用 `epoch` 默认统计 2,016 个间隔。其余原有算法为 `asert`、`ema`、`lwma`（别名 `lwma-v2`）及 `digishield`。详见[参数与源码](../README.md#network-rules-and-sources)。
- 预设使用公开代码中的难度规则，收益示例中的算力和美元数据均为假设值。`--network bch` 读取手动输入，`--project bch` 才请求 BCH 实时数据。`--snapshot` 可离线回放保存的市场参数。`--threshold-grid` 仅用于 ASERT 稳态积分，其他算法默认使用蒙特卡洛网格。
- 仿真以单调递增的连续时间采样，在每个块完成后更新下一块的难度。Bitcoin 从周期起点开始，Monero 按初始难度和目标间隔填充历史。Bitcoin 和 Pearl 省略紧凑目标舍入和绝对上限。Kryvon 采用局部锚点。Kryvon 与 XCB 原链使用候选块时间戳，模型将该更新作用于下一块。结果适用于策略比较，不用于校验区块。
- 当算力单位为 MH/s 时，工作量 `D` 的单位为 MH。选用预设时，默认入场和退出门限分别按背景算力、背景加一半峰值算力对应的感知算力设置。QPoW 与 Cryptore 按分档规则估计该换算关系。背景为 100 MH/s 时，Quantus 默认入场约 120.22 MH/s。手动指定的门限始终按 `D/τ` 解读。检查 `cycle_completion_rate`，无完整周期时不能据此比较周期收益。

## 快速运行

从仓库根目录运行以下命令。自定义策略示例见[使用说明](../README.md)，ASERT 数值求解见[理论模块](../strategysim/README.md)。

```bash
python -m simulator.main --daa asert --tau 60 --asert-half-life 1800 --h-net 100 --h-csp 100 --entry-eq-hash 100 --exit-eq-hash 150 --reentry-eq-hash 100 --cost-multiplier 1.0 --reps 1000 --blocks 50000 --csv --output-dir pulse_100_150
```

输出内容：

- `pulse_cycle_per_run.csv`
- `pulse_cycle_trace.csv`

这里需要特别注意：

- `reps`
  - 独立启动多少次仿真 run
- `blocks`
  - 每个 run 连续模拟多少个区块

也就是说：

- 单次 run 不会在第一个 `active -> exit -> idle -> reentry` 周期完成后立即停止
- 只要还没达到 `blocks`，仿真就会继续运行，并在同一个 run 里经历后续多个周期
- `pulse_cycle_per_run.csv` 里的周期指标，是该 run 内所有已完成周期的平均值
- run 末尾如果停在一个未完成周期中，这段残缺周期不会计入任何 `active_*`、`idle_*`、`cycle_*` 收益或周期统计

其中轨迹文件包含：

- `t` 轴对应的 `start_time` / `end_time`
- 网络哈希 `network_hash`
- 难度 `difficulty_before` / `difficulty_after`
- 等效算力 `eq_hash_before` / `eq_hash_after`
- 理论变量 `u_before` / `u_after`

## 统一建模口径

本目录统一采用下面的定义：

- 难度 `D`
  - 挖出下一个区块所需的期望 hash 次数
- 目标区块时间 `tau`
  - DAA 的目标出块间隔，单位是秒
- 等效算力 `eq_hash`
  - 定义为 `eq_hash = D / tau`
  - 这是本目录对外统一使用的阈值口径
- 理论变量 `u`
  - 定义为 `u = h_net / eq_hash = tau * h_net / D`
  - 用于和 `strategysim` 的数值结果对照
- 背景网络算力 `h_net`
  - 不包含 CSP 时的网络算力
- CSP 算力 `h_csp`
  - CSP 自己持有的算力
- active 总算力 `h_active`
  - 定义为 `h_active = h_net + h_csp`

## 成本与收益表征

### 时间基线

本目录只使用一套默认计量口径：

- 单位时间链上总产出固定为 `1`
- 因而单块奖励直接定义为 `tau`
- 即 `block_reward = tau`

### 正常状态下的 CSP 收益

在这套默认口径下：

- CSP 正常持续参与时的单块期望毛收益为
  - `normal_csp_reward_per_block = tau * h_csp / (h_net + h_csp)`
- CSP 正常持续参与时的单位时间基准收益率为
  - `normal_csp_baseline_revenue_rate = h_csp / (h_net + h_csp)`
- 这个量就是不同 case 下用于比较收益倍率的基准线
- 因而
  - `normal_csp_baseline_revenue_multiple = 1`

### 成本系数 `cost_multiplier`

本实现现在把成本定义在“正常 CSP 单位时间基准收益率”这一层：

- `cost_multiplier = c`

表示：

- CSP active 时的单位时间成本率，是正常持续挖矿单位时间基准收益率的 `c` 倍

因此：

- `c = 1`
  - 表示成本率恰好等于正常持续挖矿的基准收益率
- `c > 1`
  - 表示成本率高于基准收益率
- `c < 1`
  - 表示成本率低于基准收益率

对应的实际量为：

- `cost_rate_when_active = cost_multiplier * normal_csp_baseline_revenue_rate`
- `cost_per_hash_per_sec = cost_rate_when_active / h_csp`

### 正常持续挖矿的净收益

如果 CSP 始终持续参与挖矿，则其单位时间净收益率为：

- `always_on_net_profit_rate = (1 - cost_multiplier) * normal_csp_baseline_revenue_rate`

对应的归一化净收益倍数为：

- `always_on_net_profit_multiple = 1 - cost_multiplier`

特别地：

- 当 `cost_multiplier = 1` 时
  - 正常持续挖矿的基准净收益倍数为 `0`
  - 正常持续挖矿的长期总净收益率也为 `0`

## 输出参数说明

下面说明 `pulse_cycle_per_run.csv` 和对比表里常见的输出字段。

### run 与 cycle 的区别

- 一个 `run`
  - 指一次独立仿真启动，对应一个随机种子，连续运行 `blocks` 个区块
- 一个 `cycle`
  - 指一次完整的 `active -> exit -> idle -> reentry`

当前输出文件中的每一行对应一个 `run`。

其中：

- `completed_cycles`
  - 是这个 run 内完成了多少个完整周期
- 绝大多数以 `active_*`、`idle_*`、`cycle_*` 命名的字段
  - 都表示该 run 内“已完成周期的平均值”
- 未完成的尾部周期
  - 明确忽略，不参与这些字段的统计
- 因此它们仍然可以和 `strategysim` 的单周期理论结果做对照

### 场景参数与派生量

- `tau`
  - 含义：目标区块时间
  - 单位：秒
  - 计算：输入参数
- `h_net`
  - 含义：背景网络算力
  - 单位：算力单位
  - 计算：输入参数
- `h_csp`
  - 含义：CSP 持有算力
  - 单位：算力单位
  - 计算：输入参数
- `h_active`
  - 含义：CSP 参与时网络总算力
  - 单位：算力单位
  - 计算：`h_net + h_csp`
- `network_revenue_rate`
  - 含义：整条链每秒总产出
  - 单位：收益单位 / 秒
  - 取值：固定为 `1`
- `block_reward`
  - 含义：单块奖励
  - 单位：收益单位
  - 计算：`tau`
- `unit_hash_revenue_rate`
  - 含义：正常 active 网络中，每单位 hash/s 的单位时间收益
  - 单位：收益单位 / (算力单位 * 秒)
  - 计算：`1 / h_active`
- `entry_eq_hash`
  - 含义：进入挖矿阈值
  - 单位：算力单位
  - 每次仿真从 `eq_hash = entry_eq_hash` 开始，首块处于活跃状态。
- `exit_eq_hash`
  - 含义：退出挖矿阈值
  - 单位：算力单位
  - 规则：当 `eq_hash >= exit_eq_hash` 时退出
- `reentry_eq_hash`
  - 含义：退出后的重新进入阈值
  - 单位：算力单位
  - 规则：当退出后 `eq_hash < reentry_eq_hash` 时重新进入
  - 默认：若未显式给出，则默认等于 `entry_eq_hash`
- `entry_u`
  - 含义：进入阈值对应的理论变量
  - 单位：无量纲
  - 计算：`h_net / entry_eq_hash`
- `exit_u`
  - 含义：退出阈值对应的理论变量
  - 单位：无量纲
  - 计算：`h_net / exit_eq_hash`
- `reentry_u`
  - 含义：重新进入阈值对应的理论变量
  - 单位：无量纲
  - 计算：`h_net / reentry_eq_hash`
- `normal_csp_reward_per_block`
  - 含义：正常持续挖矿时 CSP 的单块期望毛收益
  - 单位：收益单位
  - 计算：`tau * h_csp / h_active`
- `normal_csp_baseline_revenue_rate`
  - 含义：正常持续挖矿时 CSP 的单位时间基准收益率
  - 单位：收益单位 / 秒
  - 计算：`h_csp / h_active`
- `normal_csp_baseline_revenue_multiple`
  - 含义：正常持续挖矿的基准收益倍数
  - 单位：无量纲
  - 取值：固定为 `1`
- `cost_multiplier`
  - 含义：active 成本率相对正常持续挖矿基准收益率的倍数
  - 单位：无量纲
  - 计算：输入参数
- `cost_rate_multiple`
  - 含义：成本率倍数
  - 单位：无量纲
  - 计算：与 `cost_multiplier` 相同
- `cost_rate_when_active`
  - 含义：CSP active 时的单位时间总成本率
  - 单位：收益单位 / 秒
  - 计算：`cost_multiplier * normal_csp_baseline_revenue_rate`
- `cost_per_hash_per_sec`
  - 含义：每单位 hash 每秒成本
  - 单位：收益单位 / (算力单位 * 秒)
  - 计算：`cost_rate_when_active / h_csp`
- `always_on_net_profit_rate`
  - 含义：CSP 始终挖矿时的长期单位时间净收益率
  - 单位：收益单位 / 秒
  - 计算：`(1 - cost_multiplier) * normal_csp_baseline_revenue_rate`
- `always_on_net_profit_multiple`
  - 含义：CSP 始终挖矿时的长期净收益倍数，相对正常持续挖矿基准
  - 单位：无量纲
  - 计算：`1 - cost_multiplier`
- `entry_revenue_multiple`
  - 含义：在进入阈值处，active 时单位时间收益相对正常持续挖矿基准收益的倍数
  - 单位：无量纲
  - 计算：`h_active / entry_eq_hash`
- `exit_revenue_multiple`
  - 含义：在退出阈值处，active 时单位时间收益相对正常持续挖矿基准收益的倍数
  - 单位：无量纲
  - 计算：`h_active / exit_eq_hash`

### 单次运行输出字段

- `seed`
  - 含义：该次 Monte Carlo 样本使用的随机种子
  - 单位：整数
- `completed_cycles`
  - 含义：该次 run 内完成的完整周期数
  - 单位：个
- `simulated_blocks`
  - 含义：该次 run 实际连续模拟的区块数
  - 单位：块
  - 计算：通常等于输入的 `blocks`
- `simulated_time`
  - 含义：该次 run 的总运行时间
  - 单位：秒
  - 计算：该 run 全部区块间隔的总和
- `total_active_blocks`
  - 含义：该次 run 内所有已完成周期的 active 块数总和
  - 单位：块
- `total_active_time`
  - 含义：该次 run 内所有已完成周期的 active 时间总和
  - 单位：秒
- `total_active_reward`
  - 含义：该次 run 内所有已完成周期的 active 毛收益总和
  - 单位：收益单位
- `total_active_cost`
  - 含义：该次 run 内所有已完成周期的 active 成本总和
  - 单位：收益单位
- `total_idle_blocks`
  - 含义：该次 run 内所有已完成周期的 idle 块数总和
  - 单位：块
- `total_idle_time`
  - 含义：该次 run 内所有已完成周期的 idle 时间总和
  - 单位：秒
- `active_blocks`
  - 含义：该次 run 内，单个完整周期平均的 active 块数
  - 单位：块
  - 计算：`total_active_blocks / completed_cycles`
- `active_time`
  - 含义：该次 run 内，单个完整周期平均的 active 时间
  - 单位：秒
  - 计算：`total_active_time / completed_cycles`
- `active_reward`
  - 含义：该次 run 内，单个完整周期平均的 active 毛收益
  - 单位：收益单位
  - 计算：`total_active_reward / completed_cycles`
- `active_cost`
  - 含义：该次 run 内，单个完整周期平均的 active 成本
  - 单位：收益单位
  - 计算：`total_active_cost / completed_cycles`
- `active_profit`
  - 含义：该次 run 内，单个完整周期平均的 active 净收益
  - 单位：收益单位
  - 计算：`active_reward - active_cost`
- `idle_blocks`
  - 含义：该次 run 内，单个完整周期平均的 idle 块数
  - 单位：块
  - 计算：`total_idle_blocks / completed_cycles`
- `idle_time`
  - 含义：该次 run 内，单个完整周期平均的 idle 时间
  - 单位：秒
  - 计算：`total_idle_time / completed_cycles`
- `cycle_blocks`
  - 含义：该次 run 内，单个完整周期平均的总块数
  - 单位：块
  - 计算：`active_blocks + idle_blocks`
- `cycle_time`
  - 含义：该次 run 内，单个完整周期平均的总时间
  - 单位：秒
  - 计算：`active_time + idle_time`
- `duty_cycle`
  - 含义：该次 run 内，单个完整周期平均的 active 时间占比
  - 单位：无量纲
  - 计算：`active_time / cycle_time`
- `exit_eq_hash`
  - 含义：该次 run 内，单个完整周期平均的退出等效算力落点
  - 单位：算力单位
  - 统计各次退出时越过阈值后实际落点的平均值
  - 计算：`(sum of exit_difficulty) / completed_cycles / tau`
- `reentry_eq_hash`
  - 含义：该次 run 内，单个完整周期平均的重新进入等效算力落点
  - 单位：算力单位
  - 统计各次重新进入时越过阈值后实际落点的平均值
  - 计算：`(sum of reentry_difficulty) / completed_cycles / tau`
- `gross_revenue_multiple`
  - 含义：只看 active 阶段时，平均单位时间毛收益相对正常持续挖矿基准收益的倍数
  - 单位：无量纲
  - 计算：`active_reward / (normal_csp_baseline_revenue_rate * active_time)`
- `net_revenue_multiple`
  - 含义：只看 active 阶段时，平均单位时间净收益相对正常持续挖矿基准收益的倍数
  - 单位：无量纲
  - 计算：`active_profit / (normal_csp_baseline_revenue_rate * active_time)`
- `cycle_gross_revenue_multiple`
  - 含义：把 idle 时间也算上后，完整周期平均单位时间毛收益相对正常持续挖矿基准收益的倍数
  - 单位：无量纲
  - 计算：`active_reward / (normal_csp_baseline_revenue_rate * cycle_time)`
- `cycle_net_revenue_multiple`
  - 含义：把 idle 时间也算上后，完整周期平均单位时间净收益相对正常持续挖矿基准收益的倍数
  - 单位：无量纲
  - 计算：`active_profit / (normal_csp_baseline_revenue_rate * cycle_time)`
- `excess_cycle_net_multiple`
  - 含义：完整周期净收益率相对“正常持续挖矿净收益率”的超额倍数
  - 单位：无量纲
  - 计算：`cycle_net_revenue_multiple - (1 - cost_multiplier)`
- `profit_rate_per_hour`
  - 含义：完整周期平均净收益率，按每小时表示
  - 单位：收益单位 / 小时
  - 计算：`3600 * active_profit / cycle_time`
- `excess_profit_rate_per_hour`
  - 含义：完整周期平均净收益率相对正常持续挖矿净收益率的每小时超额部分
  - 单位：收益单位 / 小时
  - 计算：`3600 * (active_profit / cycle_time - always_on_net_profit_rate)`
- `profit_multiple`
  - 含义：该周期净收益相对 active 成本的倍数
  - 单位：无量纲
  - 计算：`active_profit / active_cost`
- `cycle_complete`
  - 含义：该次 run 是否至少完成了一个完整周期
  - 单位：布尔值，CSV 中记为 `0/1`

### 统计输出字段

命令行输出和对比脚本会进一步给每个指标生成统计量：

- `mean`
  - 含义：多次 Monte Carlo 仿真的样本均值
- `std`
  - 含义：多次 Monte Carlo 仿真的样本标准差
- `ci95_low`
  - 含义：95% 置信区间下界
- `ci95_high`
  - 含义：95% 置信区间上界
- `cycle_completion_rate`
  - 含义：在所有 runs 中，至少完成一个完整周期的比例

## 轨迹文件字段

`pulse_cycle_trace.csv` 用于绘图，每一行对应一次区块更新。

- `height`
  - 当前块编号
- `phase_active`
  - 是否处于 active 阶段，`1` 表示 active，`0` 表示 idle
- `active`
  - 与 `phase_active` 等价的布尔版本
- `start_time`
  - 该块开始时刻
- `end_time`
  - 该块结束时刻
- `interval`
  - 本块间隔
- `network_hash`
  - 当前块使用的总网络算力
- `difficulty_before`
  - 当前块更新前的难度
- `difficulty_after`
  - 当前块更新后的难度
- `eq_hash_before`
  - 当前块前的等效算力
- `eq_hash_after`
  - 当前块后的等效算力
- `u_before`
  - 当前块前的理论变量 `u`
- `u_after`
  - 当前块后的理论变量 `u`
- `gross_rate_multiple`
  - 当前块所在状态下的瞬时毛收益率倍数
  - active 时为 `network_hash / eq_hash_before`
  - idle 时记为 `0`
- `csp_reward`
  - 当前块 CSP 获得的奖励
- `csp_cost`
  - 当前块 CSP 产生的成本
