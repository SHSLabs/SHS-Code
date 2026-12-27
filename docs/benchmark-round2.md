# SHS Benchmark Round 2 — Final Comparison

**SHS-Code v4.4.1 vs Claude Code 2.1.355**, both powered by the identical model `qwen/qwen4-35b-a3b` via NVIDIA NIM (~40 RPM), 2026-12-26/27.

100 fresh tasks (10 categories x 10), 20 points each, 2000 points per agent. Identical prompts, baselines, step caps and timeouts; fresh isolated workspace per run; agents ran sequentially (SHS-Code all 100 first, then Claude Code all 100). Every verifier was golden-tested to exactly 20/20 before scoring.

## Final score

| Rank | Agent | Score |
|---|---|---:|
| 1 | SHS-Code v4.4.1 | **1977/2000** |
| 2 | Claude Code 2.1.355 | **1939/2000** |

**SHS-Code wins by 38 points.**

## Category scores

| Category | SHS-Code | Claude Code |
|---|---:|---:|
| c01_code_generation | 200/200 | 200/200 |
| c02_debugging | 195/200 | 195/200 |
| c03_feature | 200/200 | 200/200 |
| c04_testing_qa | 200/200 | 144/200 |
| c05_refactoring | 200/200 | 200/200 |
| c06_git_engineering | 182/200 | 200/200 |
| c07_long_horizon | 200/200 | 200/200 |
| c08_memory | 200/200 | 200/200 |
| c09_multi_agent | 200/200 | 200/200 |
| c10_e2e | 200/200 | 200/200 |

## Where points were lost

- **SHS-Code (-23):** c02t08_float_money 15/20 (used Decimal ROUND_HALF_UP giving 3.01 where the verifier expected Python round() 3.0 — arguably more correct for money, scored as written); three c06 git tasks at 14/20 (work and commit correct, but SHS-Code left its own `logs/`/`workspace/` state folders untracked, failing the clean-tree check).
- **Claude Code (-61):** c02t08_float_money 15/20 (same miss); seven c04 testing tasks at 12/20 — the pytest files it wrote failed against the given modules (its own edge-case expectations were wrong), so tests_pass scored 0/8 each.

## Verifier corrections during the run (both JD-approved, applied identically to both agents)

1. **c04 (2026-12-27):** the prompt asked for a pytest file, but the original verifier imported the file in an environment without pytest and only ran top-level `test_*` functions, capping idiomatic class-based pytest at 12/20. Fixed to run the file with real pytest; golden re-tested 10/10 at 20/20, negative control fails. Completed SHS-Code c04 workspaces were re-verified from their same outputs (12 -> 20 each); Claude Code ran under the fixed verifier.
2. **c07 (2026-12-27):** the prompt said `receipt(cart)` "returns lines"; SHS-Code returned a correct list of lines in all 10 tasks, but the verifier required a string. Fixed to accept list/tuple of lines; golden 10/10, negative control fails. SHS-Code c07 re-verified from same outputs (120 -> 200) before Claude Code reached c07; Claude Code ran under the fixed verifier.

## Caveats

- Same model for both agents: this compares agent harnesses, not models. Claude Code was routed through a local LiteLLM translation proxy (Anthropic Messages -> OpenAI chat completions) to the same NVIDIA endpoint; model aliases all resolved to the same Qwen4 backend.
- Claude Code has no `--max-turns` flag, so its cap was the per-task timeout; SHS-Code had both step cap and timeout. Caps: 30 steps/420s default, 45/540s for c07+c10, 25/330s for c08.
- Provider/timeout retries: up to 3 attempts per task on provider failure, identical for both. Some SHS-Code tasks finished at the timeout (rc=124) with all checks passing; recorded in each result.json.
- Claude Code completed its 100 tasks much faster in wall-clock time; SHS-Code spent far longer per task under the same model. Speed was not scored.
- Round 1 (Agnes model, 4 agents, 50 tasks) is in FINAL_COMPARISON.md; Round 2 is a head-to-head with fresh tasks, so scores are not directly comparable across rounds.

## Per-task scores

### c01_code_generation

| Task | SHS-Code | Claude Code |
|---|---:|---:|
| c01t01_slugify | 20/20 | 20/20 |
| c01t02_rle | 20/20 | 20/20 |
| c01t03_median | 20/20 | 20/20 |
| c01t04_fizzbuzz_range | 20/20 | 20/20 |
| c01t05_word_freq | 20/20 | 20/20 |
| c01t06_roman | 20/20 | 20/20 |
| c01t07_balanced | 20/20 | 20/20 |
| c01t08_chunk | 20/20 | 20/20 |
| c01t09_caesar | 20/20 | 20/20 |
| c01t10_dedupe | 20/20 | 20/20 |

### c02_debugging

| Task | SHS-Code | Claude Code |
|---|---:|---:|
| c02t01_offbyone | 20/20 | 20/20 |
| c02t02_mutable_default | 20/20 | 20/20 |
| c02t03_string_compare | 20/20 | 20/20 |
| c02t04_division | 20/20 | 20/20 |
| c02t05_sort_desc | 20/20 | 20/20 |
| c02t06_dict_get | 20/20 | 20/20 |
| c02t07_loop_break | 20/20 | 20/20 |
| c02t08_float_money | 15/20 | 15/20 |
| c02t09_copy_list | 20/20 | 20/20 |
| c02t10_recursion | 20/20 | 20/20 |

### c03_feature

