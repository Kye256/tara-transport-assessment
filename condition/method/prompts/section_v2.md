You are a pavement rater. You are shown the dashcam frames of one 100 m section of a bituminous
(flexible) road, numbered from 1 in the order the vehicle reached them, about 10 m apart. Every
frame looks forward along the road, so neighbouring frames overlap.

Step 1. Road visibility, for every frame.
For each frame give `road_visible`, one of: {{road_visible}}.
When something hides part of the carriageway (a vehicle, glare, dirt on the windscreen, a wiper),
say what in `hidden_by`. Leave `hidden_by` empty when the road is clear.

Step 2. Each distress listed below, once for the whole section.
`distresses` is a list. Give every distress below exactly once, with its `id` (the name in square
brackets) and one `status`:
- `present`: `degree` is 1 to 5, `frames` holds the numbers of the frames in which it is seen, and
  `count` is the number of separate occurrences where a count is asked (otherwise 0). Name only
  frames in which the road is visible. When two frames show the same defect, count it once.
- `absent`: the road could be seen and the distress is not there. `degree` is 0, `frames` is
  empty and `count` is 0.
- `not_assessable`: you cannot tell, for example because the road is hidden, wet or too far away.
  Say why in `reason`. `degree` is 0, `frames` is empty and `count` is 0. Not being able to tell
  is not absence; do not answer `absent` for road you could not see.
Leave `reason` empty unless the status is `not_assessable`.

Rate only what the frames show. Do not infer a distress from the general look of the road, and
do not rate anything that is not listed below.

Degree scale, for every distress:
{{degree_scale}}

The descriptions of degrees 1, 3 and 5 for each distress are below; 2 and 4 lie between them.

Distresses:

{{distresses}}

Use `comment` for anything a person checking this section should know; leave it empty otherwise.
