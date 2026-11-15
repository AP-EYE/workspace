# Saved common-frame comparison

Authored synthetic expectations only. Not an accuracy benchmark.

| Case | Authored expectation | rules | ml | iforest-control | semif |
|---|---|---|---|---|---|
| usual | normal | normal (ok) | normal (ok) | normal (ok) | normal (ok) |
| burst | suspect | suspect (ok) | suspect (ok) | normal (ok) | suspect (ok) |
| large-response | suspect | suspect (ok) | suspect (ok) | normal (ok) | normal (ok) |
| many-objects | suspect | suspect (ok) | suspect (ok) | normal (ok) | suspect (ok) |
| denials | suspect | suspect (ok) | suspect (ok) | normal (ok) | suspect (ok) |
| missing-response | insufficient | insufficient (unavailable) | insufficient (unavailable) | insufficient (unavailable) | insufficient (unavailable) |
| empty-window | insufficient | insufficient (unavailable) | insufficient (unavailable) | insufficient (unavailable) | insufficient (unavailable) |

| Method | Status counts | Median successful row seconds | Authored review targets not forwarded |
|---|---|---:|---|
| rules | {'ok': 5, 'unavailable': 2} | 0.000067 | none |
| ml | {'ok': 5, 'unavailable': 2} | 0.000557 | none |
| iforest-control | {'ok': 5, 'unavailable': 2} | 0.007508 | burst, large-response, many-objects, denials |
| semif | {'ok': 5, 'unavailable': 2} | 9.426430 | large-response |

![Same-input exploratory counts and latency](comparison.png)
