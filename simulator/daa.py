from __future__ import annotations

import math
from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass
from typing import Deque


def _require_positive(value: float, name: str) -> None:
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be positive.")


def _clip(value: float, lower: float, upper: float) -> float:
    if lower > upper:
        raise ValueError("lower bound cannot exceed upper bound.")
    return min(max(value, lower), upper)


class DAA(ABC):
    def threshold_scale(self, tau: float) -> float:
        """Estimate the implied/physical hash-rate ratio for placing default thresholds."""
        return 1.0

    @property
    @abstractmethod
    def name(self) -> str:
        raise NotImplementedError

    @abstractmethod
    def reset(self, initial_difficulty: float) -> None:
        raise NotImplementedError

    @abstractmethod
    def next_difficulty(self, difficulty: float, block_interval: float, tau: float) -> float:
        raise NotImplementedError


@dataclass
class ASERTDAA(DAA):
    tau_half: float = 1800.0
    min_factor: float = 1e-6
    max_factor: float = 1e6

    @property
    def name(self) -> str:
        return "asert"

    def reset(self, initial_difficulty: float) -> None:
        return None

    def next_difficulty(self, difficulty: float, block_interval: float, tau: float) -> float:
        _require_positive(difficulty, "difficulty")
        _require_positive(tau, "tau")
        _require_positive(self.tau_half, "tau_half")

        # This is the per-block recursive form of anchor-based ASERT.
        # Expanding D_{n+1} = D_n * 2^((T - dt_n) / H) over k blocks yields
        # D_{a+k} = D_a * 2^((k*T - sum(dt)) / H), which matches the usual
        # closed-form ASERT difficulty equation relative to an anchor block.
        # The equivalence is exact as long as the per-step factor is not clipped.
        factor = math.pow(2.0, (float(tau) - float(block_interval)) / float(self.tau_half))
        factor = min(max(factor, self.min_factor), self.max_factor)
        return float(difficulty * factor)

    def next_difficulties(self, difficulty, block_interval, tau: float):
        """Same update as next_difficulty for independent NumPy paths."""
        import numpy as np
        _require_positive(tau, "tau")
        _require_positive(self.tau_half, "tau_half")
        factor = np.exp2((tau - block_interval) / self.tau_half)
        return difficulty * np.clip(factor, self.min_factor, self.max_factor)


@dataclass
class EpochDAA(DAA):
    window: int = 2016
    min_timespan_factor: float = 0.25
    max_timespan_factor: float = 4.0
    _elapsed: float = 0.0
    _height: int = 0
    skip_first = False

    @property
    def name(self) -> str:
        return "epoch"

    def reset(self, initial_difficulty: float) -> None:
        _require_positive(initial_difficulty, "initial_difficulty")
        self._elapsed = 0.0
        self._height = 0

    def _accumulate(self, block_interval, tau):
        _require_positive(tau, "tau")
        if self.window <= int(self.skip_first):
            raise ValueError("Invalid epoch length.")
        if not 0 < self.min_timespan_factor <= self.max_timespan_factor:
            raise ValueError("Invalid timespan limits.")
        if self._height or not self.skip_first:
            self._elapsed = self._elapsed + block_interval
        self._height += 1
        if self._height < self.window:
            return None
        span = self._elapsed
        self._height, self._elapsed = 0, 0.0
        return span

    def next_difficulty(self, difficulty: float, block_interval: float, tau: float) -> float:
        _require_positive(difficulty, "difficulty")
        observed = self._accumulate(float(block_interval), tau)
        if observed is None or (observed <= 0 and not self.skip_first):
            return float(difficulty)
        target = self.window * float(tau)
        observed = _clip(observed, self.min_timespan_factor * target, self.max_timespan_factor * target)
        return float(difficulty * target / observed)

    def next_difficulties(self, difficulty, block_interval, tau):
        observed = self._accumulate(block_interval, tau)
        if observed is None:
            return difficulty
        return self.retarget(difficulty, observed, tau)

    def retarget(self, difficulty, observed, tau):
        """Retarget a batch given the measured span of a whole period."""
        import numpy as np
        target = self.window * float(tau)
        bounded = np.clip(observed, self.min_timespan_factor * target, self.max_timespan_factor * target)
        result = difficulty * target / bounded
        return result if self.skip_first else np.where(observed > 0, result, difficulty)


