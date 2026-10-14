# VCSP / Market Universe direction

- Compile once, increment forever; compute unknown states once, reuse known states.
- Market Compiler: raw data -> primitive causal facts -> adaptive state/transition lattice -> compressed Universe Image.
- VCSP Runtime: vector candidate compression + sparse causal replay + primitive state machine + compiled/JIT kernel.
- State DAG: common strategy prefixes computed once; only divergent lower branches recomputed.
- State Hypercube/Lattice: StateID stores occurrences, transitions, outcome distributions, micro-state probabilities.
- Adaptive resolution: preserve fine detail near entry/stop/target/support/resistance/state changes; coarse elsewhere.
- Incremental compiler: new bars/ticks append state deltas without rebuilding history.
- Probability layer later: P(target-before-stop | current micro-state), including skipped-signal counterfactual outcomes.
- Primary optimization rule: preserve causal semantics EXACT; simplify computation before adding complex structures.
- Benchmarks: compile throughput, image size/compression, exact parity, incremental latency, query latency, cache hit rate.
