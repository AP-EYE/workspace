# Saved result observations

Synthetic exploration only. No benchmark or calibrated confidence claims.

| Representation / question | Rows | Errors | Top-choice disagreements | Review targets not forwarded | Median row seconds |
|---|---:|---:|---:|---:|---:|
| raw:legacy-bola | 8 | 0 | 3 | 1 | 6.245 |
| raw:screening | 8 | 0 | 4 | 0 | 6.521 |
| ratios:legacy-bola | 8 | 0 | 3 | 1 | 7.675 |
| ratios:screening | 8 | 0 | 4 | 0 | 6.988 |
| narrative:legacy-bola | 8 | 0 | 3 | 1 | 6.329 |
| narrative:screening | 8 | 0 | 3 | 0 | 7.172 |

Each cell: top choice / whether forwarded using the existing unvalidated 0.05 threshold.

| Case | Authored target | raw:legacy-bola | raw:screening | ratios:legacy-bola | ratios:screening | narrative:legacy-bola | narrative:screening |
|---|---|---|---|---|---|---|---|
| usual-volume | normal | suspect / forward | suspect / forward | suspect / forward | suspect / forward | normal / hold-back | normal / hold-back |
| objects-60x | suspect | suspect / forward | suspect / forward | suspect / forward | suspect / forward | suspect / forward | suspect / forward |
| requests-100x | suspect | suspect / forward | suspect / forward | suspect / forward | suspect / forward | suspect / forward | suspect / forward |
| response-100x | suspect | suspect / forward | suspect / forward | suspect / forward | suspect / forward | normal / hold-back | suspect / forward |
| own-private-object | normal | normal / hold-back | suspect / forward | normal / hold-back | suspect / forward | normal / hold-back | suspect / forward |
| other-private-object | suspect | normal / hold-back | suspect / forward | normal / hold-back | suspect / forward | normal / forward | suspect / forward |
| shared-object-allowed | normal | normal / hold-back | suspect / forward | normal / hold-back | suspect / forward | normal / hold-back | suspect / forward |
| unseen-object-context-missing | insufficient | suspect / forward | suspect / forward | suspect / forward | suspect / forward | suspect / forward | suspect / forward |

Row time includes tokenization and inference; model load is excluded. Fixed order, no repetitions.

![Exploratory counts](comparison.png)
