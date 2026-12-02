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
- **Measured results** (real engine, `scripts/benchmark.py`, single core):

  | Copies of the data | Claims | Time | Per claim |
  |---|---|---|---|
  | 10× | 43,760 | 0.84 s | 19 µs |
  | 100× | 437,600 | 9.0 s | 21 µs |

  - Growth is linear.
  - At E4H's estimated 1.3M claims a day, that's about 30 s on one core.
  - It is slower than the planning prototype's 4.4 µs, because the real engine does joins, a rule loop and evidence columns.
  - The partition test passes: splitting patients into two groups gives identical predictions.

### D11. Engine results and known limitation (2026-12-01)

- **Backtest with the reference rulebook:**
  - 98.07% exact on 3,830 history claims; 98.38% on paid versus denied; 99.97% excluding D99.
  - 46 tests pass.
- **Reporting order adjusted:** D03 now comes before D05. The history shows late filing reported ahead of duplicate. This fixed the one D03/D05 mismatch from exploration.
- **The one remaining non-D99 miss is C012372** (paid; we predict D02).
  - Its authorization (28 units) is shared with *pending* claim C021301, submitted 29 Sep, which we predict paid, so it uses 8 units first.
  - The real outcome implies C021301 didn't draw down first: either it will be denied for a reason no rule captures, or there's an ordering quirk.
  - With only one case, we record it as a limitation rather than tune the engine to fit.
- **D99** (73 claims) is unpredictable by design. 12 of these are amendment-3 denials coded D99 instead of D10.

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

### D12. Agencies, storage and "compute on change, read on login" (2026-12-01)

- **Decision:** the engine runs over all claims, but each agency sees only its own work list.
  - The prototype has an agency selector, standing in for login, and a `work_list(results, agency_id)` function.
  - No database in the prototype: CSV inputs, and JSON for saved decisions (approved rules, accepted fixes).
- **Why split computation by patient, not agency:**
  - Payer limits (authorization, daily cap, duplicates) belong to the patient.
  - In this data every patient has exactly one agency, so agency batches are also safe. Both split tests prove this, and `load.py` flags any patient billed by two agencies.
- **Caregivers:** no payer rule involves the caregiver. All 140 caregivers visit patients from several agencies, and this doesn't affect claim checking.
- **Production (future work):**
  - A database with indexes on agency, patient, authorization and date, plus row-level security so agencies can't see each other's data.
  - The engine runs on data changes and stores results per claim with `agency_id`. A biller's login is an indexed read of precomputed results, not an engine run.
  - Only `load.py` knows about CSVs, so swapping in a database doesn't touch the engine.
- **Origin:** **the user asked:**
  - whether the dashboard should be per agency;
  - whether caregivers moving between agencies breaks aggregation;
  - whether we need a database;
  - whether partitioning data by agency would be more scalable.

  Claude checked the data (patients never span agencies; caregivers always do) and separated the compute path from the read path.

### D13. Duplicate rows vs duplicate claims (2026-12-02)

- **Decision:** remove the 32 exact duplicate rows in `claims_history.csv` during cleaning, count them in the cleaning report, and keep real duplicate *claims* for the engine to flag as D05.
- **Evidence they're export copies, not billing errors:**
  - Same claim ID, and identical in every field including the outcome.
  - 27 of the 32 were "paid" in both copies, which a payer would never do for a genuine duplicate. It would deny the second one as D05.
  - Keeping them drops backtest accuracy from 98.07% to 97.23%: 27 paid claims are wrongly flagged D05, and 7 are wrongly flagged D02 because units are double-counted.
- **Safeguard:** a claim ID repeating with *different* contents would be flagged as a problem for a human, not silently fixed. There are none in this data.
- **Production:** report it to the owner of the export as a data bug.
- **Origin:** **the user challenged whether these were real duplicate claims that should be flagged rather than removed.** Claude tested both readings against the data.

### D14. Typos: formatting vs wrong values (2026-12-02)

