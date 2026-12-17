# Agent B: change log

## v000 (root)
Empty notes: the plain agent with the base prompt only.

## v001 (after generation 0: v000 averaged score 1659, rank 2.50)
Added concrete buy/sell pricing rules and a "sell property for cash above list value" pattern, since the only profitable trades were sales of properties at well above list price while cash-for-property purchases consistently lost score. Also added a rule to avoid paying premium prices for properties that don't complete a set.

## v002 (after generation 1: v001 averaged score 1803, rank 2.00)
Kept the profitable flip strategy (selling single properties at 1.5-2x list) but added a hard rule to never buy properties from other players at a premium, and to prioritize completing a railroad set since railroads have the highest list value ($200 each) and a $240 set bonus, making them the most reliable score source.

## v003 (after generation 2: v002 averaged score 1729, rank 2.50)
Reverted to the more profitable v001 approach (flipping single properties at 1.5–2x list) since v002's railroad-chasing led to overpaying ($300–400 for $200 railroads) and losses. Added hard caps: never pay more than ~1.1x list for a set piece, and treat railroad completion as a bonus only when cheap, not a goal worth chasing.

## v004 (after generation 3: v003 averaged score 1763, rank 2.25)
Kept the profitable flip engine (selling single properties at 1.5–2x list) but tightened buying from others so I never pay above list for a set piece, and added a rule to actively solicit sales of my unneeded inventory rather than waiting for offers. The losses came from holding cash with no properties at game end and from deals that netted ~$0.
