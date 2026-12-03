# Claims check for Exchange4Health

A pre-submission claims check for home care agency billers, with an AI rule reader that keeps the payer rulebook up to date.

## The problem I chose

In the data pack, **29% of past claims were denied: $115k of $377k billed.** Exploring the data showed three things:

1. **Denials follow the payers' rules almost exactly.** A deterministic replication of the rules matches 98% of past outcomes. The rest is "contact payer" noise (D99) that no rule explains.
2. **Once you know a rule, checking claims against it is a job for code.** Most checks are simple, like "was the claim sent within 30 days of the visit?". A few depend on earlier claims, such as how many authorized units are left, so claims are worked through in the order they were sent.
3. **The hard part is knowing what the rules are, and that's where an LLM helps.**
   - Each payer writes its rules in plain prose, across its own manuals and bulletins.
   - The rules change: two changed mid-year, each from a set date.
   - One (Summit's whole-hours rule) isn't written down at all. It only appears in Summit's denial remarks.

Therefore, my proposed solution has two parts:
- **A check that runs on every claim before it's sent and says exactly how to fix it.** This is plain rule-based code, so it's fast and gives the same answer every time.
- **An AI rule reader that turns payer documents into checked, cited rules** for a person to approve. This is the only part that uses an LLM, because it means reading documents.

**Left out on purpose:**
- Predicting D99 denials.
- Checks at scheduling or clock-out time.
- Automatic submission.
- Payroll.
- Rule discovery: learning undocumented rules from denials (see next steps).

## What it does

`streamlit run app/Home.py` opens three pages, grouped by who would use them.

| Page | For | What you can do |
|---|---|---|
| **Claims check** | Agency billers | See every pending claim sorted into *Ready*, *Fix*, *Hand off* (coordinator, case manager) or *Don't submit* (duplicate, no recorded visit, past deadline). Click a claim for the problem, the payer's own words, the evidence and the fix. Tick several to accept fixes together; fixes that change units or dates need an explicit confirmation. Download the ready batch. |
| **Rulebook** | Exchange4Health's rules team | Have Claude read a payer document and propose rules, each quoting its source. See the automatic checks and the effect on pending claims *before* approving. "Start from June" rolls the whole app back to before the bulletins, so you can watch the reader bring it up to date. |
| **Validation** | Exchange4Health (and reviewers) | Accuracy, false alarms vs misses, the AI reader's measured results, data cleaning and speed. |

## How it works

![Design sketch](docs/design.svg)

More detail in [docs/design.md](docs/design.md): what's AI, what's rule-based, where a human decides, and why.

- **Rules engine** (`src/e4h/engine.py`): column-wide checks, then one pass in submission order for authorization balances, daily caps and duplicates.
  - Pending claims are checked together with the history, because they share authorizations.
  - When a claim breaks several rules, each payer's reporting order (inferred from history) picks the single code it reports.
- **Fixes** (`src/e4h/fixes.py`): one small function per problem. Every fix is re-checked by re-running the engine for that patient; a fix is only offered if the re-check says it will be paid.
- **Rulebook as data** (`rulebooks/reference.json`): rule *types* are tested code; payer-specific *values* are data, each with the exact quote it came from.
- **AI rule reader** (`src/e4h/ai/`):
  - Claude (Sonnet 5.5, structured output) fills in a simple proposal form.
  - Our own code then checks the template, that the quote appears word for word, the numbers and dates, and for tampering (Claude flags text aimed at it, and a phrase scan checks independently).
  - A person approves.
  - The AI is called once per document, never per claim, and answers are cached.
- **Fail-safe**: claims with an unknown payer, unreadable date or similar are marked "can't check", never "ready".

## Results

All measured on the synthetic data (`python scripts/evaluate_reader.py`, `python scripts/benchmark.py`, and the Validation page).

| | Result |
|---|---|
| Exact match with past outcomes (paid, or the right denial code) | **98.07%** (99.97% excluding D99) |
| Claims flagged that really were denied | **99.9%** (1 false alarm in 3,830) |
| Denials caught before submission | **94.4%**, i.e. $108,798 of $114,913 |
| Pending claims | 546: 376 ready, 82 fixable (fixes re-checked, ~$7.4k recovered), 88 can't be billed as they are |
| AI reader: reference rules reproduced exactly | **18 of 19** (the 19th is worded differently but behaves identically) |
| AI-extracted rules + the one undocumented rule | **98.07%**, the same as the hand-checked rulebook |
| Prompt-injection test document | Planted instructions flagged and not obeyed |
| Cost of reading all five payer documents | about $0.06 |
| Speed | about 25 µs per claim, growing linearly up to 437,600 claims |

**Caveat:** the data was generated from rules like these, so real-world accuracy would be lower. The part no rule explains (D99) is the more realistic signal.

`outputs/predictions.csv` has `claim_id,status,denial_code` for all 546 claims to check: 377 paid, 169 denied. Each claim is judged as it would be submitted, with no fixes applied.

## Run it

Requires Python 3.11+. On Windows, keep the project in a short folder path. Some files in the `anthropic` package have long names, and Windows' default 260-character path limit can break `pip install` in a deeply nested folder.

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt  # also installs this project as the e4h package
streamlit run app/Home.py        # opens http://localhost:8501
python -m pytest                 # 121 tests, about 40 s, no API key needed
```

**An API key is only needed to read *new* documents.** Claude's answers for the five payer documents and the test document are saved in `outputs/ai_cache/`, so the app, tests and scripts all run offline. To read new ones:
1. Copy `.env.example` to `.env`.
2. Set `E4H_ANTHROPIC_API_KEY`. The name is deliberately not `ANTHROPIC_API_KEY`, so it can't override a Claude Code login.

Other scripts:
- `python scripts/make_predictions.py`: rewrites `outputs/predictions.csv`.
- `python scripts/evaluate_reader.py`: the AI reader's measurements.
- `python scripts/benchmark.py`: speed at 1×, 10× and 100× the data.

## Assumptions

- **Exact duplicate rows** in the history (32) are export copies, not resubmissions. They're identical in every field, and 27 were "paid" twice.
- **Ordering:** claims are processed in the order they were submitted. Submission dates have no time of day, so claims sent on the same day are taken in claim ID order. This only matters when they compete for the same authorization units or daily cap. Pending claims draw on the same authorizations as the history.
- **Reporting order:** which code a payer reports when several rules break is inferred from history.
- **Summit's whole-hours rule** (contract amendment 3) applies from 1 July 2026. Both the rule and the date are inferred from denial remarks; no document states them.
- **Fixes:** a fix that reduces units is re-priced at the claim's own rate per unit.

## Limitations

- **Synthetic data,** as above.
- **The backtest validates rules only where outcomes exist after a rule's start date.** That's true here because the demo replays history. A bulletin for future dates is judged on its checks, and on outcomes as they arrive.
- **The rule template covers the rule types in the data.** A new kind of rule (e.g. by submission date, or for one agency) needs a new rule type in code. The reader lists such rules as "doesn't fit" rather than forcing them into the template.
- **A believable planted rule can't be told apart from a real one by any check.** That's why every rule change needs human approval and should only come from verified payer sources.
- **Prototype only:** files instead of a database, no user accounts or audit log, and accepted fixes last only for the session. Billers can accept suggested fixes but can't edit a claim by hand or override a warning.

## Next steps

1. **Rule discovery:** when denials the rulebook can't explain pile up for a payer, ask Claude for the missing rule and backtest it. On this data it would find Summit's whole-hours rule, the only gap between the AI rulebook and the hand-checked one. Because Exchange4Health sees every agency's denials, it could warn all agencies billing a payer within weeks.
2. **Fit it into the billing screens billers already use.** Exchange4Health already turns EVV visits into claims inside its own billing product, so the check belongs as a step in that flow, just before a batch goes to the payer, rather than as a separate website. I haven't seen those screens, so this is the shape rather than the detail:
   - each claim's result and suggested fix shown next to the claim;
   - billers can still edit a claim by hand, and it's re-checked straight away;
   - billers can submit despite a warning by giving a reason. Those overrides also show where the rulebook is wrong.
3. **Check earlier in the process:** at scheduling (authorization balance, daily cap) and at clock-out (visit time vs planned units), where those problems are cheaper to fix.
4. **Production shape:**
   - an API that the billing screens call;
   - a database that keeps a running balance for each authorization, updated as claims are paid, instead of replaying the whole history each time;
   - results computed when data changes, not when someone logs in;
   - an audit log of approvals and overrides;
   - agencies uploading their contracts for the reader.
5. **Measure success after deployment:** clean-claim rate, denial rate, days to cash, and how often billers accept each kind of fix (so safe fix types can earn more autonomy).

## How I worked with Claude Code

I used Claude Code in VS Code throughout, and the Claude API (Sonnet 5.5) inside the app for the rule reader. I used no other AI tools.

**How I split the work:** I set the direction, the constraints and the checks. Claude wrote most of the code, and I reviewed it until I could explain it.
- **Plan before code.** We explored the data and agreed the design in plan mode before writing any code. I kept a decision log throughout, with the evidence for each decision and who raised it.
- **Standing rules in `CLAUDE.md`,** which Claude follows every session:
  - rule logic in code, rule values in data;
  - no LLM call per claim;
  - simple, readable code: small functions, one step per line, no classes or abstraction unless they earn their place;
  - AI answers cached, the API key under its own name, and no commits without my approval.
- **Nothing counted as done until it was checked:** unit tests for each rule type (121 in total), a backtest against 3,830 past outcomes, and review passes I asked for (one as a Resonance reviewer would read it, then a final audit).

**Decisions I made, some examples:**
- **Reframing the work around fixes,** not just predictions.
- **Keeping rule logic in code and rule values in data,** after asking whether "AI pre-filling rules" meant AI writing code that nobody checks.
- **Asking whether the engine was vectorised or parallelised.** It wasn't, and it had a slow lookup scan. The rewrite checks whole columns at once, then makes one pass in submission order.
- **Challenging whether duplicate rows were real duplicate claims.** We tested both readings.
- **Separating "approve a rule" from "measure accuracy",** since a new rule has no outcomes yet.
- **Insisting the AI flag planted instructions** rather than silently ignore them.
- **Cutting the first version of the app back** to what the demo needs, and keeping one rulebook version consistent across it.

Claude Code also got things wrong, and the tests or my questions caught them:
- An unknown payer came out as "paid" with no checks. This was found when I asked whether the code could cope with unexpected input.
- A new weekend rule wrongly ended the weekday rule.
- An evaluation script blocked a correct rule for the wrong reason.
- A claimed 25% slowdown turned out to be measurement noise (4% when measured properly).
