# STT eval: faster-whisper `small` (int8, language=auto)

| lang | condition | n | WER | CER | entity acc | final STT p50 / p95 ms | est. end-of-speech -> transcript p95 ms |
|---|---|---|---|---|---|---|---|
| all | clean | 2 | 50.0% | 16.7% | 0% | 2459 / 2483 | 2883 |
| all | snr10 | 2 | 50.0% | 16.7% | 0% | 2531 / 2634 | 3034 |
| all | snr20 | 2 | 50.0% | 16.7% | 0% | 2457 / 2463 | 2863 |
| hi | clean | 2 | 50.0% | 16.7% | 0% | 2459 / 2483 | 2883 |
| hi | snr10 | 2 | 50.0% | 16.7% | 0% | 2531 / 2634 | 3034 |
| hi | snr20 | 2 | 50.0% | 16.7% | 0% | 2457 / 2463 | 2863 |

Partial transcript compute: p50 1934 ms, p95 2699 ms (one every 700 ms of speech).
Mean real-time factor (final): 1.090.

Entity accuracy = the parsed (product, quantity) set equals the expected set exactly. It matters more than WER: 'do kilo' vs 'do kilo ka' is a WER error, 'do' vs 'dus' is a wrong order.

## Worst 10 by WER

| file | ref | hyp | WER |
|---|---|---|---|
| u01_hi-IN-MadhurNeural_snr10.wav | मुझे दो किलो घी चाहिए | मुझे तो किलो गी चाही. | 60% |
| u01_hi-IN-MadhurNeural_snr20.wav | मुझे दो किलो घी चाहिए | मुझे तो किलो गी चाहीे. | 60% |
| u01_hi-IN-SwaraNeural_clean.wav | मुझे दो किलो घी चाहिए | मुझे तो किलो गी चाही. | 60% |
| u01_hi-IN-MadhurNeural_clean.wav | मुझे दो किलो घी चाहिए | मुझे दो किलो गी चाही. | 40% |
| u01_hi-IN-SwaraNeural_snr10.wav | मुझे दो किलो घी चाहिए | मुझे दो किलो गी चाही. | 40% |
| u01_hi-IN-SwaraNeural_snr20.wav | मुझे दो किलो घी चाहिए | मुझे दो किलो गी चाही. | 40% |
