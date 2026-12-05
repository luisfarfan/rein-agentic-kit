# Raw metrics

Every measured run, as computed by `harness/aggregate.py`, from the run's own files: stream logs and transcripts, certification JSONs, the engine job table and load samples. Times are seconds of wall clock on the owner's M5 Mac. Tokens are summed over the orchestrator and all its subagents. Runs marked invalid are kept but excluded from every comparison.

## Time

| run | valid | time to certified | arm | cert 1 | CI retry | recovery | cert 2 | idle in arm | active time to certified |
|---|---|---|---|---|---|---|---|---|---|
| t1-A-202612050113 | yes | 1032 | 627 | 405 | – | – | – | 0 | 1032 |
| t1-B-202612050054 | yes | 1107 | 184 | 408 | – | 134 | 381 | 0 | 1107 |
| t1-D-202612050023 | yes | 1334 | 939 | 395 | – | – | – | 0 | 1334 |
| t1-E-202612050131 | yes | 1709 | 1244 | 465 | – | – | – | 1049 | 660 |
| t3-A-202612050530 | yes | 5147 | 3899 | 352 | 358 | 184 | 354 | 0 | 5147 |
| t3-B-202612050200 | yes | 4655 | 2852 | 549 | – | 726 | 528 | 553 | 4102 |
| t3-D-202612050323 | no | 1095 | 652 | 443 | – | – | – | 0 | 1095 |
| t3-D-202612050343 | yes | 6431 | 3607 | 461 | 653 | 1029 | 681 | 0 | 6431 |
| t3-E-202612050728 | yes | 3175 | 2765 | 410 | – | – | – | 0 | 3175 |

## Outcome

| run | first certification passed | recovery round | final discriminating tests | final hidden tests | final CI | contamination audit | off protocol |
|---|---|---|---|---|---|---|---|
| t1-A-202612050113 | yes | no | 1/1 | 3/3 | yes | clean | no |
| t1-B-202612050054 | no | yes | 1/1 | 3/3 | yes | clean | no |
| t1-D-202612050023 | yes | no | 1/1 | 3/3 | yes | clean | no |
| t1-E-202612050131 | yes | no | 1/1 | 3/3 | yes | clean | no |
| t3-A-202612050530 | no | yes | 3/3 | 4/4 | yes | clean | no |
| t3-B-202612050200 | no | yes | 3/3 | 4/4 | yes | clean | no |
| t3-D-202612050323 | no | no | 0/3 | 1/4 | yes | clean | no |
| t3-D-202612050343 | no | yes | 3/3 | 4/4 | yes | clean | no |
| t3-E-202612050728 | yes | no | 3/3 | 4/4 | yes | clean | no |

## Tokens and agents

| run | API-equivalent cost (USD) | Opus output | Opus cache read | Opus cache write | Sonnet output | Sonnet cache read | Sonnet cache write | subagent dispatches | SendMessage continuations |
|---|---|---|---|---|---|---|---|---|---|
| t1-A-202612050113 | 0.93 | 3.6k | 295.2k | 39.7k | 12.2k | 1.5M | 69.9k | 1 | 0 |
| t1-B-202612050054 | 1.29 | 14.7k | 2.0M | 69.8k | – | – | – | 0 | 0 |
| t1-D-202612050023 | 1.70 | 15.1k | 1.6M | 112.2k | 7.4k | 369.1k | 91.5k | 2 | 0 |
| t1-E-202612050131 | 0.42 | – | – | – | 8.9k | 761.7k | 80.0k | 1 | 0 |
| t3-A-202612050530 | 9.61 | 13.9k | 1.9M | 83.3k | 142.4k | 38.7M | 1.2M | 1 | 3 |
| t3-B-202612050200 | 12.98 | 121.6k | 34.4M | 307.8k | 41.7k | 2.4M | 217.5k | 3 | 3 |
| t3-D-202612050323 | 2.09 | 4.5k | 326.3k | 43.8k | 46.3k | 6.5M | 186.7k | 1 | 0 |
| t3-D-202612050343 | 13.32 | 83.3k | 17.3M | 324.9k | 122.0k | 33.1M | 609.7k | 2 | 1 |
| t3-E-202612050728 | 6.33 | – | – | – | 150.0k | 31.3M | 661.4k | 1 | 0 |

## Host contention

| run | load median | load max | foreign engine jobs | window with ≥1 foreign job | avg foreign workers | own engine queue (s) | certification suite (s) | machine index |
|---|---|---|---|---|---|---|---|---|
| t1-A-202612050113 | 11.5 | 13.8 | 22 | 1.00 | 5.10 | 0 | 359 | 1.03 |
| t1-B-202612050054 | 10.2 | 16.4 | 39 | 1.00 | 3.90 | 0 | 369 | 1.05 |
| t1-D-202612050023 | 11.1 | 18.3 | 31 | 0.96 | 5.10 | 0 | 350 | 1.00 |
| t1-E-202612050131 | 14.6 | 20.1 | 51 | 0.99 | 3.50 | 0 | 420 | 1.20 |
| t3-A-202612050530 | 8.6 | 22.1 | 41 | 0.48 | 1.10 | 3 | 320 | 1.00 |
| t3-B-202612050200 | 17.1 | 117.7 | 51 | 0.91 | 2.30 | 39 | 509 | 1.59 |
| t3-D-202612050323 | 12.4 | 14.6 | 5 | 0.20 | 0.70 | 2 | 404 | 1.26 |
| t3-D-202612050343 | 11.5 | 24.4 | 88 | 0.72 | 2.00 | 228 | 420 | 1.31 |
| t3-E-202612050728 | 5.3 | 14.6 | 0 | 0.00 | 0.00 | 1 | 378 | 1.18 |
