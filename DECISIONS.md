# Decision log

Each entry records what was decided, why, the evidence, the alternatives and the trade-offs. Each also records the **origin** (who raised it), so the "how I worked with AI" story stays accurate.

---

### D1. Problem focus: pre-submission claim checking with suggested fixes (2026-12-01)

- **Decision:** build a "check, fix, re-check" work list for agency billers. Prediction alone is not the headline; a verified fix is.
- **Evidence:**
  - 28.7% of history claims and 30.4% of billed dollars ($115k of $377k) were denied.
  - Of 170 predicted denials in the to-check set, 76 can be fixed by editing the claim, and all 76 pass a re-check (about $6.7k recovered).
  - All 145 historical D07/D08 denials had a valid authorization on file.
- **Alternatives:**
  - (A) Per-claim LLM classifier.
  - (D) Denial analytics dashboard.
  - (E) Rule discovery as a standalone product.
- **Origin:** Claude proposed the rules-engine-plus-AI-rulebook concept (C). **The user asked whether the assistant should also fix claims that are substantively correct but contain errors.** That prompted the fixability analysis and the reframing around fixes.

### D2. Claim checking is deterministic code, not AI (2026-12-01)

- **Decision:** a rules engine adjudicates all claims in submission order. No LLM call is made per claim.
- **Evidence:**
  - A throwaway rules replication matched 98.0% of history exactly. All errors but two are D99 noise.
  - Outcomes are stateful (authorization drawdown, Harbor's daily cap, duplicates), and the to-check claims interleave in time with the history.
  - Measured speed: about 4.4 µs per claim, or about 228k claims/s on one core.
- **Alternatives:** a per-claim LLM. It can't track state, isn't reproducible, and its cost scales with volume: about 1.3M calls a day at E4H scale.
- **Trade-offs:** 98% reflects synthetic data generated from rules, so real-world accuracy would be lower. Some rules are inferred from history, not documents (per-payer reporting order, Summit amendment 3).

### D3. Rule logic is code; rule parameters are data (2026-12-01)

- **Decision:**
  - A fixed library of tested rule-type functions.
  - Payer-specific values in `rulebook.json`, each with a verbatim source quote and an effective date.
- **Why:** the AI only fills in a form and never writes code. Changes need no deploy, everything is versioned and auditable, and it matches the standard claim-scrubber / decision-table pattern.
- **Alternatives:**
  - Hard-coding per payer: viable at 3 payers, but doesn't scale and would force the AI to write code.
  - AI-generated code.
  - An ML model.
  - A commercial rules engine.
- **Origin:** **the user asked whether "AI pre-filling rules" meant AI writing code, and who would validate it.** That led to this explicit separation and the six automatic checks: template, quote, number, agreement, backtest, impact preview.

### D4. Role of AI: keep the rulebook true (2026-12-01)

- **Decision:**
  - **MVP:** the rule reader. A document produces a pre-filled rule proposal, which is validated and then approved by a human.
  - **Stretch:** the rule detective. Unexplained denials trigger an alarm (code), then one AI call produces a hypothesis, which is backtested and then approved.
- **Evidence:**
  - **The user challenged whether a short bulletin really needs AI** ("surely it's easier for agencies to update themselves"). Claude tested this against the data: Harbor's weekend-modifier bulletin was mostly followed (36 of 39 weekend claims from September used U3).
  - The undocumented Summit amendment 3 caused denials every month from July to October.
  - So the reader's value is honestly framed as consistency and scale for a central E4H rules team, not "billers miss bulletins". The detective may be the most valuable AI piece.
- **Origin:** **the user asked whether the detective must run continuously.** That led to the alarm (cheap code, always on) plus investigator (AI, called rarely) design.
- **Trade-offs:** with 5 documents, the reader's value is modest. The 180-payer argument is reasoned, not demonstrated.

### D5. Post-denial safety net (2026-12-01)

- **Decision:** the same engine explains returned denials, shows the days left to resubmit, and drafts a corrected claim (frequency code 7 plus the original claim ID).
- **Origin:** **proposed by the user** ("if stuff still gets denied, check why and feed back to the biller"). The user also noted that the deadline may have passed by then.
- **Evidence:** about 6 of the 26 duplicate pending claims are resubmissions of denied claims sent as *new* claims, which will be denied again as duplicates.
- **Limitation:** the data has no remittance dates, so days left is approximate.

### D6. Autonomy and delivery model (2026-12-01)

- **Decision:**
  - Risk-tiered autonomy: formatting is automatic; unique-answer, same-amount fixes are batch-accepted; unit changes are reviewed one by one; upstream problems are routed to other roles.
  - Submitting, increasing a bill or editing evidence is never automatic.
  - Autonomy is earned through measured acceptance rates.
  - Checking is continuous. Results land in a prioritised work queue that billers work in batches, and push alerts are only for imminent deadlines.
- **Origin:**
  - **The user raised the risk of the human check becoming a bottleneck,** and asked about the industry standard on AI autonomy.
  - **The user suggested a "folder" or batch model instead of automatic alerts.** That matches the standard revenue-cycle work-queue practice and was adopted.
- **Scalability (asked by the user):**
  - Event-driven re-checks per patient amount to minutes of CPU time a day at E4H scale.
  - The real risk is alert fatigue, so notify only on status changes.

### D7. Stack (2026-12-01)

- **Decision:**
  - Python 3.13 in a venv.
  - pandas, Streamlit, anthropic, pydantic, python-dotenv, pytest.
  - File storage: read-only CSVs, a versioned JSON rulebook, and a cached LLM response store.
- **Why:**
  - It fits the user's Python background and the 2–4 hour guidance.
  - Streamlit is the standard for Python data prototypes.
  - Files keep everything reproducible and diffable.
- **Production alternative:** an event-driven API (FastAPI-style) inside E4H's billing UI, plus an indexed database and a running authorization ledger.
- **API key:** stored as `E4H_ANTHROPIC_API_KEY` in `.env`, deliberately not `ANTHROPIC_API_KEY`, to avoid overriding the Claude Code subscription login.

### D9. Engine performance design (2026-12-01)

- **Decision:**
  - **Stateless checks** (D01, D03, D04, D07, D08, D09, D10) are vectorised with pandas: whole-column operations and indexed joins.
  - **Stateful checks** (D02, D05, D06) run in a single pass in submission order, using dictionary state: O(n log n) to sort, then O(n).
  - No table scans anywhere.
  - No multiprocessing in the prototype, because process start-up costs more than the work itself at 4k claims.
  - **Parallel safety is proven, not assumed.** All state is keyed by patient, so a partition test asserts that running the engine per patient group gives identical results. A 100× synthetic scale benchmark measures linear growth.
- **Origin:** **the user asked whether the code was vectorised or parallelised.** Claude acknowledged that the planning-stage prototype was neither, and that it contained an O(claims × authorizations) lookup scan.
- **Production:** at E4H scale, partitioning by patient, indexed database lookups, event-driven re-checks and a running authorization ledger matter more than Python-level speed.

### D10. Reference rulebook (2026-12-01)

- **Decision:** `rulebooks/reference.json` holds 20 hand-checked rules from the five payer documents plus Summit amendment 3.
  - Every quote is verified word for word against its source file by a test.
  - The engine is built against it, and the AI rule reader will be scored against it.
- **Origin:** Claude suggested the user write it, for ownership. **The user chose to have Claude draft it** after discussing why it's needed. The user renamed it from "gold rulebook" to "reference rulebook" for plain English.
- **Judgement calls to review:**
  1. Harbor's 1 September modifier change is written as three rules: U2 all days until 31 Aug; U2 weekdays from 1 Sep; U3 weekends from 1 Sep.
  2. Amendment 3's source is a denial remark in the claims history. **Its 1 July start date is inferred from outcomes**, not documented.
  3. Harbor has no `filing_limit` rule, because its manual says it has no limit.
  4. The per-payer reporting order is inferred from the history.

### D8. Process decisions (2026-12-01)

- **User's choices:**
  - Emphasis: balanced, with a commercial edge.
  - Scope: lean, with the extra time spent on understanding, testing and preparation, and honesty about hours if asked.
  - The per-claim LLM baseline experiment is deferred.
  - Build first, then review what doesn't make sense.
