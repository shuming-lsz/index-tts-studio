# IndexTTS Studio fixed-set automatic proxy report

- Run: `baseline-0.1.2`
- Cases: 24 (render ok: 24)
- Mean text error rate: 0.0806
- Mean speaker similarity: 0.8908
- ASR-flagged >10%: 6

## By language

| Lang | n | mean text error rate | mean speaker sim |
|---|---:|---:|---:|
| ZH | 11 | 0.0405 | 0.8997 |
| EN | 6 | 0.1278 | 0.8667 |
| JA | 3 | 0.0 | 0.9226 |
| ES | 2 | 0.0833 | 0.8805 |
| AR | 2 | 0.2777 | 0.8764 |

## Per case

| ID | Lang | ASR error rate | Speaker sim | Duration s | RMS dBFS | Clipping |
|---|---|---:|---:|---:|---:|---:|
| zh_official_01 | ZH | 0.0 | 0.9092 | 7.015 | -15.1 | 2e-05 |
| zh_official_02 | ZH | 0.0952 | 0.7956 | 6.899 | -26.25 | 0.0 |
| en_official_01 | EN | 0.0 | 0.8941 | 2.995 | -21.42 | 0.0 |
| en_official_02 | EN | 0.0 | 0.8013 | 4.658 | -16.18 | 2e-05 |
| es_official_01 | ES | 0.1667 | 0.8643 | 3.506 | -15.65 | 1e-05 |
| ar_official_01 | AR | 0.2222 | 0.8767 | 5.909 | -20.03 | 0.0 |
| ja_official_01 | JA | 0.0 | 0.8643 | 4.632 | -18.58 | 0.0 |
| zh_official_03_long | ZH | 0.1458 | 0.9682 | 22.482 | -10.44 | 0.00221 |
| zh_official_04 | ZH | 0.1 | 0.9524 | 6.06 | -19.89 | 0.0 |
| zh_official_05_ref | ZH | 0.0 | 0.9049 | 2.995 | -23.65 | 0.0 |
| zh_official_06_ref | ZH | 0.0 | 0.8286 | 3.669 | -20.72 | 0.0 |
| zh_official_07_vec | ZH | 0.0645 | 0.9342 | 7.581 | -21.69 | 0.0 |
| zh_numbers | ZH | 0.04 | 0.8833 | 4.505 | -13.61 | 0.00021 |
| zh_polyphone | ZH | 0.0 | 0.8383 | 4.342 | -28.29 | 0.0 |
| zh_happy_vec | ZH | 0.0 | 0.9316 | 4.029 | -21.39 | 0.0 |
| zh_short_slow | ZH | 0.0 | 0.9506 | 3.738 | -13.29 | 0.00056 |
| en_numbers | EN | 0.6 | 0.8922 | 7.468 | -21.5 | 0.0 |
| en_names | EN | 0.1667 | 0.8208 | 4.145 | -14.98 | 0.00016 |
| en_happy_vec | EN | 0.0 | 0.9075 | 3.425 | -18.84 | 0.0 |
| en_short_slow | EN | 0.0 | 0.8842 | 5.041 | -17.15 | 6e-05 |
| ja_extra_01 | JA | 0.0 | 0.9423 | 4.632 | -26.48 | 0.0 |
| ja_short_slow | JA | 0.0 | 0.9613 | 3.425 | -29.58 | 0.0 |
| es_question | ES | 0.0 | 0.8967 | 1.556 | -12.48 | 0.00038 |
| ar_weather | AR | 0.3333 | 0.8761 | 4.307 | -21.85 | 0.0 |

ASR is a proxy, not a verdict: number/name normalisation and near-homophones can cause edits. Manual blind ratings are in `ratings.csv` (fill it while listening to `blind/*.wav`; do not open `blind_key.json` first).
