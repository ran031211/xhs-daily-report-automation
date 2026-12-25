# Architecture & Engineering Guardrails

This document explains the production pitfalls encountered when automating Xiaohongshu Juguang (聚光) daily ad reporting into Feishu Sheets, and how each module resolves them.

## 1. Juguang Export Column Ordering (`src/fetcher/juguang_exporter.py`)
- **Problem**: In Juguang's "自定义指标" dialog, exported CSV columns follow the **checkbox-selection order** rather than a fixed schema. Simply checking missing metrics appends them to the tail, breaking downstream Feishu column letters.
- **Solution**: Uncheck all non-anchor metrics first (preserving `creativityImage` so the Creative tab does not reset), then re-check the exact 24 `WANT_COLUMNS` sequentially. Validate the downloaded CSV immediately for column count (`27` for `main`, `28` for `search`/`crowd`), `笔记跳转链接` split column, and end column (`新增深度种草人群`).

## 2. Isolated Browser Sessions for Subdivide Reset
- **Problem**: Juguang's 「细分模式」 multi-select dropdown persists UI state within a browser session and collapses labels as `营销诉求 + 2`, making incremental unchecking fragile.
- **Solution**: Launch a fresh persistent-profile Playwright context for each of the 3 breakdowns (`main` / `search` / `crowd`), guaranteeing the dropdown always starts from `请选择` while retaining login cookies.

## 3. Header Protection & Tail-Row Cleanup (`src/pipeline/cleaner.py`, `syncer.py`)
- **Problem**:
  1. Writing a CSV with blank formula columns from `A1` overwrites existing header names (`品线`, `投放TA`, `内容类型`, `产品`).
  2. When a new date window has fewer rows than yesterday's sheet, stale tail rows remain at the bottom and corrupt `SUM` pivots.
- **Solution**:
  1. Inject `header_overrides` at row 1 when generating the upload CSV, plus provide `tools/restore_headers.py` for one-click recovery.
  2. Query `workbook-info` grid height before writing; if `grid_rows > new_last_row`, read and clear the tail range via `sheets +cells-clear`.

## 4. `LOOKUP(,-FIND(...))` Last-Match Priority & `#N/A` Read-Back Audit
- **Problem**: Campaign names evolve daily (new audiences / keyword groups). A naive substring match fails when short keywords swallow longer ones, or silently produces `#N/A` in pivot tables.
- **Solution**:
  1. Use `=IF(N{r}="","",IFERROR(LOOKUP(,-FIND({keywords},N{r}),{values}),""))` where `LOOKUP` returns the **last** matching entry—specific / new keywords at the tail naturally take precedence.
  2. After pushing formulas with `--copy-to-range`, automatically read back the full sheet to verify both **row count + spend sum reconciliation (`|diff| < 0.02`)** and **zero `#N/A` errors** (`src/pipeline/verifier.py`).

## 5. Cross-Period Execution Table Join with Fallback Columns
- **Problem**: Notes promoted in December may have been published in October or November execution sheets, and older monthly sheets occasionally rename or omit headers.
- **Solution**: `load_execution_lookup()` scans monthly sheets newest-first, normalizes whitespace in `笔记ID`, deduplicates keeping the latest entry, and falls back to configured fixed column indices (`default_cols`) if a header name is missing.
