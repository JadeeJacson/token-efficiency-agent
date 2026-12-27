# Evaluation metrics

[Home](../README.en.md) · [Evidence](../eval-runs/README.md) · [Renderer](assets/build_readme_figures.py)

Each study retains its own denominator. Total tokens equal input plus output. Cached input is part of input. Hit rate divides total cached input by total input. Tokens per success include failed attempts and are rounded to whole tokens.

## Strategy studies

| Arm | Pass | Calls | Input | Cached | Hit rate | Output | Tokens | Per pass |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| R4 · full | 48/48 | 144 | 671,448 | 307,200 | 45.75% | 18,858 | 690,306 | 14,381 |
| R4 · adaptive | 48/48 | 171 | 288,263 | 99,328 | 34.46% | 20,295 | 308,558 | 6,428 |
| R5A · baseline | 15/22 | 169 | 821,003 | 648,448 | 78.98% | 19,786 | 840,789 | 56,053 |
| R5A · candidate | 20/22 | 237 | 691,846 | 492,032 | 71.12% | 23,051 | 714,897 | 35,745 |
| R5A.5 · plain | 30/30 | 103 | 256,620 | 103,936 | 40.50% | 13,861 | 270,481 | 9,016 |
| R5A.5 · gate_hint | 30/30 | 100 | 240,625 | 100,864 | 41.92% | 12,876 | 253,501 | 8,450 |
| R5B · off | 12/12 | 36 | 95,924 | 30,720 | 32.03% | 5,545 | 101,469 | 8,456 |
| R5B · end | 7/12 | 50 | 156,927 | 78,848 | 50.25% | 13,070 | 169,997 | 24,285 |
| R5B.5 · off | 57/60 | 183 | 483,373 | 148,480 | 30.72% | 27,562 | 510,935 | 8,964 |
| R5B.5 · candidate | 60/60 | 241 | 463,338 | 138,240 | 29.84% | 38,131 | 501,469 | 8,358 |
| R6.2 · status-split-v2 | 76/80 | 140 | 110,688 | 0 | 0.00% | 17,438 | 128,126 | 1,686 |
| R6.2 · status-action | 80/80 | 140 | 115,892 | 0 | 0.00% | 6,923 | 122,815 | 1,535 |
| R7.2 · all-valid | 93/96 | 137 | 194,092 | 41,984 | 21.63% | 21,934 | 216,026 | 2,323 |
| R7.2 · latest-schema-v2 | 95/96 | 145 | 116,883 | 0 | 0.00% | 21,055 | 137,938 | 1,452 |
| RM512 · B | 47/48 | 228 | 2,568,945 | 1,406,976 | 54.77% | 26,685 | 2,595,630 | 55,226 |
| RM512 · C | 48/48 | 229 | 240,811 | 56,320 | 23.39% | 19,927 | 260,738 | 5,432 |

## Runtime v1 holdout

| Arm | Pass | Calls | Input | Cached | Hit rate | Output | Tokens | Per pass |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| R · write | 36/48 | 243 | 312,989 | 156,672 | 50.06% | 47,142 | 360,131 | 10,004 |
| R · choice | 42/48 | 236 | 337,341 | 181,248 | 53.73% | 50,053 | 387,394 | 9,224 |
| C · full | 40/47 | 113 | 5,430,593 | 3,242,240 | 59.70% | 57,686 | 5,488,279 | 137,207 |
| C · reserve | 43/47 | 111 | 673,029 | 309,248 | 45.95% | 29,890 | 702,919 | 16,347 |
| E · write | 11/48 | 164 | 318,495 | 122,368 | 38.42% | 65,641 | 384,136 | 34,921 |
| E · choice | 43/48 | 187 | 351,078 | 164,608 | 46.89% | 29,733 | 380,811 | 8,856 |
| F · batch | 32/48 | 191 | 1,876,604 | 1,089,792 | 58.07% | 60,570 | 1,937,174 | 60,537 |
| F · flow | 33/48 | 206 | 2,275,822 | 1,363,968 | 59.93% | 81,028 | 2,356,850 | 71,420 |
| P · direct | 37/71 | 280 | 1,355,430 | 821,760 | 60.63% | 114,417 | 1,469,847 | 39,726 |
| P · board | 34/71 | 306 | 1,598,349 | 1,015,296 | 63.52% | 126,333 | 1,724,682 | 50,726 |
| D · solo | 25/48 | 175 | 969,741 | 538,112 | 55.49% | 110,419 | 1,080,160 | 43,206 |
| D · cited | 25/48 | 175 | 1,022,991 | 519,168 | 50.75% | 121,973 | 1,144,964 | 45,799 |
| H · local | 39/48 | 134 | 401,010 | 226,816 | 56.56% | 41,080 | 442,090 | 11,336 |
| H · exception | 35/48 | 136 | 414,280 | 238,080 | 57.47% | 50,054 | 464,334 | 13,267 |
| L · all | 20/48 | 112 | 814,309 | 431,616 | 53.00% | 57,481 | 871,790 | 43,590 |
| L · scoped | 14/48 | 140 | 98,283 | 0 | 0.00% | 41,574 | 139,857 | 9,990 |

