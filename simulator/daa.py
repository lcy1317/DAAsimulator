from __future__ import annotations

import math
from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass
from typing import Deque


def _require_positive(value: float, name: str) -> None:
    if value <= 0:
        raise ValueError(f"{name} must be positive.")


def _clip(value: float, lower: float, upper: float) -> float:
    if lower > upper:
        raise ValueError("lower bound cannot exceed upper bound.")
    return min(max(value, lower), upper)


class DAA(ABC):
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
    _intervals: list[float] | None = None
    _height: int = 0

    @property
    def name(self) -> str:
        return "epoch"

    def reset(self, initial_difficulty: float) -> None:
        _require_positive(initial_difficulty, "initial_difficulty")
        self._intervals = []
        self._height = 0

    def next_difficulty(self, difficulty: float, block_interval: float, tau: float) -> float:
        _require_positive(difficulty, "difficulty")
        _require_positive(tau, "tau")
        if self.window <= 0:
            raise ValueError("window must be positive.")
        if self.min_timespan_factor <= 0 or self.max_timespan_factor <= 0:
            raise ValueError("timespan factors must be positive.")
        if self.min_timespan_factor > self.max_timespan_factor:
            raise ValueError("min_timespan_factor cannot exceed max_timespan_factor.")
        if self._intervals is None:
            self._intervals = []

        self._intervals.append(float(block_interval))
        self._height += 1
        if self._height % self.window != 0:
            return float(difficulty)

        observed = sum(self._intervals[-self.window:])
        target = float(self.window) * float(tau)
        if observed <= 0:
            return float(difficulty)
        observed = _clip(
            observed,
            float(self.min_timespan_factor) * target,
            float(self.max_timespan_factor) * target,
        )
        return float(difficulty * target / observed)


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


SUPPORTED_DAA_NAMES = ("asert", "epoch", "lwma", "lwma-v2", "ema", "digishield")


def make_daa(
    name: str,
    *,
    asert_half_life: float = 1800.0,
    epoch_window: int = 2016,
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
