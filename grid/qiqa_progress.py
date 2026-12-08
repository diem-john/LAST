"""Shared opt-in instrumentation for QIQA experiments.

Only completed work increments counters. Libraries are quiet by default.
CLI runners enable progress unless --no-progress is supplied.
"""

class SilentBar:
    def __enter__(self):
        return self
    def __exit__(self, *args):
        self.close()
    def update(self, n=1):
        pass
    def set_description_str(self, *args, **kwargs):
        pass
    def set_postfix_str(self, *args, **kwargs):
        pass
    def close(self):
        pass


def progress_bar(total, desc, *, enabled=False, position=0, unit="it", leave=False):
    if not enabled:
        return SilentBar()
    try:
        from tqdm import tqdm
    except ImportError as exc:
        raise RuntimeError("Progress reporting requires tqdm: python -m pip install tqdm; alternatively use --no-progress") from exc
    return tqdm(total=total, desc=desc, position=position, unit=unit,
                dynamic_ncols=True, mininterval=.25, leave=leave)


def shot_batches(shots, chunk_size=None):
    """Yield exact batch sizes, including a shorter final batch."""
    if shots < 1 or (chunk_size is not None and chunk_size < 1):
        raise ValueError("Shot counts and chunk size must be positive")
    size=chunk_size or shots
    for start in range(0,shots,size):
        yield min(size,shots-start)
