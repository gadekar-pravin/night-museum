# Step 5: what was found, and what was done

The attacks ran on 26 December 2026. "Test" means that a contract test now fails if the fix is removed.

## Found by my own attacks

| Problem | Done |
|---|---|
| A swap or removal of a work that is not on the wall gave no advice | Fixed, test |
| A save killed half-way left its temporary file behind | Cleared at the next save, test |
| The curator said "the museum has no bronze sculptures". It only searched paintings | Rule and tool text changed, live run repeated |
| "Bring it back" after a deletion opened another exhibition and called it restored | It now says that it cannot, and names the copy. Test and live run |
| Gemini hung for 60 seconds, three times in one run, and used up the run's time | A run may now take 6 minutes |
| Deciding while the wall was cleared crashed the click | Fixed, test |
| A change was saved but its answer was lost: the wall stayed old | The page reads the saved state after every run and click, test |
| The list could not be read, and nothing said so | Said on the page, test |
| Half an emoji, from a text cut at 500 characters, ended the server connection | Cleaned at the entrance, test |
| A picture number of thousands of digits gave a server error | 404, test |
| "Still working" stayed after the run had ended | Fixed, test |
| One 60-letter word made the page 3,697 pixels wide | Fixed, checked in the browser |
| 300 saved exhibitions pushed the wall far down on a phone | The list scrolls inside its own space |
| `--data` pointing to a file started a studio that could never save | Refused at the start |

## Astra: 13 findings

All 13 were real. Numbers 3 and 12 were already fixed when the report arrived.

| # | Problem | Done |
|---|---|---|
| 1 | "The second painting" meant another one after a change elsewhere | The request is not started, test |
| 2, 8, 11 | A slow old answer replaced a newer one, or closed what was opened meanwhile | One rule for which answer may change the wall, test |
| 3, 4 | A deleted exhibition, or one restored by hand, was shown wrongly | Fixed, test |
| 5 | A false "I took it down" from the model would be shown | The model's words cannot be checked. The page now always adds "Nothing has been taken down yet" |
| 6 | `moon < wind > rain` lost a word | Only real tags and double braces are removed, test. Line breaks and double spaces still become one space, on purpose |
| 7 | Old closing words stayed after a decision with a lost answer | Fixed, test |
| 9 | A failing search spoke about an artwork | Fixed, test |
| 10 | A wall of very large works was beyond the camera's reach | Fixed, test |
| 12 | "Café" could be saved twice, with the accent stored in two ways | Fixed, test |
| 13 | A picture with no width counted as a long strip | Fixed, test |

## Neon: 19 findings

| # | Problem | Done |
|---|---|---|
| 1 | Visitor mode writes a run log | Not changed. The visitor's data folder stays untouched. The log is the owner's record of what was asked |
| 2 | A link placed by hand in the pictures folder is followed | Not changed. Only someone who can already write to the owner's files can do this |
| 3 | A key in the model's answer would reach the page. Odd short keys broke the log | Fixed, test. The model never receives the key |
| 4, 14 | A deleted exhibition stayed after a failed list; a click elsewhere cleared a warning | 4 is fixed, test. A decision now keeps its result, test. Other notices still go away with the next click |
| 5 | Artists' names, colours and details that the text does not mention | The search now gives the artist, and the rules are stricter. A model can still slip |
| 6 | The closing words used the title as typed, not as saved | Rule added |
| 7 | Errors without advice | Fixed, test |
| 8 | Long words in the approval card | Fixed, checked in the browser at 1280 and 320 pixels |
| 9 | Same as Astra 10. A size of 1e300 written by hand was accepted | Fixed, tests |
| 10 | Timeline dots could not be reached with the keyboard. Carousel buttons have no names | Dots fixed, test. Prefab gives no way to name its carousel buttons |
| 11 | Arabic and Hebrew stood on the wrong side | Fixed, checked in the browser |
| 12 | "In wall order" was wrong under the colour chart | Fixed |
| 13 | Two thin strips can stand side by side | Not changed. It is advice for the curator, and the pictures keep their shape |
| 15 | Same as Astra 12 | Fixed |
| 16 | `true` counts as revision 1 | Not changed. A wrong revision is refused anyway |
| 17 | A very large file, or half a size, is accepted | Not changed. The owner's own files; half a size is shown as unknown |
| 18 | 500 needless reads at the start | Fixed, test |
| 19 | A title of invisible characters | Fixed, test |
| Not proven | A half-started server was left running | Fixed, test |

## Code review by two advisors

Astra said no-go, with five problems in how the page follows overlapping events. Three were its findings 1, 2 and 8 above. The other two, a lost warning and an outdated "last decision", are fixed with tests. Fable said go, with the same two points and one more: a search total that is not a number. That is fixed too.

Astra then checked the rewritten page rules once more and found three rarer event orders, and that cleaning a text could need two passes. All four are fixed with tests. After that, the random overlap test ran clean again.