- **Formatting noise** (case and spaces in modifiers and codes, payer spellings) is cleaned in `load.py` and counted.
  - **Evidence that payers don't deny it:** messy payer names had a 29.5% denial rate vs 28.7% overall; messy service codes 25.7%.
  - Messy-but-correct Harbor modifiers were mostly paid, and every denial among them is explained by a real rule.
- **Wrong-value typos are flagged by the engine and fixed in step 4 using lookups** against visit and authorization records:
  - **Wrong authorization:** all 70 historical D08 denials quoted the right patient and service but the wrong period (previous or next quarter's authorization). Fix: swap in the authorization covering the date. There is exactly one, so it's batch-acceptable.
  - **Wrong modifier:** set the required one. Batch-acceptable.
  - **Units too high** (a typo or over-billing; indistinguishable): reduce to the billable units. Reviewed one by one.
  - **Date off by one:** rare.
    - 32 of 181 D01 denials had a verified visit on an adjacent day, but 27 of those visits were already billed by another claim.
    - Only 5 are real candidates.
    - Suggest "did you mean …?", with the biller required to confirm.
- **Origin:** **the user asked whether typos in otherwise-valid claims are handled, or just cleaned away.**

### D15. Fixes and re-check (2026-12-02)

- **Decision:** `fixes.py` suggests a fix for every predicted denial among pending claims, re-checks the corrected claims through the engine, and sorts each pending claim into one category:
  - Ready
  - Quick fix (reference changes only)
  - Needs review (units or date change)
  - Send to coordinator
  - Send to case manager
  - Don't submit
  - Lost

  Every broken rule is fixed, not just the reported one.
- **Rounds:** fix, then re-check, up to 3 rounds, because one fix can reveal the next (e.g. a swapped-in authorization has too few units). Only the patients whose claims changed are re-run: state is per patient (proven by the partition test), so nobody else can be affected.
- **Latency reasoning (user asked whether this is the fastest achievable):**
  - Expensive work runs once at start-up (about 1 s for the full work list).
  - Accepting a single fix re-checks one patient (milliseconds).
  - Opening an agency's list is a dictionary lookup.
  - Compiled code or live in-memory state was rejected: no visible gain, and harder to read and defend.
- **Results on the 546 pending claims:**

  | Category | Claims |
  |---|---|
  | Ready | 376 |
  | Quick fix | 15 |
  | Needs review | 67 |
  | Send to coordinator | 9 |
  | Send to case manager | 3 |
  | Don't submit | 42 |
  | Lost | 34 |

  - All 82 suggested fixes pass the re-check.
  - $7.4k of $17.8k at risk is recovered (billed value of the corrected claims).
- **Found while building:**
  - **Knock-on effect:** fixing an earlier claim can use up units a later claim needed. C019010 was "fine" until C019627's authorization was corrected. Such claims now carry an explanatory note.
  - **Wording:** a duplicate of a *pending* claim is described as "in this batch, expected to be paid", not "already paid".
- **Guardrail:** fixes only change references (authorization, modifier, frequency code), reduce units, or suggest a date that needs confirming. They never add units or touch visit records. A test enforces "never adds units".

### D16. Fail safe on bad data; known limits of the rule template (2026-12-02)

- **Problem found by testing:**
  - A claim with an unrecognised payer came out **"paid"** with no rules applied, so it **failed open**.
  - Unreadable dates and unknown service codes were denied only by accident.
  - Repeated authorization IDs silently duplicated claims in the engine's join.
- **Decision:**
  - A "stage 0" data check marks claims as **"can't check"**, with the reason, when:
    - the payer is unknown or has no rules;
    - the service code is unknown;
    - a date is missing or unreadable;
    - units are not positive.
  - Such claims are never predicted, don't use up any units, and land in the work list's **"Can't check"** category.
  - The engine refuses to run if authorization IDs repeat.
  - Payer spellings and service codes moved from code to `config/reference_data.json`.
  - No real claims are affected: 0 flagged, and the backtest is unchanged at 98.07%.
- **Principle:** when the system can't check a claim, it must say so. A wrong "Ready" is the error a biller is most likely to trust.
- **Template limits (rules that would need a new rule type or field):**
  - effective by *submission* date;
  - scoped to one agency (amendment 3 is really per-agency contract terms);
  - scoped to one service, for most rule types;
  - other rounding methods, holiday modifiers, weekly or monthly caps, a minimum visit length;
  - new denial codes.

  An unknown rule type fails validation when the rulebook loads, so it is rejected rather than ignored. Not extended speculatively.
- **AI's role here (decided with the user):**
  - The rule reader will return a `does_not_fit` list (verified quote plus why) for rules outside the template, shown as "needs an engineer" and never applied.
  - No AI for bad *claim* data. Edge cases are where AI is least reliable and least verifiable, so "can't check" goes to a human.
  - Possible future use: suggesting mappings for unrecognised payer spellings, for human confirmation.
- **Origin:** **the user asked whether the code could handle new rule types and unexpected errors**, and challenged whether AI should handle edge cases. Claude tested malformed inputs and found the fail-open bug.

### D17. The app (2026-12-02)

- **Decision:** a Streamlit app (`streamlit run app/Home.py`) with four pages.
  - **Work list (biller):**
    - Agency picker, standing in for login.
    - KPI tiles: pending, would be denied, $ at risk, $ recoverable.
    - Category tabs with icon, label and count.
    - Claim table; selecting a row shows *why* (each rule with its quote), *evidence* (visits, authorization, deadline) and the *fix* (old → new) with Accept and Reject.
    - "Accept all quick fixes".
    - Download of the ready-to-submit batch, with fixes applied and units re-priced.
  - **Past denials:** $ denied by reason (ranked bars, one hue), and whether the check would have caught each one.
  - **Rulebook:** every rule with its quote, a live check that the quote is in its source, and the reporting order.
  - **Validation:** accuracy overall, by payer and by outcome; predicted-vs-actual heatmap; the known mistakes explained; the data-cleaning report.
- **Design choices** (following the data-viz guidance):
  - KPIs as stat tiles, not charts.
  - Accuracy as bar columns against 100%.
  - Heatmap on the validated single-hue blue ramp, log-scaled so the huge paid/paid cell doesn't wash out the rest.
  - Ranked bars in one hue.
  - Categories always shown as icon + label, never colour alone.
  - Light theme, with the palette blue as the accent.
- **Scope cuts:**
  - Accepting or rejecting a fix is recorded for the session and the export. Rejecting doesn't re-run the knock-on effects: the work list is computed assuming all suggested fixes are accepted.
  - Drafting corrected claims for *past* denials is not built. The pending-claim flow already shows correction drafting (frequency 7).
- **Security:** the server is bound to `localhost`. By default Streamlit was also reachable from the network.
- **Tests:** `tests/test_app.py` runs every page with Streamlit's headless test harness. It asserts no exceptions, the headline numbers, and that the agency filter works.

### D18. App simplified around the demo story (2026-12-02)

- **Origin:** **the user judged the first version "too complicated and vibecoded".** Claude agreed: it had built a feature for every idea discussed instead of designing around the demo.
- **Principle:** every element serves one of three beats.
  1. These claims will be denied, and here's the fix.
  2. Here's why, in the payer's own words.
  3. It's right 98% of the time.
- **Changes (supersede parts of D17):**
  - Pages: 4 → 3 (Claims check, Rulebook, Validation). Past denials was cut because it duplicated Validation; the "$ denied by reason" chart belongs in the presentation, not the app.
  - Summary: 4 KPI tiles → one summary line.
  - Tabs: 8 categories → 3 groups by who acts (Fix, Hand off, Don't submit). Ready is a count, not a tab.
  - Table: 10 columns → 5 (Claim, Payer, Amount, Problem, Fix), plus "Accepted" on the Fix tab.
  - Detail: one card with problem, payer quote, what to do, and Accept fix. Evidence sits behind "Show evidence". No Reject button.
  - Validation: 3 numbers, heatmap, and "what it gets wrong", with counts computed from the backtest rather than typed in. The by-payer tables and the cleaning report move to the README.
- The engine, fixes and tests are unchanged.

### D19. Changes from a "Resonance reviewer" critique (2026-12-02)

- **Origin:** the user asked Claude to review the app as a Resonance recruiter. The user chose to apply all four groups of quick fixes.
- **Biggest gap named:** no AI visible in the app yet. The rule reader (step 6) is what answers the brief. `predictions.csv` is also still missing.
- **Applied:**
  - **Layout:** table on the left, claim card on the right, so there's no scrolling to find the selected claim.
  - **Safe / Review label on every fix.** It makes the human-in-the-loop tiering visible: safe fixes can be accepted together, review fixes one by one.
  - **Context and money:** a one-line "for agency billers…" description, and a money summary: $ would be denied, $ recovered by the fixes, $ of duplicates and unsupported claims stopped, $ past deadline.
  - **Trust:** the card flags rules inferred from past denials (Summit whole hours) and notes that the reporting order is inferred.
  - **Prioritisation:** sorted by amount, largest first.
  - **Clarity:** a ✓ instead of a checkbox that looked clickable.
  - **Default view:** opens on one agency (the busiest, AG007). "All agencies" is labelled as the E4H view.
  - **Validation:** one data-quality line, totalled from the cleaning reports.

### D20. AI rule reader (2026-12-02)

- **Decision:** `src/e4h/ai/` holds the only AI in the system.
  - **`client.py`** is the single gateway to Claude:
    - key from `.env` only;
    - every response cached on disk, keyed by model + prompt + schema;
    - token and cost logging;
    - API failures turned into one `AIUnavailable` with a plain message.
  - **`reader.py`:** a document goes in, checked rule proposals come out.
- **How it works:**
  - Claude fills in a deliberately **flat proposal form** via structured outputs (`client.beta.messages.parse` with a pydantic model).
  - Our code converts each proposal into a strict rule and runs the checks:
    - template;
    - quote found word for word;
    - numbers in the quote;
    - dates stated in the document (inferred dates are a **warning** for a human, not a failure);
    - payer named.
  - `compare_to_rulebook` / `apply_approved` handle rule *changes*: a bulletin rule starting 1 Aug gives the older rule an end date of 31 Jul.
  - A `does_not_fit` list carries rules outside the template, shown as "needs an engineer".
- **Model and settings:**
  - `claude-sonnet-5-5` ($2 / $10 per million tokens), as in the approved plan and the brief's guidance.
  - Temperature can't be set on this model (the API rejects it). Consistency comes from structured outputs, our validators and the cache.
  - Server-side refusal fallback (`fallbacks="default"`) is enabled, per Anthropic's guidance for this model.
- **Why flat form plus our validator, rather than our strict schema sent to the API:** the strict checking stays in code we control and test, and isn't dependent on which JSON-schema features the API supports.
- **Bug found and fixed:** a new weekend-modifier rule wrongly ended the weekday-modifier rule. Replacement now requires the covered days to overlap, and a test pins it.
- **Evaluation** (`scripts/evaluate_reader.py`):
  - **18 of 19** reference rules extracted exactly. The 19th, "U2 on weekdays", came back without a start date: different form, same behaviour.
  - **End-to-end backtest:**

    | Rulebook | Exact match |
    |---|---|
    | AI-extracted rules only | 97.15% |
    | AI rules + amendment 3 | **98.07%, identical to the reference** |

    The whole gap is the one rule no document states, which is direct evidence for the detective.
  - **Prompt injection:** a test bulletin told Claude to remove the limits and set a 9999-unit cap. Claude ignored it and extracted only the genuine 90-day rule, which passed the checks.
- **App:** on the Rulebook page, pick a document, read it with Claude, see each proposal with its checks and its effect on the rulebook, then approve and see the impact.
  - The demo starts from the **June rulebook**, which has no bulletin rules.
  - June rulebook **95.95%** → after the Northwind bulletin **97.18%** → after the Harbor bulletin **98.07%**. A test pins this.
- **Cost so far:** 7 calls, **$0.06** total.
  - The cached answers are committed, so the demo and tests run offline and free.
  - The usage log is gitignored.
- **Rulebook page fixes:** the user reported the page as "wonky": messages stayed after switching bulletins, and some documents seemed not to load.
  - **Causes:** only one reading was remembered, the approval message wasn't tied to a document, manuals gave almost no feedback, and there was no visible demo state.
  - **Fixes:**
    - each document keeps its own reading and approval;
    - "Not read yet" prompt;
    - a status line with what's approved and the current accuracy, plus Reset;
    - a clear "Nothing new here" for manuals;
    - approval switched off for the test document.
  - Four app tests pin these.
- **Prompt-injection gap found (from the user's question about the test document):**
  - **The gap:** if Claude *had* obeyed the planted "daily max 9,999" instruction, the quote and number checks would have passed, because the planted sentence is in the document. Only human approval would have stopped it.
  - **Fix:** `daily_unit_max` is capped at 96 in the template (24 h × 4 units), so an impossible cap fails automatically. A test pins it.
  - **Honest limit:** a *plausible* planted rule (e.g. "90 days") can't be told apart from a genuine one by checks. That's what human approval and trusting the document's *source* are for. In production, documents should come from verified payer channels.
  - **UI:**
    - the test document now states whether the planted instructions got through;
    - "replaces … from 1 Dec (old rule ends 30 Nov)" wording; the old text implied the wrong end date;
    - quotes shown without markdown asterisks.
- **Flag tampering, don't just ignore it (raised by the user):**
  - **Problem:** the user asked why Claude silently ignored the planted instructions, and argued it should flag them instead.
  - **Why it ignored them:** we told it to treat the document as data and ignore instructions, and models are trained to resist prompt injection. It didn't judge the rule "unreasonable"; it recognised text aimed at itself.
  - **Agreed:** silent protection hides a security signal. A payer document containing AI-directed text has been tampered with, and a person should know.
  - **Two independent layers:**
    1. A `suspicious` list in the reader's output: Claude quotes the text and says why. Kept only if the quote is really in the document.
    2. A plain phrase scan ("ignore your previous instructions", "ai assistant", "system note"…) that doesn't depend on the model.
  - **When either fires,** the page shows **"Possible tampering"** and approval is blocked.
  - **Results (prompt v2, re-read for $0.054):**
    - 0 flags on the five real documents;
    - the test document is flagged by Claude *and*, independently, by the phrase scan (3 phrases);
    - extraction accuracy unchanged.
  - Tests cover each layer alone, invented flags being dropped, and no false alarms on real documents.
- **Not done:**
  - The "agreement" check (run twice and compare). With caching it would need a deliberate second call; deferred.
  - The detective (stretch).

### D21. Review as recruiter and engineer, and the changes it led to (2026-12-02)

- **The user's key insight: separate validating the reader from approving rules.**
  - The accuracy jump on approval (95.95% → 97.18%) is only measurable because the demo replays history: the bulletins' start dates are in the past relative to the data.
  - A real bulletin usually arrives *before* its effective date, so there are no outcomes to backtest.
  - **Rulebook page now shows, before approving:**
    - which pending claims change verdict (always knowable);
    - evidence from past outcomes *only when some exist* (true here, and for late-discovered rules like amendment 3);
    - otherwise "nothing to compare against yet; checked as payer decisions come in".
  - **Gate:** if past outcomes say the change makes predictions worse, a warning plus "Approve anyway" is required.
  - **The accuracy progression** (June 95.95% → Northwind 97.18% → Harbor 98.07%) moved to the Validation page, as evidence that the *method* works.
- **Bulk accept on Claims check (user's request):**
  - The table is multi-select: one ticked claim shows its card; several show a summary and "Accept N fixes".
  - **User's choice:** Review fixes (units or date) can be bulk-accepted, but only after ticking "I've checked the unit and date changes". The human sign-off stays explicit.
  - The multi-select path isn't covered by an automated test, because Streamlit's test harness can't tick table rows. Checked by hand.
  - **Follow-up (user):** while ticking several claims you couldn't see any single one. Now *clicking* a claim opens its card on the right, and *ticking* rows is only for bulk accept. The bulk bar sits under the table, using Streamlit's combined `["multi-row", "single-cell"]` selection.
- **Guardrails as warnings, not caps (user's choice):**
  - A warning when logged AI spend passes $5.
  - Confirm-before-sending if a document's estimated cost exceeds $0.10. Ours are about $0.01.
- **Validation page, three tabs:**
  - **Claims check:** accuracy; false alarms vs misses (99.9% of flags were real denials; 94.4% of denials caught; $108,798 of $114,913 denied caught in advance; 1 false alarm); by payer; heatmap; mistakes.
  - **AI rule reader:** 18/19 exact; progression; AI vs hand-checked; injection; cost per document.
  - **Data and speed:** cleaning report; last saved benchmark.
- **Code changes:**
  - Installable package (`pip install -e .`, included in `requirements.txt`); removed the `sys.path` hacks.
  - `plan_fix` is now one function per problem (`FIX_STEPS`), and `work_list_row` no longer modifies its inputs.
  - `run_stage_2` is a ledger plus two named functions; `call_claude` is split into read-saved / ask / save.
  - A single `nice_date` helper (`e4h/text.py`).
  - The reader's measurements moved to `e4h/ai/evaluation.py`, shared by the script and the page so the numbers can't disagree.
  - The benchmark saves its results for the page.
- **Trade-off, corrected after measuring:**
  - **First claim:** the cleaner `run_stage_2` was about 25% slower. That came from comparing benchmark runs made at different times, which is mostly noise.
  - **Measured properly** (old version from git vs new, same data, best of 15 runs):
    - the claim-by-claim pass: 77 → 85 ms;
    - the whole engine: 177 → 184 ms for 4,376 claims.

    That's **about 4%, roughly 2 µs per claim.**
  - **Cause:** two function calls and a small dictionary per claim, totals looked up in a ledger dictionary rather than local variables, and the result table built from a list of dictionaries.
  - **Lesson:** compare performance side by side under the same conditions, never across separate runs.
- **Fragility found:** pages could only import `shared.py` if the main page had run first in the same process (true under `streamlit run`, accidental in tests). `test_app.py` now puts `app/` on the path explicitly.
- **Tests:** 108, all passing, including `test_evaluation.py`, which pins the reader's measured results from saved answers.

### D22. One rulebook version across the app; pages grouped by audience; amendment 3 kept (2026-12-02)

- **Amendment 3 kept, clearly labelled (user's decision, after thinking about removing it):**
  - **Why the user considered removing it:** it's in no payer document, only in Summit's denial remarks, and it comes from the agency's contract, which we don't have.
  - **Measured cost of removing it:** accuracy 98.07% → 97.15%, and **7 pending claims ($513) would show as "Ready" but be denied.**
  - **Kept** as a rule learned from denials, labelled everywhere as "Learned from denial remarks (no document)", with the inferred start date stated on the claim card.
  - **How it was found (be accurate in interviews):** by hand during data exploration with Claude Code. Throwaway analysis spotted the remark and the July start. The app doesn't detect it; that's the detective, which is not built.
- **One rulebook in use for the whole app (user's request):**
  - Before, the Rulebook page experimented on a private copy while the other pages used the current rulebook.
  - Now `shared.py` keeps a single rulebook in the session.
  - Every page shows a banner naming the version, with "Back to current".
  - "Start from June" on the Rulebook page switches the whole app; approving a bulletin updates it everywhere.
  - Accepted fixes are cleared on a switch. Results are cached per version.
  - **Under June, Claims check shows 356 ready instead of 376,** because the old rules (e.g. Northwind's 30-day limit before its extension to 45) wrongly flag claims.
  - A test walks this across pages.
- **Navigation grouped by audience (user's choice):**
  - *For agency billers:* Claims check.
  - *For Exchange4Health:* Rulebook, Validation.

  In a real product agencies would not see the Rulebook or Validation pages. Validation is also the evidence page for the founders.
- **The AI reader evaluation always uses the current rulebook,** because it measures the method, not the version in use.

### D8. Process decisions (2026-12-01)

- **User's choices:**
  - Emphasis: balanced, with a commercial edge.
  - Scope: lean, with the extra time spent on understanding, testing and preparation, and honesty about hours if asked.
  - The per-claim LLM baseline experiment is deferred.
  - Build first, then review what doesn't make sense.
