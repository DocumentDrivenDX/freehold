# Qwen4 router capacity

The deployment configuration now specifies **3** concurrent requests for
the RTX 3090 Ti and **1** for the RTX 5090 Laptop. The prior acceptance
test reached 4 and 8 respectively. Its throughput threshold measured
decode after the first token and allowed the laptop to build a queue inside
the engine.

The running laptop engine advertises one sequence and a 131,072-token KV
pool. The saved timings likewise show each response completing before the
next begins. A single request had the best measured long-prompt aggregate
throughput at 75.9 tokens/sec and a 3.87 s first token. At two simultaneous
requests, throughput dropped to 74.1 with a 9.14 s worst first token. Eight
were slower again at 70.9 with 42.16 s worst first token. Four short
requests peaked at 418.8 versus 403.7 alone, a small gain on that wave with
higher latency.

The desktop engine advertises 16 sequences against one 458,752-token KV
pool. Three slots leave at least 90,112 tokens of margin even budgeting
114,688 prompt and another 8,192 output per slot. Four such reservations
would exceed the pool. The slot maximum and shared pool are distinct.
[QEngine dynamic slots](https://github.com/bpx03/QEngine#conversations-at-once-dynamic-slots)

One wave per prompt size and concurrency ran through the router with the
target GPU reserved for the benchmark. Each stream had a unique input prefix
and a 384-token output cap. Long inputs used about 36.7K prompt tokens.
Time to first token includes prefill. Per-request decode rates measure the
interval between the first and last generated chunks. Aggregate throughput
includes prefill and divides completed output tokens by elapsed time from
request start to last completed output. GPU memory is peak observed use.

| GPU | Requests | Prompt | TTFT median / max (s) | Decode range (tokens/s) | Aggregate (tokens/s) | GPU peak (MiB) | Result |
| --- | ---: | --- | ---: | ---: | ---: | ---: | --- |
| RTX 3090 Ti | 1 | short | 0.06 / 0.06 | 507.2 | 472.7 | 23,707 | Pass |
| RTX 3090 Ti | 1 | long | 5.36 / 5.36 | 316.5 | 58.5 | 23,747 | Pass |
| RTX 3090 Ti | 2 | short | 0.09 / 0.11 | 250.0–251.2 | 470.1 | 23,767 | Pass |
| RTX 3090 Ti | 2 | long | 9.57 / 13.23 | 128.1–317.8 | 53.2 | 23,789 | Pass |
| RTX 3090 Ti | 4 | short | 0.13 / 0.20 | 169.8–174.0 | 639.6 | 23,795 | Pass |
| RTX 3090 Ti | 4 | long | 17.40 / 28.99 | 60.1–364.5 | 51.1 | 23,801 | Pass |
| RTX 3090 Ti | 8 | short | 0.28 / 0.51 | 106.8–114.0 | 793.9 | 23,801 | Pass |
| RTX 3090 Ti | 8 | long | 25.42 / 46.26 | 24.3–89.9 | 45.6 | 23,803 | 2 × TimeoutError, decode below 60 |
| RTX 5090 Laptop | 1 | short | 0.05 / 0.05 | 423.5 | 403.7 | 22,662 | Pass |
| RTX 5090 Laptop | 1 | long | 3.87 / 3.87 | 320.9 | 75.9 | 22,668 | Pass |
| RTX 5090 Laptop | 2 | short | 0.50 / 0.94 | 335.5–452.1 | 368.5 | 22,668 | Pass |
| RTX 5090 Laptop | 2 | long | 6.66 / 9.14 | 314.3–329.1 | 74.1 | 22,668 | Pass |
| RTX 5090 Laptop | 4 | short | 1.46 / 2.91 | 340.9–504.0 | 418.8 | 22,668 | Pass |
| RTX 5090 Laptop | 4 | long | 12.32 / 19.96 | 289.5–346.6 | 72.2 | 22,668 | Pass |
| RTX 5090 Laptop | 8 | short | 3.25 / 6.47 | 335.6–459.5 | 403.6 | 22,668 | Pass |
| RTX 5090 Laptop | 8 | long | 23.53 / 42.16 | 283.9–322.6 | 70.9 | 22,668 | Pass |

The benchmark client used a 50-second read deadline. Rows with errors report
the measured time to first token and decode rates of completed requests.
The long high-concurrency runs on the desktop GPU had a bounded retained
telemetry window, so their memory values are sampled peaks.

Repeat with [the load benchmark](load_benchmark.py) and the procedure in
[the runbook](README.md#measure-concurrent-capacity).
