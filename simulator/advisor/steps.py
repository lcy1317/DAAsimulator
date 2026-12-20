"""Time increments shared by policy search and independent payout replay."""
from ..daa import EpochDAA


def stride(daa, warmup, blocks):
    # Crossing decisions depend only on difficulty. It cannot change inside
    # an epoch, so whole aligned periods can be sampled in one operation.
    if isinstance(daa, EpochDAA) and not (warmup % daa.window or blocks % daa.window):
        return daa.window
    return 1


def advance(daa, rng, q, total_hash, tau, count):
    """Return elapsed seconds and new implied rate. Pair shocks across policies."""
    shape = (len(q), 1)
    if count == 1:
        dt = rng.standard_exponential(shape) * tau * q / total_hash
        return dt, daa.next_difficulties(q * tau, dt, tau) / tau
    # The measured span is a sum of exponentials at fixed work and hash rate.
    # Bitcoin still spends time and earns revenue on the first block.
    scale = tau * q / total_hash
    span = rng.standard_gamma(count - int(daa.skip_first), shape) * scale
    elapsed = span + rng.standard_exponential(shape) * scale if daa.skip_first else span
    return elapsed, daa.retarget(q * tau, span, tau) / tau
