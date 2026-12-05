# Harness (sanitized)

The scripts used by this lab. Absolute paths are replaced by `/path/to/bench` (the harness root)
and `/path/to/rein-checkout`.

Not included:
- `tasks/`: requirements, hidden tests and env files are product content or secrets;
- `logs/` and transcripts;
- the sandbox clones;
- `bin/l2_audit_setup.sh`, which applies the seeded defects by editing product code lines. EXPERIMENTS.md describes the seeds.

So the scripts document the method; they are not runnable as they stand.

| folder | what it holds |
|---|---|
| `bin/` | the run driver (`bench_run.sh`), the headless launcher on the benchmark account with its quota brake (`cl`), certification (`certify.sh`), the contamination audit (`audit.py`), the level 2 audit and blind review runners, and the prompt builder (`build_prompt.py`), whose arm texts match ARCHITECTURES.md |
| `harness/` | metrics, the idle detector, contention capture, aggregation and the RAW-METRICS renderer, with their tests |
| `shims/` | the `docker` shim, which neutralises the suite container, and the `rein` shim, which refuses REIN outside arm D |
| `l2/` | the level 2 experiments: audit scoring, the CI and coverage replay, and the integration tier |
