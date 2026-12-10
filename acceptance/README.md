# Acceptance tests

One folder per build stage. `make verify STAGE=n` runs `acceptance/stage00` to `acceptance/stageNN`
together with the unit tests and the rule checks.

These files are the definition of done for a stage. They are written and reviewed before the
stage's goal runs. A build branch (`build/stage-NN`) must not change anything in this folder:
`make verify` fails if it does. To change an acceptance test, open a separate pull request from a
`spec/` branch and have it reviewed.