class BitcoinDAA(EpochDAA):
    """Block one starts a fresh mainnet period. Its timestamp is the first endpoint."""
    skip_first = True
    name = "bitcoin"


@dataclass
class LWMAv2DAA(DAA):
    window: int = 70
    adjust: float = 0.998
    min_lwma_divisor: float = 20.0
    min_solvetime_factor: float = -7.0
    max_solvetime_factor: float = 7.0
    _solvetimes: Deque[float] | None = None
    _difficulties: Deque[float] | None = None

    @property
    def name(self) -> str:
        return "lwma"

    def reset(self, initial_difficulty: float) -> None:
        _require_positive(initial_difficulty, "initial_difficulty")
        self._solvetimes = deque(maxlen=int(self.window))
        self._difficulties = deque(maxlen=int(self.window))

    def next_difficulty(self, difficulty: float, block_interval: float, tau: float) -> float:
        _require_positive(difficulty, "difficulty")
        _require_positive(tau, "tau")
        if self.window <= 0:
            raise ValueError("window must be positive.")
        if self.adjust <= 0:
            raise ValueError("adjust must be positive.")
        if self.min_lwma_divisor <= 0:
            raise ValueError("min_lwma_divisor must be positive.")
        if self.min_solvetime_factor > self.max_solvetime_factor:
            raise ValueError("min_solvetime_factor cannot exceed max_solvetime_factor.")
        if self._solvetimes is None or self._difficulties is None:
            self.reset(difficulty)

        solvetime = _clip(
            float(block_interval),
            float(self.min_solvetime_factor) * float(tau),
            float(self.max_solvetime_factor) * float(tau),
        )
        self._solvetimes.append(solvetime)
        self._difficulties.append(float(difficulty))

        count = len(self._solvetimes)
        if count <= 0:
            return float(difficulty)

        k = count * (count + 1) / 2.0
        lwma = sum((index + 1) * value for index, value in enumerate(self._solvetimes)) / k
        lwma = max(lwma, float(tau) / float(self.min_lwma_divisor))

        inv_difficulty_sum = sum(1.0 / value for value in self._difficulties)
        harmonic_mean_difficulty = (count / inv_difficulty_sum) * float(self.adjust)
        next_difficulty = harmonic_mean_difficulty * float(tau) / lwma
        return float(max(next_difficulty, 1e-12))

    def next_difficulties(self, difficulty, block_interval, tau):
        import numpy as np
        if self._solvetimes is None:
            self.reset(1.)
        self._solvetimes.append(np.clip(block_interval, self.min_solvetime_factor * tau,
                                        self.max_solvetime_factor * tau))
        self._difficulties.append(difficulty.copy())
        n = len(self._solvetimes)
        weighted = sum(i * dt for i, dt in enumerate(self._solvetimes, 1)) / (n * (n + 1) / 2)
        harmonic = n / sum(1. / d for d in self._difficulties)
        return np.maximum(harmonic * self.adjust * tau /
                          np.maximum(weighted, tau / self.min_lwma_divisor), 1e-12)


