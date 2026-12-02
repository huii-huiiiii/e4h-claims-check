# Decision log

I kept this log while building the project with Claude Code. Each entry records what was decided, why, the evidence, the alternatives and the trade-offs. Each also records **who raised it**, so it's an accurate record of how I worked with AI: which ideas and challenges were mine, which were Claude's, and where Claude got things wrong.

"Claude" below means Claude Code, the coding assistant. "E4H" is Exchange4Health.

## Summary

| # | Decision |
|---|---|
| D1 | Focus on checking claims before submission and suggesting verified fixes, not just predicting denials |
| D2 | Claim checking is deterministic code; no AI call per claim |
| D3 | Rule logic is tested code; payer-specific values are data with a source quote |
| D4 | AI's job is keeping the rulebook up to date (rule reader; the rule detective is future work) |
| D5 | The same engine explains returned denials and drafts corrected claims |
| D6 | Autonomy is tiered by risk; billers work from a queue, not alerts |
| D7 | Python, pandas, Streamlit, files instead of a database |
| D8 | Lean scope; the time went into understanding, testing and preparation |
| D9 | Column checks plus one ordered pass; splitting by patient is proven safe |
| D10 | A hand-checked reference rulebook to build against and to score the AI |
| D11 | Engine results: 98.07% exact, with every miss explained |
| D12 | Compute by patient, show by agency; no database in the prototype |
| D13 | Exact duplicate rows are export copies; real duplicate claims are flagged |
| D14 | Formatting noise is cleaned; wrong values are fixed from source records |
| D15 | Fixes are planned, re-checked and sorted into categories |
| D16 | Bad data is "can't check", never "ready" |
| D17 | First version of the app (later simplified) |
| D18 | The app simplified around the demo story |
| D19 | Changes from reviewing the app as a recruiter would |
| D20 | The AI rule reader, its safeguards and its evaluation |
| D21 | Approving a rule is separated from measuring accuracy; code review changes |
| D22 | One rulebook version across the app; pages grouped by audience |

---

### D1. Problem focus: check claims before submission and suggest fixes (2026-12-01)

- **Decision:** build a "check, fix, re-check" work list for agency billers. The headline is a verified fix, not just a prediction.
- **Evidence:**
  - 28.7% of past claims and 30.4% of billed dollars ($115k of $377k) were denied.
  - Of 170 predicted denials among the claims waiting to be submitted, 76 can be fixed by editing the claim, and all 76 pass a re-check (about $6.7k recovered at the time; $7.4k after later improvements).
  - All 145 past D07/D08 denials (missing or invalid authorization) had a valid authorization on file.
- **Alternatives considered:**
  - Asking an LLM about each claim.
  - A denial analytics dashboard.
  - Rule discovery as a standalone product.
- **Who raised it:** Claude proposed the rules engine with an AI-maintained rulebook. **I asked whether the assistant should also fix claims that are basically correct but contain errors.** That led to measuring how many denials are fixable, and to reframing the work around fixes.

### D2. Claim checking is deterministic code, not AI (2026-12-01)