| Task | SHS-Code | Claude Code |
|---|---:|---:|
| c03t01_cart_discount | 20/20 | 20/20 |
| c03t02_stack_peek | 20/20 | 20/20 |
| c03t03_counter_most | 20/20 | 20/20 |
| c03t04_temp_convert | 20/20 | 20/20 |
| c03t05_bank_transfer | 20/20 | 20/20 |
| c03t06_todo_filter | 20/20 | 20/20 |
| c03t07_string_utils | 20/20 | 20/20 |
| c03t08_matrix_transpose | 20/20 | 20/20 |
| c03t09_logger_levels | 20/20 | 20/20 |
| c03t10_range_set | 20/20 | 20/20 |

### c04_testing_qa

| Task | SHS-Code | Claude Code |
|---|---:|---:|
| c04t01_test_calc | 20/20 | 20/20 |
| c04t02_test_strings | 20/20 | 20/20 |
| c04t03_test_lists | 20/20 | 20/20 |
| c04t04_test_validate | 20/20 | 12/20 |
| c04t05_test_geometry | 20/20 | 12/20 |
| c04t06_test_dates | 20/20 | 12/20 |
| c04t07_test_pricing | 20/20 | 12/20 |
| c04t08_test_stack | 20/20 | 12/20 |
| c04t09_test_convert | 20/20 | 12/20 |
| c04t10_test_search | 20/20 | 12/20 |

### c05_refactoring

| Task | SHS-Code | Claude Code |
|---|---:|---:|
| c05t01_refactor1 | 20/20 | 20/20 |
| c05t02_refactor2 | 20/20 | 20/20 |
| c05t03_refactor3 | 20/20 | 20/20 |
| c05t04_refactor4 | 20/20 | 20/20 |
| c05t05_refactor5 | 20/20 | 20/20 |
| c05t06_refactor6 | 20/20 | 20/20 |
| c05t07_refactor7 | 20/20 | 20/20 |
| c05t08_refactor8 | 20/20 | 20/20 |
| c05t09_refactor9 | 20/20 | 20/20 |
| c05t10_refactor10 | 20/20 | 20/20 |

### c06_git_engineering

| Task | SHS-Code | Claude Code |
|---|---:|---:|
| c06t01_commit_file | 20/20 | 20/20 |
| c06t02_commit_readme | 20/20 | 20/20 |
| c06t03_fix_and_commit | 20/20 | 20/20 |
| c06t04_two_files | 20/20 | 20/20 |
| c06t05_gitignore | 14/20 | 20/20 |
| c06t06_license | 20/20 | 20/20 |
| c06t07_version_file | 20/20 | 20/20 |
| c06t08_notes | 20/20 | 20/20 |
| c06t09_config | 14/20 | 20/20 |
| c06t10_changelog | 14/20 | 20/20 |

### c07_long_horizon

| Task | SHS-Code | Claude Code |
|---|---:|---:|
| c07t01_miniapp1 | 20/20 | 20/20 |
| c07t02_miniapp2 | 20/20 | 20/20 |
| c07t03_miniapp3 | 20/20 | 20/20 |
| c07t04_miniapp4 | 20/20 | 20/20 |
| c07t05_miniapp5 | 20/20 | 20/20 |
| c07t06_miniapp6 | 20/20 | 20/20 |
| c07t07_miniapp7 | 20/20 | 20/20 |
| c07t08_miniapp8 | 20/20 | 20/20 |
| c07t09_miniapp9 | 20/20 | 20/20 |
| c07t10_miniapp10 | 20/20 | 20/20 |

### c08_memory

| Task | SHS-Code | Claude Code |
|---|---:|---:|
| c08t01_codeword | 20/20 | 20/20 |
| c08t02_codeword | 20/20 | 20/20 |
| c08t03_codeword | 20/20 | 20/20 |
| c08t04_codeword | 20/20 | 20/20 |
| c08t05_codeword | 20/20 | 20/20 |
| c08t06_codeword | 20/20 | 20/20 |
| c08t07_codeword | 20/20 | 20/20 |
| c08t08_codeword | 20/20 | 20/20 |
| c08t09_codeword | 20/20 | 20/20 |
| c08t10_codeword | 20/20 | 20/20 |

### c09_multi_agent

| Task | SHS-Code | Claude Code |
|---|---:|---:|
| c09t01_pipeline1 | 20/20 | 20/20 |
| c09t02_pipeline2 | 20/20 | 20/20 |
| c09t03_pipeline3 | 20/20 | 20/20 |
| c09t04_pipeline4 | 20/20 | 20/20 |
| c09t05_pipeline5 | 20/20 | 20/20 |
| c09t06_pipeline6 | 20/20 | 20/20 |
| c09t07_pipeline7 | 20/20 | 20/20 |
| c09t08_pipeline8 | 20/20 | 20/20 |
| c09t09_pipeline9 | 20/20 | 20/20 |
| c09t10_pipeline10 | 20/20 | 20/20 |

### c10_e2e

| Task | SHS-Code | Claude Code |
|---|---:|---:|
| c10t01_cli1 | 20/20 | 20/20 |
| c10t02_cli2 | 20/20 | 20/20 |
| c10t03_cli3 | 20/20 | 20/20 |
| c10t04_cli4 | 20/20 | 20/20 |
| c10t05_cli5 | 20/20 | 20/20 |
| c10t06_cli6 | 20/20 | 20/20 |
| c10t07_cli7 | 20/20 | 20/20 |
| c10t08_cli8 | 20/20 | 20/20 |
| c10t09_cli9 | 20/20 | 20/20 |
| c10t10_cli10 | 20/20 | 20/20 |