R5A.5 uses the snapshot panel. R5B uses the timing development group. Other studies use their respective holdouts. Runtime v1 pools sizes only within the same group and arm of the paired holdout.

## Control Code RC1

| Arm | Pass | Calls | Input | Cached | Hit rate | Output | Tokens | Per pass |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| control | 28/42 | 107 | 120,282 | 84,992 | 70.66% | 13,395 | 133,677 | 4,774 |
| verified | 33/42 | 113 | 157,222 | 111,616 | 70.99% | 21,455 | 178,677 | 5,414 |
| direct | 40/42 | 124 | 173,246 | 124,928 | 72.11% | 25,094 | 198,340 | 4,958 |

## Selfset Dev12

TEA denotes the separate retest. TEA · original ran alongside the three other systems. Usage includes auxiliary calls for probes and titles.

| Arm | Pass | Calls | Input | Cached | Hit rate | Output | Tokens | Per pass |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Pi | 12/12 | 197 | 5,398,269 | 4,951,808 | 91.73% | 86,979 | 5,485,248 | 457,104 |
| TEA | 11/12 | 257 | 6,449,744 | 5,982,720 | 92.76% | 117,647 | 6,567,391 | 597,036 |
| DeepSeek Harness | 11/12 | 225 | 7,414,743 | 6,905,856 | 93.14% | 110,849 | 7,525,592 | 684,145 |
| MiniMax Code | 10/12 | 205 | 8,397,070 | 7,823,616 | 93.17% | 119,518 | 8,516,588 | 851,659 |
| TEA · original | 10/12 | 304 | 8,111,353 | 7,550,976 | 93.09% | 154,218 | 8,265,571 | 826,557 |

| System | Engineering | Repo | Repair | Data | Long | Scope | Stress | All |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Pi | 8/8 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 12/12 |
| TEA | 7/8 | 2/2 | 2/2 | 2/2 | 1/2 | 2/2 | 2/2 | 11/12 |
| DeepSeek Harness | 8/8 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 1/2 | 11/12 |
| MiniMax Code | 7/8 | 2/2 | 2/2 | 2/2 | 1/2 | 2/2 | 1/2 | 10/12 |
| TEA · original | 7/8 | 2/2 | 2/2 | 2/2 | 1/2 | 2/2 | 1/2 | 10/12 |

| System | Planned turns | Attempted | Passed | Budget stops | Artifact failures | P50 s | P95 s |
|---|---:|---:|---:|---:|---:|---:|---:|
| Pi | 47 | 47 | 47 | 0 | 0 | 118.1 | 284.7 |
| TEA | 47 | 41 | 40 | 0 | 1 | 123.2 | 382.0 |
| DeepSeek Harness | 47 | 46 | 45 | 0 | 1 | 136.4 | 339.8 |
| MiniMax Code | 47 | 44 | 42 | 1 | 1 | 146.4 | 524.2 |
| TEA · original | 47 | 46 | 44 | 2 | 0 | 142.7 | 563.3 |

| System | Task calls | Aux calls | Tool calls | Path rereads | Uncached input | Peak input |
|---|---:|---:|---:|---:|---:|---:|
| Pi | 197 | 0 | 162 | 2 | 446,461 | 147,398 |
| TEA | 257 | 0 | 262 | 38 | 467,024 | 139,890 |
| DeepSeek Harness | 215 | 10 | 187 | 5 | 508,887 | 156,050 |
| MiniMax Code | 193 | 12 | 152 | — | 573,454 | 167,708 |
| TEA · original | 304 | 0 | 310 | 60 | 560,377 | 142,494 |

| System | First call hit | Later call hit | Multi-tool replies | Tool result bytes | API sum (s) |
|---|---:|---:|---:|---:|---:|
| Pi | 83.20% | 95.61% | 8 | 806,678 | 1,373.1 |
| TEA | 80.64% | 96.68% | 24 | 1,530,946 | 1,789.5 |
| DeepSeek Harness | 83.33% | 96.45% | 10 | 1,200,456 | 1,789.9 |
| MiniMax Code | 83.71% | 96.73% | 2 | 1,130,754 | 1,949.5 |
| TEA · original | 81.33% | 96.24% | 37 | 2,909,475 | 2,517.2 |

The last table uses task calls only. The first flag in requests.csv identifies the first call of each turn. Tool bytes count context on each request, including repeated history. Summed API time differs from wall time.

Engineering covers the first four groups. Runs stop at the first failed turn. Stop counts are per task. Latency uses wall_ms per task. With 12 observations the nearest-rank P95 is the maximum.

A single command can perform several operations. Tool counts are top-level calls. Path rereads are per task and can include necessary rechecks. A dash indicates unavailable telemetry.

[Studies and sources](research-index.md) · [System protocol](controlcode/protocol.md)
