# Kraken cross-validation (PLAN C20-06) — never a decision input

archive `research/lab/Kraken_OHLCVT.zip` · Binance bars_1m files given: 328 · FINAL_LOCK windows excluded (values inside them are neither computed nor printed)

member errors (symbol left out, no partial rows): none

excluded: {'BNB': 'excluded: source defect: master_q4/BNBUSD_1.csv goes back in time (2026-01-24T03:39Z -> 2025-04-22T14:01Z, measured 2026-09-24); BNB is in no Kraken FINAL cell and its H1 source is Binance USDⓈ-M (lead decision 2026-09-24)'}

## Kraken 1m close vs Binance bars_1m close

| symbol | year | locked | kraken min | binance min | matched | cov(binance) | median abs bps | p99 abs bps | kraken locked rows |
|---|---|---|---|---|---|---|---|---|---|
| BTC | 2013 | False | 8831 | 0 | 0 | None | None | None | 0 |
| BTC | 2014 | False | 12144 | 0 | 0 | None | None | None | 0 |
| BTC | 2015 | False | 17785 | 0 | 0 | None | None | None | 0 |
| BTC | 2016 | False | 140433 | 0 | 0 | None | None | None | 0 |
| BTC | 2017 | False | 430283 | 0 | 0 | None | None | None | 0 |
| BTC | 2018 | True | 0 | 0 | 0 | None | None | None | 455048 |
| BTC | 2019 | True | 0 | 0 | 0 | None | None | None | 466937 |
| BTC | 2020 | False | 496854 | 0 | 0 | None | None | None | 0 |
| BTC | 2021 | False | 520026 | 220320 | 217739 | 0.988285 | 5.1898 | 20.845 | 0 |
| BTC | 2022 | False | 520793 | 525600 | 520793 | 0.990854 | 6.1054 | 21.5026 | 0 |
| BTC | 2023 | False | 522946 | 525600 | 522946 | 0.994951 | 5.4798 | 37.705 | 0 |
| BTC | 2024 | False | 520916 | 527040 | 520916 | 0.98838 | 5.6255 | 20.1091 | 0 |
| BTC | 2025 | False | 523238 | 525600 | 523238 | 0.995506 | 5.3626 | 17.3756 | 0 |
| ETH | 2015 | False | 1834 | 0 | 0 | None | None | None | 0 |
| ETH | 2016 | False | 92482 | 0 | 0 | None | None | None | 0 |
| ETH | 2017 | False | 361869 | 0 | 0 | None | None | None | 0 |
| ETH | 2018 | True | 0 | 0 | 0 | None | None | None | 414626 |
| ETH | 2019 | True | 0 | 0 | 0 | None | None | None | 376493 |
| ETH | 2020 | True | 0 | 0 | 0 | None | None | None | 431274 |
| ETH | 2021 | False | 340874 | 220320 | 212425 | 0.964166 | 5.6721 | 21.9359 | 171061 |
| ETH | 2022 | False | 473608 | 525600 | 473608 | 0.901081 | 6.4414 | 26.4993 | 0 |
| ETH | 2023 | False | 461093 | 525600 | 461093 | 0.87727 | 5.0039 | 40.7792 | 0 |
| ETH | 2024 | False | 493731 | 527040 | 493731 | 0.9368 | 5.6641 | 21.2293 | 0 |
| ETH | 2025 | False | 512006 | 525600 | 512006 | 0.974136 | 5.4868 | 18.7415 | 0 |
| SOL | 2021 | False | 190096 | 220320 | 173192 | 0.786093 | 7.8927 | 36.6849 | 0 |
| SOL | 2022 | False | 402541 | 525600 | 402541 | 0.765869 | 7.4963 | 70.8414 | 0 |
| SOL | 2023 | False | 374327 | 525600 | 374327 | 0.71219 | 7.2516 | 52.2371 | 0 |
| SOL | 2024 | False | 490271 | 527040 | 490271 | 0.930235 | 6.0925 | 24.007 | 0 |
| SOL | 2025 | False | 512722 | 525600 | 512722 | 0.975498 | 6.129 | 21.4242 | 0 |
| XRP | 2017 | False | 197794 | 0 | 0 | None | None | None | 0 |
| XRP | 2018 | True | 0 | 0 | 0 | None | None | None | 300509 |
| XRP | 2019 | True | 0 | 0 | 0 | None | None | None | 257255 |
| XRP | 2020 | True | 0 | 0 | 0 | None | None | None | 285158 |
| XRP | 2021 | False | 187909 | 220320 | 141509 | 0.642288 | 7.4786 | 35.242 | 186048 |
| XRP | 2022 | False | 267666 | 525600 | 267666 | 0.509258 | 7.482 | 32.4366 | 0 |
| XRP | 2023 | False | 335903 | 525599 | 335902 | 0.639084 | 5.9573 | 45.9457 | 0 |
| XRP | 2024 | False | 419192 | 527040 | 419192 | 0.79537 | 6.2948 | 24.1355 | 0 |
| XRP | 2025 | False | 518679 | 525600 | 518679 | 0.986832 | 5.8967 | 19.3275 | 0 |

