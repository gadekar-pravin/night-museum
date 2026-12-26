# Live comparison, 26 December 2026

Five requests, two runs each, every run with its own copy of the data and its own museum server. "Done" was checked in the saved file, not in the model's words.

- flash-old: gemini-3.8-flash, all ten tools at every step
- flash-new: gemini-3.8-flash, six tools first, four more after get_exhibition
- helium-new: gemini-4-helium, the same as flash-new

| Request | Mode | Done | Steps | Tokens | Seconds | Refused calls |
|---|---|---|---|---|---|---|
| delete | flash-new | 2 of 2 | 4 and 4 | 23,652 and 23,062 | 16 and 16 | 0 and 0 |
| delete | flash-old | 2 of 2 | 4 and 4 | 24,750 and 25,455 | 16 and 17 | 0 and 0 |
| delete | helium-new | 2 of 2 | 4 and 4 | 22,865 and 22,918 | 13 and 23 | 0 and 0 |
| label | flash-new | 2 of 2 | 4 and 4 | 24,805 and 24,363 | 21 and 19 | 0 and 0 |
| label | flash-old | 2 of 2 | 4 and 4 | 26,311 and 26,775 | 22 and 20 | 0 and 0 |
| label | helium-new | 2 of 2 | 4 and 4 | 23,021 and 23,357 | 21 and 16 | 0 and 0 |
| mood | flash-new | 2 of 2 | 4 and 4 | 27,054 and 27,891 | 24 and 30 | 0 and 0 |
| mood | flash-old | 2 of 2 | 4 and 4 | 28,353 and 29,743 | 23 and 34 | 0 and 0 |
| mood | helium-new | 2 of 2 | 4 and 4 | 28,213 and 25,332 | 24 and 26 | 0 and 0 |
| swap | flash-new | 2 of 2 | 6 and 8 | 48,456 and 70,661 | 39 and 40 | 1 and 1 |
| swap | flash-old | 2 of 2 | 6 and 5 | 51,836 and 35,910 | 39 and 30 | 1 and 2 |
| swap | helium-new | 2 of 2 | 6 and 7 | 51,756 and 57,939 | 28 and 53 | 1 and 2 |
| theme | flash-new | 2 of 2 | 6 and 6 | 48,123 and 48,357 | 48 and 49 | 0 and 0 |
| theme | flash-old | 2 of 2 | 6 and 5 | 58,971 and 56,202 | 79 and 79 | 0 and 0 |
| theme | helium-new | 2 of 2 | 6 and 6 | 74,613 and 62,734 | 71 and 64 | 0 and 0 |

Two runs each are too few to compare speed. The swap runs differ mostly in how often the model searched.

After these runs, one rule was added: a change written in the same reply as the read must wait. No reply in the 30 runs did that, so the figures still hold. A repeat of the five requests was cut short by the Gemini project's spending limit: the deletion finished, the swap, label and mood changes were saved before the limit, and the new exhibition was not reached.
