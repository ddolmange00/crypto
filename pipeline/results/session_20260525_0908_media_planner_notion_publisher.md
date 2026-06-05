# Session Result - Media Planner and Notion Publisher Integration

## Work goal

Add the Media Planner role immediately and integrate Notion publishing into the
CRYPTO_PROJECT blog workflow so media-heavy posts and Notion uploads can be
handled through explicit specialist roles.

## Files inspected

- `AGENTS.md`: active role delegation rules.
- `pipeline/orchestrator.md`: role routing table and recommended agent mix.
- `pipeline/blog/README.md`: active blog workflow.
- `pipeline/prompts/blog_writer.md`: existing blog writer prompt.
- `pipeline/prompts/blog_reviewer.md`: existing blog reviewer prompt.
- `scripts/fetch_unsplash.py`: media helper with stale STOCKBOT_V2 `.env` fallback.
- `scripts/request_blog_post.py`, `scripts/blog_review.py`, `scripts/render_diagrams.py`, `scripts/blog_image_cleanup.py`: blog workflow scripts.
- `pipeline/improvements/PROJECT_FILE_INDEX.md`, `pipeline/improvements/README.md`: process/file indexes.
- Memory notes: checked prior guidance to adapt adjacent STOCKBOT patterns to CRYPTO_PROJECT-local paths and avoid direct copying.

## Changed files

- `pipeline/prompts/media_planner.md`: new media planning role for diagrams, screenshots, charts, generated images, and stock-photo planning.
- `pipeline/prompts/notion_publisher.md`: new Notion publishing role for explicit user-approved Notion uploads.
- `pipeline/prompts/blog_writer.md`: added Media Planner handoff requirements.
- `pipeline/prompts/blog_reviewer.md`: added Notion-readiness check.
- `scripts/fetch_unsplash.py`: removed STOCKBOT_V2 `.env` fallback and made the helper CRYPTO_PROJECT-local.
- `pipeline/blog/README.md`: added Media Planner and Notion Publisher workflows.
- `AGENTS.md`: added Media Planner and Notion Publisher delegation rules.
- `pipeline/orchestrator.md`: added Media Planner / Notion Publisher routing and agent mixes.
- `pipeline/improvements/PROJECT_FILE_INDEX.md`: added media/notion prompt and asset path classifications.
- `pipeline/improvements/README.md`: added media/notion prompts to the process map.

## Summary

The blog team now has four official roles:

- Blog Writer: creates verified CRYPTOBOT blog drafts.
- Blog Reviewer: checks factual, safety, structure, and publication readiness.
- Media Planner: plans diagrams, charts, screenshots, generated images, and stock photos.
- Notion Publisher: uploads an approved draft to Notion only when 대표님 explicitly requests it and the target page/database is clear.

Notion publishing is treated as an external publishing action, not an automatic
step. The workflow requires draft verification, target confirmation, and
post-upload readback/link recording.

## Research / context checked

- Current blog team prompts and scripts.
- Current role orchestration rules.
- CRYPTO_PROJECT file index and blog workflow.
- Material intake records used or created: none.
- Agents / specialist roles used: Lead process pass; Media Planner and Notion Publisher roles defined.

## Tests run and result

- Command: `python3 -m py_compile scripts/fetch_unsplash.py scripts/request_blog_post.py scripts/blog_review.py scripts/render_diagrams.py scripts/blog_image_cleanup.py`
- Result: passed.
- Exact output or summary: no syntax errors.

- Command: `rg -n "Media Planner|Notion Publisher|media_planner|notion_publisher|노션|Notion|fetch_unsplash|STOCKBOT_V2|feedback_blog_team" AGENTS.md pipeline/orchestrator.md pipeline/blog/README.md pipeline/prompts scripts/fetch_unsplash.py pipeline/improvements/PROJECT_FILE_INDEX.md pipeline/improvements/README.md`
- Result: passed.
- Exact output or summary: new role references are linked; no stale `STOCKBOT_V2` or `feedback_blog_team` hits remain in active blog/media files.

- Command: `find pipeline/prompts -maxdepth 1 -type f -print | sort`
- Result: passed.
- Exact output or summary: confirmed `media_planner.md` and `notion_publisher.md` exist with the other role prompts.

## Risk / safety checks

- Mainnet endpoint inspection: no trading/execution code changed.
- Risk gate / reduce-only / duplicate guard impact: none.
- Secrets or `.env` value changes: none. Only lookup path logic in `fetch_unsplash.py` changed.
- Dependency changes: none.
- Publication safety: Notion publishing requires explicit user request, target confirmation, blog review, and secret/live/mainnet checks.

## Remaining concerns

- Actual Notion upload was not performed in this task. When 대표님 asks to upload, the Notion target page/database must be supplied or clarified.
- Media generation itself was not run; only the planning role and local media helper safety were added.

## Checks before next task

- For media-heavy blog drafts, use `pipeline/prompts/media_planner.md` after Blog Writer creates a draft.
- For Notion upload, use `pipeline/prompts/notion_publisher.md` only after 대표님 explicitly asks for upload/publish and provides or confirms the Notion target.
- Run `python3 scripts/blog_review.py <draft_path>` before Notion publishing.

## Phase impact

- Phase affected: Phase 7 cleanup/process infrastructure.
- Status change: none.
- Evidence: Media Planner and Notion Publisher prompts, role routing, and blog workflow docs added.

## Ideas found

- A future helper could convert a reviewed blog draft into a Notion-ready normalized Markdown/JSON block list before using Notion tooling.

## Applied now

- Added Media Planner role.
- Added Notion Publisher role.
- Connected both roles to AGENTS, orchestrator, blog README, and file indexes.
- Removed stale STOCKBOT_V2 fallback from Unsplash helper.

## Deferred to phase

- Deferred idea: Notion block normalization helper.
- Target Phase: Phase 7.
- Reason for deferral: optional publishing automation after manual Notion workflow is proven.

## Notes for PHASE_STATUS.md update

- Add this session result to Imported Session Results as Phase 7 process infrastructure.

## Safety confirmation

- Binance mainnet/live order path added or enabled: `no`
- Risk gate bypass added: `no`
- Stock-side behavior changed: `no`