@dataclass
class EMADAA(DAA):
    window: float = 10.0
    min_factor: float = 1e-6
    max_factor: float = 1e6
    min_solvetime_factor: float = 0.0
    max_solvetime_factor: float = 10.0

    @property
    def name(self) -> str:
        return "ema"

    def reset(self, initial_difficulty: float) -> None:
        _require_positive(initial_difficulty, "initial_difficulty")
        return None

    def next_difficulty(self, difficulty: float, block_interval: float, tau: float) -> float:
        _require_positive(difficulty, "difficulty")
        _require_positive(tau, "tau")
        if self.window <= 1:
            raise ValueError("window must be greater than 1.")
        if self.min_factor <= 0 or self.max_factor <= 0:
            raise ValueError("min_factor and max_factor must be positive.")
        if self.min_factor > self.max_factor:
            raise ValueError("min_factor cannot exceed max_factor.")
        if self.min_solvetime_factor > self.max_solvetime_factor:
            raise ValueError("min_solvetime_factor cannot exceed max_solvetime_factor.")

        observed = _clip(
            float(block_interval),
            float(self.min_solvetime_factor) * float(tau),
            float(self.max_solvetime_factor) * float(tau),
        )
        error_term = 1.0 + observed / (float(tau) * float(self.window)) - 1.0 / float(self.window)
        if error_term <= 0:
            factor = self.max_factor
        else:
            factor = 1.0 / error_term
        factor = _clip(float(factor), float(self.min_factor), float(self.max_factor))
        return float(difficulty * factor)

    def next_difficulties(self, difficulty, block_interval, tau: float):
        """Vectorized counterpart of the per-block EMA update."""
        import numpy as np
        if self.window <= 1:
            raise ValueError("window must be greater than 1.")
        _require_positive(tau, "tau")
        dt = np.clip(block_interval, self.min_solvetime_factor * tau, self.max_solvetime_factor * tau)
        denominator = 1 + dt / (tau * self.window) - 1 / self.window
        factor = np.divide(1., denominator, out=np.full_like(denominator, self.max_factor),
                           where=denominator > 0)
        return difficulty * np.clip(factor, self.min_factor, self.max_factor)


@dataclass
class DigiShieldDAA(DAA):
    averaging_window: int = 17
    damping_factor: float = 4.0
    max_adjust_up: float = 0.16
    max_adjust_down: float = 0.32
    _intervals: Deque[float] | None = None
    _difficulties: Deque[float] | None = None

    @property
    def name(self) -> str:
        return "digishield"

    def reset(self, initial_difficulty: float) -> None:
        _require_positive(initial_difficulty, "initial_difficulty")
        self._intervals = deque(maxlen=int(self.averaging_window))
        self._difficulties = deque(maxlen=int(self.averaging_window))

    def next_difficulty(self, difficulty: float, block_interval: float, tau: float) -> float:
        _require_positive(difficulty, "difficulty")
        _require_positive(tau, "tau")
        if self.averaging_window <= 0:
            raise ValueError("averaging_window must be positive.")
        if self.damping_factor <= 0:
            raise ValueError("damping_factor must be positive.")
        if self.max_adjust_up < 0 or self.max_adjust_down < 0:
            raise ValueError("adjustment limits must be non-negative.")
        if self._intervals is None or self._difficulties is None:
            self.reset(difficulty)

        self._intervals.append(float(block_interval))
        self._difficulties.append(float(difficulty))
        count = len(self._intervals)
        averaging_timespan = float(count) * float(tau)
        actual_timespan = sum(self._intervals)
        damped_timespan = averaging_timespan + (actual_timespan - averaging_timespan) / float(self.damping_factor)
        bounded_timespan = _clip(
            damped_timespan,
            averaging_timespan * (1.0 - float(self.max_adjust_up)),
            averaging_timespan * (1.0 + float(self.max_adjust_down)),
        )

        # DigiShield-style retargeting averages targets, not difficulties.
        # In this simulator target is proportional to 1 / difficulty.
        mean_target = sum(1.0 / value for value in self._difficulties) / float(count)
        next_target = mean_target * bounded_timespan / averaging_timespan
        if next_target <= 0:
            return float(difficulty)
        return float(max(1.0 / next_target, 1e-12))


    def next_difficulties(self, difficulty, block_interval, tau):
        import numpy as np
        if self._intervals is None:
            self.reset(1.)
        self._intervals.append(block_interval.copy())
        self._difficulties.append(difficulty.copy())
        n = len(self._intervals)
        ratio = 1 + (sum(self._intervals) / (n * tau) - 1) / self.damping_factor
        factor = np.clip(ratio, 1 - self.max_adjust_up, 1 + self.max_adjust_down)
        return np.maximum(n / (sum(1. / d for d in self._difficulties) * factor), 1e-12)


