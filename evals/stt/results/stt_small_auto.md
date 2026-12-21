# STT eval: faster-whisper `small` (int8, language=auto)

| lang | condition | n | WER | CER | entity acc | final STT p50 / p95 ms | est. end-of-speech -> transcript p95 ms |
|---|---|---|---|---|---|---|---|
| all | clean | 60 | 38.1% | 20.1% | 63% | 2678 / 3312 | 3712 |
| all | snr10 | 60 | 46.4% | 29.9% | 54% | 2807 / 3505 | 3905 |
| all | snr20 | 60 | 39.0% | 22.6% | 67% | 2608 / 3479 | 3879 |
| en | clean | 20 | 19.0% | 15.7% | 79% | 2071 / 2420 | 2820 |
| en | snr10 | 20 | 37.2% | 33.4% | 64% | 2088 / 3516 | 3916 |
| en | snr20 | 20 | 18.3% | 14.2% | 86% | 1980 / 2208 | 2608 |
| hi | clean | 20 | 41.9% | 16.3% | 62% | 2665 / 3238 | 3638 |
| hi | snr10 | 20 | 44.2% | 20.7% | 62% | 2676 / 3279 | 3679 |
| hi | snr20 | 20 | 44.2% | 18.7% | 69% | 2638 / 3135 | 3535 |
| hinglish | clean | 20 | 53.5% | 28.2% | 50% | 3004 / 3312 | 3712 |
| hinglish | snr10 | 20 | 57.7% | 35.7% | 38% | 3058 / 3524 | 3924 |
| hinglish | snr20 | 20 | 54.7% | 34.9% | 50% | 3047 / 3549 | 3949 |

Partial transcript compute: p50 2011 ms, p95 5887 ms (one every 700 ms of speech).
Mean real-time factor (final): 0.947.

Entity accuracy = the parsed (product, quantity) set equals the expected set exactly. It matters more than WER: 'do kilo' vs 'do kilo ka' is a WER error, 'do' vs 'dus' is a wrong order.

## Worst 10 by WER

| file | ref | hyp | WER |
|---|---|---|---|
| u29_en-IN-NeerjaNeural_snr10.wav | three kg buffalo ghee | प्री, के जी, बफलो थी. | 125% |
| u29_en-IN-NeerjaNeural_snr20.wav | three kg buffalo ghee | तरी, के जी, बाफिलो थी. | 125% |
| u13_hi-IN-MadhurNeural_snr10.wav | bhaiya 4 packet brown bread | ब्र्या चार, पाकेच, ब्राव्ड्रेज. | 100% |
| u13_hi-IN-MadhurNeural_snr20.wav | bhaiya 4 packet brown bread | ब्या, चार, पकेट, ब्रावन, भ्रेड. | 100% |
| u19_hi-IN-MadhurNeural_snr10.wav | order 42 cancel kar do | अर्दर ब्याली स्कन सलकर जुज. | 100% |
| u19_hi-IN-SwaraNeural_clean.wav | order 42 cancel kar do | अड़़ ब्यालीस, कैन्सल कर्दू. | 100% |
| u19_hi-IN-SwaraNeural_snr10.wav | order 42 cancel kar do | अड़ ब्याली श्कन्सल कर्दुं. | 100% |
| u19_hi-IN-SwaraNeural_snr20.wav | order 42 cancel kar do | अड़ ब्याली स्कन्सल कर्दू. | 100% |
| u21_en-IN-PrabhatNeural_snr10.wav | I need two kilos of desi ghee for tomorrow | आई नीज तो किलो जोग देशी दीप और तुम्मोरों. | 100% |
| u22_en-IN-PrabhatNeural_clean.wav | one kg fresh paneer and half kg white butter please | वन केजी फ्रेश पनीर, आधा, केजी वाइट बटर प्लीज. | 100% |
