# Local independent calendar review disposition

Existing loopback DeepSeek (`deepseek-r1:7b`) returned successfully in 82.984s:
1,223 input +708 output tokens. The two excerpted source files were unchanged during
the request. This is a bounded independent-model review, not whole-system approval.

**Rejected: remove both `-1` coordinate conversions.** The response treated the
universe helper's bounds as ordinary instants. Its actual contract and body compare
midnight-minus-1ms coordinates (`replay/universe.py:308`). The report receives actual
instants, and the correction translates that interface before exact datetime filtering.
Removing the shift repeats the demonstrated exact-start loss: the baseline moves one
day forward, hiding first-day -100 inside 9,900 and returning six zero-return days.
The original-source reproduction is retained in
`../historical_protocol_refute_20260911_firstday_probe.json`; the corrected-source
author regression and independent calendar/economic QA prove the seven-day contract.

The model supplied no new concrete counterexample beyond that mistaken coordinate
interpretation. No patch was applied from its advice. Source SHA and exact excerpt,
request, response and completion metadata are preserved in this directory.
