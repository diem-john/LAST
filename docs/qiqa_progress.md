# QIQA experiment progress convention

Install the optional CLI dependency using `python -m pip install tqdm`.

All QIQA command-line runners show progress by default; `--no-progress` disables bars. Library functions remain quiet by default. Use `grid.qiqa_progress.progress_bar` in subsequent experiment implementations. Increment only on completed work, label the current state/profile/budget/method, and retain an overall counter. Avoid reporting an artificial percentage for an opaque solver call.

Noise runs expose `--noise-chunk-size` (default 16). Completed noisy shots advance the inner counter. The zero-error reference uses one call. No explicit RNG reseeding occurs between chunks; changing batch size can change the sampling stream and simulator overhead. Record the batch size and use the same setting for both mixers. A single CUDA-Q call can block until the requested chunk completes; the progress bar cannot see its internal gates or trajectories. Use a smaller chunk for debugging, not as a guarantee of faster execution. A full-sized chunk restores one call per noise condition.

COBYLA displays completed objective evaluations against its maximum evaluation budget; early convergence may legitimately end below 100%. SB displays completed particle-evolution steps. Electrical progress counts completed candidate evaluations or independent validation records, including cached validation records. Consolidation counts finished stages. Display and sampling overhead are included in elapsed wall times; disable bars for carefully controlled performance runs, without changing batching.
