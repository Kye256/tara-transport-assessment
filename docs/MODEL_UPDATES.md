# Changing the Claude models TARA uses

A new model can score the same road differently. If TARA changed model by itself, a change in the scores could be mistaken for a change in the road. So TARA never changes model automatically: a switch is a pull request that a person approves, with the comparison below in it.

## Why a check is needed at all

- Each Claude model ID is a fixed version. An improved model gets a new ID ([model IDs and versioning](https://platform.claude.com/docs/en/about-claude/models/model-ids-and-versions)). Small differences can still come from the service around the model.
- Requests to a retired model fail. Anthropic promises at least 60 days' notice ([model deprecations](https://platform.claude.com/docs/en/about-claude/model-deprecations)). "Not sooner than" on that page is the earliest possible date, not a retirement date.
- A scheduled report on the 1st of each month compares the settings with those pages. It changes nothing.

## Rules

1. Model IDs are written only in `config/parameters.py`. `tools/tests/test_model_ids.py` checks this.
2. One pull request changes one use of a model (rating, narrative, video or chat agent) and nothing else, such as a prompt or threshold, so that any difference comes from the model.
3. Read the new model's [migration guide](https://platform.claude.com/docs/en/about-claude/models/migration-guide) first. Request settings that worked before can be refused. Changing the ID alone is not enough: newer models can return a thinking block before the text, count thinking towards `max_tokens` and refuse an edited conversation history.
4. Every paid run needs a person's yes and a dollar cap.
5. The engineer's sealed survey is never used to choose a model (standing rules 3 and 4 in `CLAUDE.md`).

## Switching a rating model

1. Add the new model and its price to `RATING_MODELS`, and keep the old one.
2. Check that it accepts the answer format: `rate --check-schema --execute`.
3. Rate the 20 pilot sections **twice** with the new model. Use the same frames (compare the image hashes), prompt version and method version as the old model's two runs. If any of these has changed, run the old model twice again too.
4. Put this table in the pull request, overall and for each distress found:

   | Measure | Old run 1 and 2 | New run 1 and 2 | Old against new |
   |---|---|---|---|
   | Distresses found per run | | | |
   | Agreement on present or not (Cohen's kappa) | | | |
   | Findings more than one degree or extent step apart | | | |
   | Not assessable, and failed rows | | | |
   | Cost per run | | | |

5. Compare the last column with the first two. Two runs of one model also differ, so only a difference larger than that is evidence of a shift. There is no pass mark yet: a person decides from the table.
6. Do this before the old model retires. Afterwards it cannot be run again.

**What this does not show.** The pilot sections have no engineer's ratings, so the comparison shows whether scores moved, not which model is right. Finding more distresses is not the same as being more accurate. The sample is also small (Opus 5.5 found 5 distresses per run in December 2026), so it shows only large shifts. When calibration sections rated by an engineer exist, add the error against them for both models.

## Comparing surveys from different years

Every rating row records its model. Do not read a trend from two surveys rated by different models. Re-rate the older survey's stored frames with the new model first, and compare those.

## Switching any other model

For the narrative, the video analysis and the chat agent, run the tests, then try one real example with the old and new models under a dollar cap. Check every figure in the new text against the calculated results. Put both outputs in the pull request.

## Background

Repeat runs, and tracking the model and prompt versions together, follow Ma, Yang and Kästner, [(Why) Is My Prompt Getting Worse? Rethinking Regression Testing for Evolving LLM APIs](https://arxiv.org/abs/2311.11123). The choice of two runs on 20 sections is a judgement based on the pilot's cost, not a figure from that paper.