## Kraken native 1h vs 1h from Kraken 1m

| symbol | year | locked | compared | equal | ohlc | volume | trades | native only | aggregate only | skipped (refused rows) |
|---|---|---|---|---|---|---|---|---|---|---|
| BTC | 2013 | False | 1242 | 1242 | 0 | 0 | 0 | 0 | 0 | 0 |
| BTC | 2014 | False | 3322 | 3322 | 0 | 0 | 0 | 0 | 0 | 0 |
| BTC | 2015 | False | 4412 | 4412 | 0 | 0 | 0 | 0 | 0 | 0 |
| BTC | 2016 | False | 8602 | 8602 | 0 | 0 | 0 | 0 | 0 | 0 |
| BTC | 2017 | False | 8758 | 8758 | 0 | 0 | 0 | 0 | 0 | 0 |
| BTC | 2018 | True | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| BTC | 2019 | True | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| BTC | 2020 | False | 8783 | 8783 | 0 | 0 | 0 | 0 | 0 | 0 |
| BTC | 2021 | False | 8754 | 8754 | 0 | 0 | 0 | 0 | 0 | 0 |
| BTC | 2022 | False | 8760 | 8760 | 0 | 0 | 0 | 0 | 0 | 0 |
| BTC | 2023 | False | 8759 | 8759 | 0 | 0 | 0 | 0 | 0 | 0 |
| BTC | 2024 | False | 8772 | 8772 | 0 | 0 | 0 | 0 | 1 | 0 |
| BTC | 2025 | False | 8751 | 8751 | 0 | 0 | 0 | 0 | 0 | 0 |
| ETH | 2015 | False | 768 | 768 | 0 | 0 | 0 | 0 | 0 | 0 |
| ETH | 2016 | False | 8172 | 8172 | 0 | 0 | 0 | 0 | 0 | 0 |
| ETH | 2017 | False | 8705 | 8705 | 0 | 0 | 0 | 0 | 0 | 0 |
| ETH | 2018 | True | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| ETH | 2019 | True | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| ETH | 2020 | True | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| ETH | 2021 | False | 5875 | 5875 | 0 | 0 | 0 | 0 | 0 | 0 |
| ETH | 2022 | False | 8760 | 8760 | 0 | 0 | 0 | 0 | 0 | 0 |
| ETH | 2023 | False | 8759 | 8759 | 0 | 0 | 0 | 0 | 0 | 0 |
| ETH | 2024 | False | 8772 | 8772 | 0 | 0 | 0 | 0 | 0 | 0 |
| ETH | 2025 | False | 8751 | 8751 | 0 | 0 | 0 | 0 | 0 | 0 |
| SOL | 2021 | False | 4702 | 4701 | 0 | 1 | 0 | 0 | 0 | 0 |
| SOL | 2022 | False | 8760 | 8760 | 0 | 0 | 0 | 0 | 0 | 0 |
| SOL | 2023 | False | 8759 | 8758 | 0 | 1 | 0 | 0 | 0 | 0 |
| SOL | 2024 | False | 8771 | 8769 | 0 | 2 | 0 | 0 | 0 | 0 |
| SOL | 2025 | False | 8751 | 8751 | 0 | 0 | 0 | 0 | 0 | 0 |
| XRP | 2017 | False | 5455 | 5441 | 0 | 14 | 0 | 0 | 0 | 0 |
| XRP | 2018 | True | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| XRP | 2019 | True | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| XRP | 2020 | True | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| XRP | 2021 | False | 5107 | 5083 | 0 | 24 | 0 | 0 | 0 | 0 |
| XRP | 2022 | False | 8710 | 8693 | 0 | 17 | 0 | 0 | 0 | 0 |
| XRP | 2023 | False | 8759 | 8711 | 0 | 48 | 0 | 0 | 0 | 0 |
| XRP | 2024 | False | 8770 | 8442 | 0 | 328 | 0 | 0 | 0 | 0 |
| XRP | 2025 | False | 8751 | 8284 | 0 | 467 | 0 | 0 | 0 | 0 |
