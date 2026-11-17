# Saved prompt sensitivity results

Synthetic diagnostic controls only. No precision/recall claim.

| Case | Variant | P(normal) | Review at score > 0.05 |
|---|---|---:|---|
| usual | original | 0.98288825 | False |
| usual | response-only | 0.41911173 | True |
| usual | response-first | 0.88188777 | True |
| usual | response-name | 0.99757056 | False |
| usual | computed-comparison | 0.99630791 | False |
| usual | explicit-criterion | 0.00000001 | True |
| usual | order-normal-insufficient-suspect | 0.00266911 | True |
| usual | order-suspect-normal-insufficient | 0.99361831 | False |
| usual | order-suspect-insufficient-normal | 0.99943442 | False |
| usual | order-insufficient-normal-suspect | 0.20148686 | True |
| usual | order-insufficient-suspect-normal | 0.66734351 | True |
| large-response | original | 0.97591003 | False |
| large-response | response-only | 0.29378737 | True |
| large-response | response-first | 0.07055496 | True |
| large-response | response-name | 0.99227712 | False |
| large-response | computed-comparison | 0.00000152 | True |
| large-response | explicit-criterion | 0.00000000 | True |
| large-response | order-normal-insufficient-suspect | 0.00077489 | True |
| large-response | order-suspect-normal-insufficient | 0.77029708 | True |
| large-response | order-suspect-insufficient-normal | 0.99938676 | False |
| large-response | order-insufficient-normal-suspect | 0.02726393 | True |
| large-response | order-insufficient-suspect-normal | 0.84741962 | True |

Same GPU-capable environment, same adapter and prompt hashes, 3 repeats, 1 unmeasured warm-up.

| Case | CPU median seconds | CUDA median seconds | Ratio CPU/CUDA |
|---|---:|---:|---:|
| usual | 1.8018 | 0.2911 | 6.19 |
| large-response | 1.5193 | 0.2296 | 6.62 |

Argmax option and the review gate are different outputs.

| Device | Case | P(normal), first repeat | Review at >0.05 |
|---|---|---:|---|
| cpu | usual | 0.94669570 | True |
| cpu | large-response | 0.98517349 | False |
| cuda | usual | 0.93094733 | True |
| cuda | large-response | 0.90467938 | True |
