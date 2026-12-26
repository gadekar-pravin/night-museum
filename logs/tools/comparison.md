# Gemini Flash 3.8 against Helium, and the new tool loading

Live comparison, 26 December 2026: 30 runs, five requests, twice for each setup.

## Decision

**Keep `gemini-3.8-flash`.** Both models did every request correctly. Helium used about 42% more tokens for a new exhibition and about 5% fewer for changes. To try Helium, set `GEMINI_MODEL=gemini-4-helium`.

**Keep the new tool loading** (progressive tool disclosure). It used about 16% fewer tokens for a new exhibition and 5 to 7% fewer for a label, mood or delete request. The swap runs used 36% more, mainly because of extra searches.

## Averages

| Setup | Requests done | Tokens, new exhibition | Tokens, changes | Tokens, changes without swap |
|---|---|---|---|---|
| Flash, all tools at once | 10 of 10 | 57,586 | 31,142 | 26,898 |
| Flash, new loading | 10 of 10 | 48,240 | 33,743 | 25,138 |
| Helium, new loading | 10 of 10 | 68,674 | 31,925 | 24,284 |

Tokens are the total of all model calls in a run, input and output together.

## Limits of this test

- Two runs per request are a small sample, so small differences may be chance.
- Speed was measured with eight runs at the same time, so the seconds are not reliable.
- The quality of the labels and the choice of paintings was not judged, and prices were not compared.
- Helium was not tested with all tools at once.
- All 30 runs used about 1.1 million tokens. Afterwards Google refused calls for a while, with the message that this keeps the project under its monthly spending cap. So check the spend before repeating this, and run fewer at the same time.

## How it was done

| Request | Exact words | Counted as done when |
|---|---|---|
| theme | Winter | a new exhibition with 2 to 8 works is saved |
| label | Make the first label shorter | only the first label changed, and it is shorter |
| swap | Swap the second painting for one of a ship in a storm | a swap of the second painting waits for approval |
| delete | Delete this exhibition | a deletion waits for approval |
| mood | Use the moss wall colour and move the last painting to the front | the colour and the order are saved |

The exhibition on screen was "The Crucible of War". When the curator asked which painting to start with, the first one was picked automatically.

## All runs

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

After these runs, one rule was added: a change written in the same reply as the read must wait. No reply in the 30 runs did that, so the figures still hold. A repeat of the five requests was cut short by that pause: the deletion finished, the swap, label and mood changes were saved before the limit, and the new exhibition was not reached.