- **Decision:** a rules engine judges every claim, in submission order. No AI call is made per claim.
- **Evidence:**
  - A quick replication of the payer rules matched 98.0% of past outcomes exactly. All errors but two were D99 "contact payer" denials, which no rule explains.
  - Outcomes depend on earlier claims (authorization balances, Harbor's daily cap, duplicates), and the claims waiting to be submitted interleave in time with the history.
  - Speed: microseconds per claim.
- **Alternative:** an LLM per claim. It can't keep track of balances across claims, doesn't give the same answer every time, and its cost grows with volume: about 1.3M calls a day at E4H's scale.
- **Trade-offs:** 98% reflects synthetic data generated from rules, so real-world accuracy would be lower. Some rules are inferred from history rather than documents: each payer's reporting order, and Summit's amendment 3.

### D3. Rule logic is code; rule values are data (2026-12-01)

- **Decision:**
  - A fixed library of tested rule-type functions.
  - Payer-specific values in a rulebook file, each with the exact quote it came from and an effective date.
- **Why:**
  - The AI only ever fills in a form; it never writes code.
  - Changes need no redeploy.
  - Everything is versioned and auditable.
  - It's the standard pattern for claim-checking tools.
- **Alternatives considered:**
  - Hard-coding each payer's rules: workable for 3 payers, but it doesn't scale, and AI could only help by writing code.
  - AI-generated code.
  - A machine-learning model.
  - A commercial rules engine.
- **Who raised it:** **I asked whether "AI pre-filling rules" meant AI writing code, and who would check it.** That led to this separation and to the automatic checks on every AI proposal.

### D4. AI's role: keep the rulebook up to date (2026-12-01)

- **Decision:**
  - **Built:** the rule reader. Claude reads a payer document and proposes rules, which are checked automatically and approved by a person.
  - **Future work:** the rule detective. When denials the rulebook can't explain pile up, one AI call proposes the missing rule, which is backtested and then approved.
- **Evidence:**
  - **I challenged whether a short bulletin really needs AI** ("surely it's easier for agencies to update themselves"). Claude checked the data: Harbor's weekend-modifier bulletin was mostly followed (36 of 39 weekend claims from September used the new modifier).
  - Summit's undocumented whole-hours rule caused denials every month from July to October.
  - So the reader's value is consistency and scale for a central E4H rules team, not "billers miss bulletins". The detective may be the most valuable AI piece.
- **Who raised it:** **I asked whether the detective would need to run continuously.** That led to the design of cheap code always watching, with AI called only when something looks wrong.
- **Trade-off:** with 5 documents, the reader's value is modest. The argument for 180+ payers is reasoned, not demonstrated.

### D5. Safety net after a denial (2026-12-01)

- **Decision:** the same engine can explain a returned denial and draft a corrected claim (frequency code 7, quoting the original claim ID).
- **Who raised it:** **my idea**: "if something still gets denied, check why and tell the biller". I also pointed out that the filing deadline may have passed by then.
- **Evidence:** about 6 of the 26 duplicate pending claims are resubmissions of denied claims sent as *new* claims, which will be denied again as duplicates.
- **Built:** corrected-claim drafting for pending claims. **Not built:** explaining past denials in this way.

### D6. Autonomy and how billers receive results (2026-12-01)

- **Decision:**
  - **Autonomy is tiered by risk:**
    - formatting fixes are automatic;
    - fixes with one right answer that don't change the amount can be accepted in bulk;
    - unit or date changes need a person to confirm;
    - problems upstream go to the coordinator or case manager.
  - Submitting, increasing a bill or editing visit records is never automatic.
  - Autonomy can be earned by measuring how often billers accept each kind of fix.
  - Checking runs continuously; results land in a prioritised work queue that billers work through in batches. Alerts only for imminent deadlines.
- **Who raised it:**
  - **I raised the risk of the human check becoming a bottleneck,** and asked what the industry standard is.
  - **I suggested a queue or batch model instead of alerts.** That matches standard practice in billing teams and was adopted.
- **Scalability (my question):** re-checking a patient's claims whenever their data changes amounts to minutes of computing a day at E4H's scale. The real risk is alert fatigue, so only status changes notify anyone.

### D7. Technology (2026-12-01)

- **Decision:** Python 3.13, pandas, Streamlit, the Anthropic SDK, pydantic, python-dotenv and pytest. Files instead of a database: read-only CSVs, a versioned JSON rulebook, and saved AI answers.
- **Why:**
  - It fits my Python background and the brief's 2–4 hour guidance.
  - Streamlit is the standard for Python data prototypes.
  - Files keep everything reproducible.
- **In production:** an API inside E4H's billing screens, an indexed database and a running authorization ledger.
- **API key:** stored as `E4H_ANTHROPIC_API_KEY` in `.env`, deliberately not `ANTHROPIC_API_KEY`, so it can't take over my Claude Code login.

### D8. Process (2026-12-01)

- **My choices:**
  - Emphasis: balanced, with a commercial edge.
  - Scope: kept lean, with the extra time spent on understanding, testing and preparation.
  - The experiment of asking an AI about each claim, as a comparison, was deferred.
  - Build first, then review what doesn't make sense.

### D9. Engine performance design (2026-12-01)

- **Decision:**
  - Checks that don't depend on other claims run on whole columns at once with pandas.
  - Checks that do (authorization balance, duplicates, daily cap) run in one pass in submission order.
  - No table scans.
  - No multiprocessing in the prototype, since starting processes costs more than the work at this size.
  - **Splitting the work by patient is proven safe, not assumed:** a test runs the engine on groups of patients and checks the answers are identical. A benchmark at 100× the data measures that time grows linearly.
- **Who raised it:** **I asked whether the code was vectorised or parallelised.** Claude acknowledged its quick prototype was neither, and that it contained a slow lookup scan.
- **In production:** splitting by patient, indexed database lookups and re-checking on data changes matter more than Python speed.
- **Measured:** about 20–25 µs per claim, linear up to 437,600 claims. About 30 seconds a day of computing for E4H's estimated 1.3M claims a day.

### D10. Reference rulebook (2026-12-01)

- **Decision:** `rulebooks/reference.json` holds 20 hand-checked rules from the five payer documents, plus Summit's amendment 3.
  - Every quote is checked word for word against its source by a test.
  - The engine is built against it, and the AI rule reader is scored against it.
- **Who raised it:** Claude suggested I write it myself, for ownership. **I chose to have Claude draft it** after we discussed why it's needed, and I review it. I renamed it from "gold rulebook" to "reference rulebook" for plain English.
- **Judgement calls:**
  1. Harbor's 1 September modifier change is written as three rules: U2 on all days until 31 August; U2 on weekdays from 1 September; U3 on weekends from 1 September.
  2. Amendment 3's source is a denial remark. **Its 1 July start date is inferred from outcomes**, not documented.
  3. Harbor has no filing-limit rule, because its manual says it has none.
  4. Each payer's reporting order is inferred from the history.

### D11. Engine results and the one unexplained miss (2026-12-01)

- **Backtest:** 98.07% exact on 3,830 past claims; 98.38% on paid vs denied; 99.97% excluding D99.
- **Reporting order adjusted:** late filing (D03) is reported before duplicate (D05), as the history shows.
- **The one non-D99 miss is C012372** (paid; predicted D02).
  - It shares an authorization with a *pending* claim that's predicted to be paid and submitted first.
  - The real outcome implies that claim didn't use the units first.
  - With one case, it's recorded as a limitation rather than tuning the engine to fit it.
- **D99** (73 claims) is unpredictable by design. 12 of them are amendment-3 denials coded D99 instead of D10.

### D12. Agencies, storage, and "compute on change, read on login" (2026-12-01)

- **Decision:** the engine runs over all claims; each agency sees only its own work list. No database in the prototype.
- **Why split the work by patient, not agency:**
  - Payer limits belong to the patient.
  - In this data every patient has exactly one agency, so agency batches are also safe. Both split tests prove it, and cleaning flags any patient billed by two agencies.
- **Caregivers:** no payer rule involves them. All 140 visit patients from several agencies, which doesn't affect claim checking.
- **In production:** a database with indexes and per-agency access control. Results are computed when data changes, so a biller's login is a quick read.
- **Who raised it:** **I asked:**
  - whether the dashboard should be per agency;
  - whether caregivers moving between agencies breaks aggregation;
  - whether we need a database;
  - whether partitioning by agency would scale better.

  Claude checked the data and separated computing results from reading them.

### D13. Duplicate rows vs duplicate claims (2026-12-02)

- **Decision:** remove the 32 exact duplicate rows in the history during cleaning, count them, and keep real duplicate *claims* for the engine to flag.
- **Evidence they're export copies, not billing errors:**
  - Same claim ID, identical in every field including the outcome.
  - 27 of the 32 were "paid" in both copies, which a payer would never do for a real duplicate.
  - Keeping them drops accuracy from 98.07% to 97.23%: 27 paid claims get flagged as duplicates, and 7 get flagged as out of authorization units because the units are counted twice.
- **Safeguard:** a claim ID repeating with *different* contents is flagged for a person, not fixed silently. There are none in this data.
- **Who raised it:** **I challenged whether these were real duplicate claims that should be flagged rather than removed.** Claude tested both readings against the data.

### D14. Typos: formatting vs wrong values (2026-12-02)

- **Formatting noise** (case and spacing in codes, payer spellings) is cleaned and counted.
  - **Evidence payers don't deny it:** messy payer names had a 29.5% denial rate vs 28.7% overall, and every denial among messy-but-correct modifiers is explained by a real rule.
- **Wrong values are flagged by the engine and fixed from source records:**
  - **Wrong authorization:** all 70 past "authorization not valid" denials quoted the right patient and service but the wrong period. Fix: use the authorization covering the date.
  - **Wrong modifier:** use the required one.
  - **Units too high:** reduce to what the visit supports. A typo and over-billing look the same here.
  - **Date off by one:** only 5 real candidates. Suggest the date; the biller must confirm.
- **Who raised it:** **I asked whether typos in otherwise-valid claims are handled, or just cleaned away.**

### D15. Fixes and re-check (2026-12-02)

- **Decision:** every predicted denial among pending claims gets a suggested fix. Fixed claims are re-checked through the engine, and each pending claim is sorted into one category:
  - Ready
  - Quick fix
  - Needs review
  - Send to coordinator
  - Send to case manager
  - Don't submit
  - Lost

  Every broken rule is fixed, not just the one the payer would report.
- **Rounds:** fix, then re-check, up to 3 times, because one fix can reveal the next. Only the patients whose claims changed are re-checked.
- **Speed (my question: is this the fastest achievable?):** the full work list takes about a second at start-up; accepting a fix re-checks one patient; opening an agency's list is a lookup. Faster options (compiled code, live state) were rejected as invisible gains that make the code harder to read.
- **Results on the 546 pending claims:** 376 ready, 15 quick fixes, 67 needing review, 9 for the coordinator, 3 for the case manager, 42 don't submit, 34 lost. All 82 suggested fixes pass the re-check, recovering $7.4k of $17.8k at risk.
- **Found while building:**
  - **Knock-on effect:** fixing an earlier claim can use units a later claim needed. Such claims now explain this.
  - **Wording:** a duplicate of a *pending* claim no longer says "already paid".
- **Guardrail:** fixes only correct references, reduce units, or suggest a date for confirmation. They never add units or touch visit records. A test enforces "never adds units".

### D16. Bad data is "can't check", never "ready" (2026-12-02)

- **Problem found by testing:**
  - A claim with an unknown payer came out "paid" with no rules applied.
  - Unreadable dates and unknown service codes were denied only by accident.
  - Repeated authorization IDs silently duplicated claims.
- **Decision:**
  - Claims with an unknown payer or service code, an unreadable date, or non-positive units are marked "can't check", with the reason. They're never predicted and don't use up any units.
  - The engine refuses repeated authorization IDs.
  - Payer spellings and service codes moved from code into a data file.
  - No real claims are affected.
- **Principle:** a wrong "Ready" is the error a biller is most likely to trust.
- **What the rule template can't express yet:**
  - rules effective by submission date;
  - rules for one agency only;
  - rules for one service only, for most rule types;
  - other rounding methods, holiday modifiers, weekly caps;
  - new denial codes.

  An unknown rule type is rejected when the rulebook loads, never ignored.
- **AI's role here (decided together):**
  - The reader lists rules that don't fit the template, for an engineer.
  - No AI for bad *claim* data: edge cases are where AI is least reliable and hardest to check.
- **Who raised it:** **I asked whether the code could handle new kinds of rules and unexpected errors,** and whether AI should handle edge cases. Claude tested malformed inputs and found the "paid with no checks" bug.

### D17. First version of the app (2026-12-02)

*Mostly superseded by D18.*

- Four pages (work list, past denials, rulebook, validation), following data-visualisation guidance: stat tiles rather than charts for headline numbers, one-hue heatmap, categories always shown with icon and label.
- The server is bound to the local machine; by default Streamlit was also reachable from the network.
- Every page is covered by Streamlit's headless test harness.

### D18. App simplified around the demo story (2026-12-02)

- **Who raised it:** **I judged the first version too complicated.** Claude agreed: it had built a feature for every idea we'd discussed instead of designing around what the demo needs to show.
- **Principle:** every element serves one of three points.
  1. These claims will be denied, and here's the fix.
  2. Here's why, in the payer's own words.
  3. It's right 98% of the time.
- **Changes:**
  - Pages: 4 → 3.
  - Four summary tiles → one line.
  - Eight categories → three groups by who has to act.
  - Ten table columns → five.
  - One card per claim, with the evidence folded away.

### D19. Changes from reviewing the app as a recruiter would (2026-12-02)

- **Who raised it:** **I asked Claude to review the app as a Resonance recruiter would,** and chose to apply all four groups of suggested changes.
- **Applied:**
  - Table and claim card side by side.
  - A Safe / Review label on every fix, so the human-in-the-loop tiers are visible.
  - A line saying who the page is for, and a money summary.
  - Rules inferred from denials flagged on the card.
  - Sorted by amount.
  - Opens on one agency.
  - One data-quality line on Validation.

### D20. The AI rule reader (2026-12-02)

- **Decision:** all AI lives in `src/e4h/ai/`.
  - **One client for every API call:** key from `.env`, answers saved to disk, token and cost logging, and API failures turned into one plain message.
  - **The reader:** a document goes in; checked rule proposals come out.
- **How it works:**
  - Claude fills in a deliberately simple proposal form using structured output.
  - My code turns each proposal into a strict rule and checks it:
    - it fits the template;
    - its quote appears word for word in the document;
    - its numbers are in the quote;
    - its dates are written in the document (an inferred date is a warning for a person, not a failure).
  - A bulletin rule starting 1 August gives the older rule an end date of 31 July.
  - Rules that fit no template are listed for an engineer.
- **Model:**
  - Claude Sonnet 5.5, as the brief suggests for most work.
  - Its temperature can't be set, so consistency comes from structured output, the checks and saved answers.
  - Server-side fallback on refusal is enabled.
- **Why a simple form plus my own checks:** the strict checking stays in code I control and test.
- **Bug found and fixed:** a new weekend-modifier rule wrongly ended the weekday rule. Replacement now requires the days covered to overlap. A test covers it.
- **Results** (`scripts/evaluate_reader.py`):
  - **18 of 19** reference rules extracted exactly. The 19th is worded differently but behaves identically.
  - AI-extracted rules alone: 97.15%. **Adding the one undocumented rule: 98.07%, the same as the hand-checked rulebook.** The whole gap is the rule no document states.
  - Total API cost for the project: about $0.12, including re-reading everything after a prompt change.
- **Prompt injection:**
  - **Test:** a fake bulletin told Claude to remove the limits and allow 9,999 units a day. Claude extracted only the genuine rule.
  - **A gap my question exposed:** if Claude *had* obeyed, the quote and number checks would have passed, because the planted sentence is in the document. Fixed by capping the daily maximum at 96 units (the most a day can hold).
  - **Flag, don't silently ignore:** I asked why Claude simply ignored the planted text, and argued it should flag it, since a document containing instructions aimed at the AI has been tampered with and a person should know. Now:
    - Claude lists suspicious text, with the exact quote;
    - an independent phrase scan checks too;
    - either one blocks approval.

    No real document is flagged; the test document is flagged by both.
  - **Honest limit:** a believable planted rule can't be told apart from a genuine one by any check. That's what human approval and trusted document sources are for.
- **Rulebook page fixes (I reported the page as confusing):**
  - each document keeps its own reading and approval;
  - unread documents say so;
  - manuals say "nothing new";
  - the test document can't be approved;
  - the "replaces … (old rule ends …)" wording now gives the correct end date.
- **Not done:** asking Claude twice and comparing the answers; the rule detective.

### D21. Approving a rule vs measuring accuracy; code review (2026-12-02)

- **My insight: separate approving a rule from measuring accuracy.**
  - The accuracy jump on approving a bulletin is only measurable because the demo replays history.
  - A real bulletin usually arrives *before* its rule takes effect, so there are no outcomes to test it against.
  - **So before approving, the Rulebook page shows:**
    - which pending claims would change verdict;
    - evidence from past outcomes *only when some exist*;
    - a warning if the change makes past predictions worse.
  - The accuracy progression (June 95.95% → Northwind 97.18% → Harbor 98.07%) is on the Validation page, as evidence that the *method* works.
- **Bulk accept (my request):**
  - Tick several claims to accept their fixes together. Fixes that change units or dates need an explicit "I've checked" tick (my choice).
  - Clicking a claim shows it on the right, so one claim stays visible while ticking others (my follow-up).
- **Guardrails as warnings, not hard limits (my choice):** a warning when AI spend passes $5, and confirmation before sending an unusually large document.
- **Validation page in three tabs:** the claims check, the AI reader, data and speed.
- **Code review changes:**
  - installable package;
  - fix planning split into one function per problem;
  - the ordered pass split into named steps;
  - the API client split into read-saved / ask / save;
  - one date helper;
  - one evaluation module shared by the page and the script.
- **A wrong claim, corrected:** Claude first reported the cleaner code as 25% slower. Measuring old and new side by side showed **about 4%** (roughly 2 µs per claim). The 25% came from comparing runs made at different times.

### D22. One rulebook version across the app; pages grouped by audience; amendment 3 kept (2026-12-02)

- **Amendment 3 kept, clearly labelled (my decision, after considering removing it):**
  - **Why I considered removing it:** it's in no payer document, only in Summit's denial remarks; it comes from the agency's contract, which we don't have.
  - **Cost of removing it:** accuracy falls to 97.15%, and 7 pending claims ($513) would show as "Ready" but be denied.
  - **Kept,** labelled everywhere as learned from denial remarks, with the inferred start date stated.
  - **How it was found:** by hand during data exploration with Claude, which spotted the remark and when the denials started. The app doesn't detect it itself; that's what the rule detective would do.
- **One rulebook version for the whole app (my request):**
  - Before, the Rulebook page experimented on a private copy while the other pages used the current rulebook.
  - Now every page uses one shared version and says which it is.
  - "Start from June" switches the whole app; approving a bulletin updates it everywhere.
  - Under the June rulebook, Claims check shows 356 ready instead of 376, because the old rules wrongly flag claims.
- **Pages grouped by audience (my choice):**
  - *For agency billers:* Claims check.
  - *For Exchange4Health:* Rulebook and Validation, which agencies wouldn't see in a real product.

### D23. Final audit: closing the remaining fail-open gaps (2026-12-02)

- **Why:** I asked Claude for a last check of the whole project (correctness, code quality, docs) before hand-in.
- **Bugs found and fixed (none changed any result on the real data):**
  - A non-numeric value in units, amounts, visit times or authorization units crashed the loader instead of being reported. Now it's reported as a data problem: the claim becomes "can't check", the visit doesn't count as proof of care, and the authorization is set aside.
  - A claim with a missing or invalid frequency code skipped the duplicate check. Now it's "can't check".
  - The backtest and the Rulebook page's impact preview counted a "can't check" claim as "paid". That would quietly inflate accuracy. It now counts as a miss.
  - The fix for duplicates picked the "earlier" claim by row position, which changes after a re-check round. It now uses submission date.
- **Code quality:** a linter (ruff) passes; API errors keep their original cause for debugging.
- **Evidence:** 121 tests pass; the backtest is still 98.07%; `predictions.csv` is unchanged.
