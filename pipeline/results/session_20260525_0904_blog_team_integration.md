# Session Result - Blog Team Integration

## Work goal

Integrate the blog-writing workflow into CRYPTO_PROJECT so a future request like
"블로그 글 생성해" can route to Blog Writer / Blog Reviewer roles and save drafts
under the crypto project.

## Files inspected

- `pipeline/blog/README.md`: existing blog draft folder notes and stale STOCKBOT SSOT reference.
- `pipeline/blog/*.md`: existing CRYPTOBOT blog draft style examples.
- `scripts/request_blog_post.py`: existing blog-team prompt generator; it pointed to `/Users/ljm/STOCKBOT_V2`.
- `scripts/blog_review.py`: existing blog draft checker.
- `scripts/render_diagrams.py`, `scripts/blog_image_cleanup.py`, `scripts/fetch_unsplash.py`: existing blog media helper scripts.
- `AGENTS.md`: active role-delegation instructions.
- `pipeline/orchestrator.md`: role routing table.
- `pipeline/improvements/PROJECT_FILE_INDEX.md`: file-role index.
- `pipeline/improvements/README.md`: improvements/process overview.
- Memory notes: checked prior guidance to reuse adjacent STOCKBOT patterns only after adapting them to CRYPTO_PROJECT instead of copying stock-specific paths/assumptions.

## Changed files

- `scripts/request_blog_post.py`: changed the root from STOCKBOT_V2 to CRYPTO_PROJECT, updated generated prompt text, and aligned the draft/checklist with CRYPTOBOT blog requirements.
- `scripts/blog_review.py`: updated references to CRYPTO_PROJECT blog prompts.
- `pipeline/prompts/blog_writer.md`: new Blog Writer prompt.
- `pipeline/prompts/blog_reviewer.md`: new Blog Reviewer prompt.
- `pipeline/blog/README.md`: converted blog folder docs to an active CRYPTO_PROJECT blog-team workflow.
- `AGENTS.md`: added Blog Writer / Blog Reviewer routing instruction.
- `pipeline/orchestrator.md`: added Blog Writer / Blog Reviewer to routing table, prompt map, and recommended agent mix.
- `pipeline/improvements/PROJECT_FILE_INDEX.md`: classified blog prompts and active draft/published folders.
- `pipeline/improvements/README.md`: added blog prompts and blog folder to the process map.

## Summary

CRYPTO_PROJECT now has an official blog team workflow:

- `Blog Writer` creates verified CRYPTOBOT development-log/blog drafts.
- `Blog Reviewer` checks factual safety, publication structure, secrets, live/mainnet claims, investment caution, CTA, tags, and media plan.
- `scripts/request_blog_post.py` now generates a CRYPTO_PROJECT-specific Blog Writer prompt and creates `pipeline/blog/drafts`, `pipeline/blog/drafts/assets`, and `pipeline/blog/published`.
- Existing root-level blog posts remain historical drafts; new drafts should go under `pipeline/blog/drafts/`.

## Research / context checked

- Existing blog examples and blog helper scripts.
- Current role-based agent delegation rules.
- Project file index and orchestrator.
- Material intake records used or created: none.
- Agents / specialist roles used: Lead process pass; Blog Writer and Blog Reviewer roles defined.

## Tests run and result

- Command: `python3 -m py_compile scripts/request_blog_post.py scripts/blog_review.py`
- Result: passed.
- Exact output or summary: no syntax errors.

- Command: `python3 scripts/request_blog_post.py --topic "Phase 2-D small-alt gate 구축기" --type tech | rg -n "CRYPTO_PROJECT|초안 저장 경로|15~20|STOCKBOT|pipeline/prompts/blog_writer|pipeline/blog/drafts"`
- Result: passed.
- Exact output or summary: generated prompt points to `/Users/ljm/CRYPTO_PROJECT/pipeline/blog/drafts/...`, references `pipeline/prompts/blog_writer.md`, and uses 15-20 tags. No STOCKBOT hit in output.

- Command: `rg -n "STOCKBOT_V2|feedback_blog_team" scripts/request_blog_post.py scripts/blog_review.py pipeline/blog/README.md pipeline/prompts/blog_writer.md pipeline/prompts/blog_reviewer.md`
- Result: passed.
- Exact output or summary: no stale STOCKBOT/blog memory references remain in the active CRYPTO blog-team files.

- Command: `find pipeline/blog -maxdepth 3 -type d -print | sort`
- Result: passed.
- Exact output or summary: `pipeline/blog`, `pipeline/blog/drafts`, `pipeline/blog/drafts/assets`, and `pipeline/blog/published` exist.

## Risk / safety checks

- Mainnet endpoint inspection: no execution code changed.
- Risk gate / reduce-only / duplicate guard impact: none.
- Secrets or `.env` value changes: none.
- Dependency changes: none.
- Publication safety: Blog Writer / Reviewer prompts explicitly block secrets, live/mainnet claims, unverified performance claims, and investment advice.

## Remaining concerns

- `scripts/fetch_unsplash.py` still has a fallback lookup to `/Users/ljm/STOCKBOT_V2/.env` for `UNSPLASH_ACCESS_KEY`; it was not changed because this task focused on blog generation routing and prompt creation. If the media workflow is used later, that fallback should be removed or made CRYPTO_PROJECT-local.
- A dedicated Media Planner prompt can be added later if blog posts start requiring frequent diagrams/images.

## Checks before next task

- When 대표님 asks for a blog post, use `pipeline/prompts/blog_writer.md` or run `python3 scripts/request_blog_post.py --topic "<topic>" --type tech`.
- Save new drafts under `pipeline/blog/drafts/`.
- Run `python3 scripts/blog_review.py <draft_path>` before calling a draft ready.

## Phase impact

- Phase affected: Phase 7 cleanup/process infrastructure.
- Status change: none.
- Evidence: Blog Writer/Reviewer prompts, CRYPTO_PROJECT-local prompt generator, and orchestrator routing added.

## Ideas found

- Add a dedicated Media Planner prompt if image/diagram planning becomes frequent.
- Remove or replace `scripts/fetch_unsplash.py`'s STOCKBOT_V2 `.env` fallback before using the media workflow.

## Applied now

- Officially integrated Blog Writer / Blog Reviewer roles into CRYPTO_PROJECT.
- Fixed blog prompt generation to target CRYPTO_PROJECT paths.
- Added active blog workflow documentation.

## Deferred to phase

- Deferred idea: dedicated Media Planner prompt.
- Target Phase: Phase 7.
- Reason for deferral: optional publication tooling.

- Deferred idea: make `fetch_unsplash.py` fully CRYPTO_PROJECT-local.
- Target Phase: Phase 7.
- Reason for deferral: media download workflow was not part of the current request.

## Notes for PHASE_STATUS.md update

- Add this session result to Imported Session Results as Phase 7 process infrastructure.

## Safety confirmation

- Binance mainnet/live order path added or enabled: `no`
- Risk gate bypass added: `no`
- Stock-side behavior changed: `no`
