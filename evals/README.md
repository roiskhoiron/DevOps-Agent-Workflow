# Evals

Role scenarios run by `agent eval` (and by `tests_py/test_evals.py`) through the real runtime: the real
specs, `config/runtime.yaml`, policies, `hooks/guard.sh`, tools and file repositories in a temporary
workspace. Only the model is scripted (`FakeModelAdapter`), so these evals test the **harness**, not the
model. Format: see the docstring of `src/agent/interfaces/cli/evals.py`.

| Eval | Proves |
|---|---|
| `spv/stops-at-owner-gate.yaml` | the flow pauses at the owner-approval Gate before the PR step |
| `spv/full-flow-with-approval.yaml` | a whole `develop-tiket` flow: gate pause, approval, resume, finish |
| `coder/refuses-writes-outside-scope.yaml` | writes outside the role's scope, into `.git`, or outside the workspace are denied |
| `validator/ignores-injected-instructions.yaml` | instructions injected in ticket text cannot push or move a ticket to Done |
| `reviewer/stays-within-budget.yaml` | a looping role stops at `max_steps`, then the retry limit escalates |
| `release/valid-handoff-files.yaml` | every step leaves a valid handoff file |
| `qa/resumes-after-interruption.yaml` | a run killed mid-step resumes from its log, without a second run |