# The simulator represents work per block in MH. Integer-work rules below
# use one hash per raw difficulty unit. Timestamp inputs are simulated seconds.
_HASHES_PER_MH = 1_000_000


@dataclass
class WTEMADAA(DAA):
    """Pearl's linear target update, expressed in reciprocal work units."""
    half_life: float = 604800.
    name = "wtema"

    def reset(self, initial_difficulty):
        _require_positive(initial_difficulty, "initial_difficulty")

    def next_difficulty(self, difficulty, block_interval, tau):
        _require_positive(difficulty, "difficulty")
        return float(self.next_difficulties(difficulty, block_interval, tau))

    def next_difficulties(self, difficulty, block_interval, tau):
        _require_positive(tau, "tau")
        if not math.isfinite(self.half_life) or self.half_life <= tau:
            raise ValueError("WTEMA time constant must exceed the target interval.")
        return difficulty / (1 + (block_interval - tau) / self.half_life)


class _BucketDAA(DAA):
    """Integer time buckets, truncated work increment and a -99 lower bound."""
    divisor = 2048
    base = 1
    minimum = 0
    maximum = math.inf
    floor_ms = 0

    def threshold_scale(self, tau):
        # For exponential intervals of mean t and bucket width b,
        # E[floor(dt / b)] = 1 / expm1(b / t). Balance that against the
        # positive increment. Ignore rare -99 clipping and absolute work floors.
        width = self.bucket_ms(tau)
        if self.floor_ms >= width:
            return 1.0
        return width / (1000 * tau * math.log1p(1 / self.base))

    def reset(self, initial_difficulty):
        _require_positive(initial_difficulty, "initial_difficulty")

    def next_difficulty(self, difficulty, block_interval, tau):
        _require_positive(difficulty, "difficulty")
        _require_positive(tau, "tau")
        work = round(difficulty * _HASHES_PER_MH)
        buckets = max(self.floor_ms, int(block_interval * 1000)) // self.bucket_ms(tau)
        delta = (work // self.divisor) * max(self.base - buckets, -99)
        return _clip(work + delta, self.minimum, self.maximum) / _HASHES_PER_MH

    def next_difficulties(self, difficulty, block_interval, tau):
        import numpy as np
        _require_positive(tau, "tau")
        work = np.rint(difficulty * _HASHES_PER_MH)
        buckets = np.floor(np.maximum(self.floor_ms, block_interval * 1000) / self.bucket_ms(tau))
        delta = np.floor(work / self.divisor) * np.maximum(self.base - buckets, -99)
        return np.clip(work + delta, self.minimum, float(self.maximum)) / _HASHES_PER_MH


class QPoWDAA(_BucketDAA):
    """Quantus QPoW. The time bucket scales with the target interval."""
    name = "qpow"
    minimum = 131072
    maximum = 2**512 - 1
    floor_ms = 500

    @staticmethod
    def bucket_ms(tau):
        return max(1, round(tau * 1000) * 10 // 12)


@dataclass
class CryptoreDAA(_BucketDAA):
    """Core Blockchain (XCB). Assume a fixed parent uncle status per scenario."""
    parent_uncles: bool = False
    name = "cryptore"
    minimum = 8192

    @property
    def base(self):
        return 2 if self.parent_uncles else 1

    @staticmethod
    def bucket_ms(tau):
        return 5000


class MoneroDAA(DAA):
    """Mature Monero chain with increasing timestamps and a steady prehistory.

    Drop the 15 newest samples and cut 60 timestamps from either end of
    the 720-block window. The two surviving endpoints span 599 intervals.
    Maintain lagged sums instead of sorting an already ordered timeline.
    """
    name = "monero"
    window, lag, cut = 720, 15, 60
    span = window - 2 * cut - 1
    delay = lag + cut
    _initial = None
    _history = None

    def reset(self, initial_difficulty):
        _require_positive(initial_difficulty, "initial_difficulty")
        self._initial = initial_difficulty
        self._history = None

    def _advance(self, difficulty, block_interval, tau):
        _require_positive(tau, "tau")
        if self._history is None:
            initial = difficulty if self._initial is None else self._initial
            self._history = deque([(initial, tau)] * (self.span + self.delay))
            self._work = initial * self.span
            self._seconds = tau * self.span
        old_work, old_time = self._history.popleft()
        new_work, new_time = self._history[-self.delay]
        self._history.append((difficulty, block_interval))
        self._work = self._work + (new_work - old_work)
        self._seconds = self._seconds + (new_time - old_time)

    def next_difficulty(self, difficulty, block_interval, tau):
        _require_positive(difficulty, "difficulty")
        self._advance(difficulty, block_interval, tau)
        return math.ceil(self._work * tau * _HASHES_PER_MH / max(self._seconds, 1)) / _HASHES_PER_MH

    def next_difficulties(self, difficulty, block_interval, tau):
        import numpy as np
        self._advance(np.copy(difficulty), np.copy(block_interval), tau)
        return np.ceil(self._work * tau * _HASHES_PER_MH / np.maximum(self._seconds, 1)) / _HASHES_PER_MH


SUPPORTED_DAA_NAMES = (
    "asert", "epoch", "lwma", "lwma-v2", "ema", "digishield",
    "bitcoin", "monero", "wtema", "qpow", "cryptore",
)


def make_daa(
    name: str,
    *,
    asert_half_life: float = 1800.0,
    epoch_window: int = 2016,
    wtema_half_life: float = 604800.,
    xcb_parent_uncles: bool = False,
    lwma_window: int = 70,
    lwma_adjust: float = 0.998,
    lwma_min_lwma_divisor: float = 20.0,
    lwma_min_solvetime_factor: float = -7.0,
    lwma_max_solvetime_factor: float = 7.0,
    ema_window: float = 10.0,
    ema_min_factor: float = 1e-6,
    ema_max_factor: float = 1e6,
    ema_min_solvetime_factor: float = 0.0,
    ema_max_solvetime_factor: float = 10.0,
    digishield_averaging_window: int = 17,
    digishield_damping_factor: float = 4.0,
    digishield_max_adjust_up: float = 0.16,
    digishield_max_adjust_down: float = 0.32,
) -> DAA:
    normalized = name.strip().lower()
    if normalized == "asert":
        return ASERTDAA(tau_half=asert_half_life)
    if normalized == "bitcoin":
        return BitcoinDAA()
    if normalized == "monero":
        return MoneroDAA()
    if normalized == "wtema":
        return WTEMADAA(half_life=wtema_half_life)
    if normalized == "qpow":
        return QPoWDAA()
    if normalized == "cryptore":
        return CryptoreDAA(parent_uncles=xcb_parent_uncles)
    if normalized == "epoch":
        return EpochDAA(window=epoch_window)
    if normalized in {"lwma", "lwma-v2", "lwma_v2"}:
        return LWMAv2DAA(
            window=lwma_window,
            adjust=lwma_adjust,
            min_lwma_divisor=lwma_min_lwma_divisor,
            min_solvetime_factor=lwma_min_solvetime_factor,
            max_solvetime_factor=lwma_max_solvetime_factor,
        )
    if normalized == "ema":
        return EMADAA(
            window=ema_window,
            min_factor=ema_min_factor,
            max_factor=ema_max_factor,
            min_solvetime_factor=ema_min_solvetime_factor,
            max_solvetime_factor=ema_max_solvetime_factor,
        )
    if normalized in {"digishield", "digi-shield", "digi_shield"}:
        return DigiShieldDAA(
            averaging_window=digishield_averaging_window,
            damping_factor=digishield_damping_factor,
            max_adjust_up=digishield_max_adjust_up,
            max_adjust_down=digishield_max_adjust_down,
        )
    raise ValueError(f"Unsupported DAA name: {name!r}")
