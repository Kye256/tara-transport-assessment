# Stage 2 is blocked: the method does not work on the real footage

10 Dec 2026. Build `build/stage-02` at 5a66403. `make verify STAGE=2` passes on synthetic data
(53 passed, 2 skipped). The real-footage test `test_real_survey_clock` fails on the Mac. No test and
no threshold was changed.

## What was found

Both passes of the Namungoona to Kakiri survey come back `unverified`, with no offset.

| Pass | Status | Best rank correlation | Needed | Pieces that gave an answer |
|---|---|---|---|---|
| Outbound | unverified | 0.355 | 0.5 | 4 of 21 |
| Return | unverified | 0.297 | 0.5 | 6 of 26 |

Reason given for both: video motion does not follow GPS speed at any offset within 120 s.

Offsets of the two-minute pieces that did give an answer (seconds; start is seconds after epoch
1796900000). A check by eye at the Kakiri turnaround put the true offset within 3 s of zero.

- Outbound: 2725 gives +104.0, 3571 gives +6.3, 3934 gives -19.9, 4780 gives -32.5.
- Return: 4841 gives +21.0, 5464 gives +35.1, 7457 gives -66.8, 7582 gives +2.1, 7831 gives -1.5,
  7955 gives +5.4.

Only the last three return pieces, which the Mac run reports are near stops, agree with zero. The
others scatter from -67 to +104 s. The full JSON and log are on the Mac.

## What this means

The measure built here, mean optical-flow magnitude in the lower middle of a small grey frame, does
not track the vehicle's own speed in flowing traffic on this footage. It did what the brief asked
when it could not be trusted: it gave no number. The stage's objective is not met.

Causes not yet tested: smooth asphalt gives optical flow little to hold at 320 px wide; other
vehicles and roadside clutter dominate the mean; at cruising speed the speed varies too little for
a correlation to lock.

## Not done, on purpose

Thresholds were not lowered. With the pieces scattering by more than 100 s, a lower threshold would
turn a refusal into a wrong number.

## What a person needs to decide

The synthetic video in `acceptance/stage02` is too clean to stand in for a dashcam. A replacement
method should be designed against signals from the real footage, not specified blind again.
Candidates, none tested: matching turning (sideways optical flow against GPS heading change), which
gives sharp signed events at bends and junctions; and matching stop events with a whole-frame median
that ignores other moving vehicles.
