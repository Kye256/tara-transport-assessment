# Gate A. Before stage 5

A person answers these three questions from the contact sheets of a real survey
(`sheets/index.html` after `python -m condition all survey.yaml`) before stage 5 starts.
Write the answer under each question, with the sections looked at.

## 1. Are distresses visible at this resolution?

Answer: Yes. Distresses are visible in the native frames.

## 2. Does the rating view show the carriageway and both shoulders?

On the real survey the road fills only about the bottom quarter of the frame. If it does not,
set `camera.crop` in the manifest (cut at native resolution, never resized).

Answer: Yes. The whole frame shows the carriageway and both shoulders. No crop was asked for.

## 3. Does one frame every 10 m leave gaps, given how far ahead the camera sees?

Answer: Judged readable, with less certainty than the first two answers ("I think it is readable"). Test used: a mark at the bottom edge of one frame was looked for in the frame 10 m before it, where it lies about 10 m further up the road. The spacing stays at 10 m. The rater's own reports of what it cannot assess are the second check.

## Basis

Answered on 11 December 2026 by the project owner from a sample of the Namungoona-Kakiri survey: 35 sections spread along the road (every tenth section, the last two, and two in a town), both passes, 594 native 1920 x 1080 frames, look-ahead 11 m, no crop, one frame every 10 m. The native frames were judged, not the reduced pictures on the pages.
