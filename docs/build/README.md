# Staged build with /goal

The condition system is built in numbered stages. The plan, with every stage's brief in outline,
is in the project doc "TARA dashcam condition system: design and staged /goal build plan".

## How one stage runs

1. **Spec.** A `spec/stage-NN` branch adds `docs/build/stage-NN-<name>.md` (the brief) and
   `acceptance/stageNN/` (the tests that define done). A person reviews and merges it.
2. **Build.** On a fresh `build/stage-NN` branch from `main`, in Claude Code in auto mode, run the
   goal command printed at the end of the brief. One stage per session.
3. **Proof.** The goal ends when `make verify STAGE=N` prints `STAGE N PASS`. That command runs the
   unit tests, the rule checks, and the acceptance tests of this stage and of every stage already
   built (listed in `docs/build/built.txt`, to which a build adds its own number last), and it
   fails if a build branch has changed anything under `acceptance/` or any `docs/build/stage-*.md`.
4. **Review.** The build branch becomes a pull request. CI runs the same command.
5. **Gate.** Where the plan names a gate, a person answers it in `docs/build/gate-<X>.md` before
   the next stage starts.

If a stage cannot meet a done-criterion, the goal writes the reason to
`docs/build/stage-NN-BLOCKED.md` and stops. It does not loosen a check.

## Why the proof is a script

`/goal` decides completion by having a small model read the conversation. It does not run
commands or read files itself (https://code.claude.com/docs/en/goal). A stage is therefore done
only when a command has printed the proof into the conversation.

## What a goal never does

- Change a file under `acceptance/` or a `docs/build/stage-*.md` brief.
- Skip, delete or loosen a test.
- Make a paid API call, unless its brief allows one, and never above the brief's cap.
- Read or request the engineer's survey.
