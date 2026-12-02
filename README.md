# Claims check for Exchange4Health

A pre-submission claims check for home care agency billers, with an AI rule reader that keeps the payer rulebook up to date.

## The problem I chose

In the data pack, **29% of past claims were denied: $115k of $377k billed.** Exploring the data showed two things:

1. **Denials follow the payers' rules almost exactly.** A deterministic replication of the rules matches 98% of past outcomes. The rest is "contact payer" noise (D99) that no rule explains.
2. **The hard part is *knowing* the rules, not applying them.**
   - They're scattered across manuals and bulletins.
   - Two changed mid-year with effective dates.
   - One (Summit's whole-hours rule) is in no document at all, only in the payer's denial remarks.
   - Some checks depend on earlier claims: authorization balances and daily caps.

So I built two things:
- **A check that runs on every claim before it's sent and says exactly how to fix it.** That part is rule-based code.
- **An AI rule reader that turns payer documents into checked, cited rules** for a person to approve. That's where language understanding is genuinely needed.

**Left out on purpose:**
- Predicting D99 denials.
- Checks at scheduling or clock-out time.
- Automatic submission.
- Payroll.
- The "rule detective" that would learn undocumented rules from denials (see next steps).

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

- **Dates:** slashed dates are month-first (MM/DD/YYYY). In 606 of them the second number exceeds 12, and the first never does.
- **Exact duplicate rows** in the history (32) are export copies, not resubmissions. They're identical in every field, and 27 were "paid" twice.
- **Ordering:** claims are processed in submission order, with ties broken by claim ID. Pending claims draw on the same authorizations as the history.
- **Reporting order:** which code a payer reports when several rules break is inferred from history.
- **Summit's whole-hours rule** (contract amendment 3) applies from 1 July 2026. Both the rule and the date are inferred from denial remarks; no document states them.
- **Fixes:** a fix that reduces units is re-priced at the claim's own rate per unit.

## Limitations

- **Synthetic data,** as above.
- **The backtest validates rules only where outcomes exist after a rule's start date.** That's true here because the demo replays history. A bulletin for future dates is judged on its checks, and on outcomes as they arrive.
- **The rule template covers the rule types in the data.** A new kind of rule (e.g. by submission date, or for one agency) needs a new rule type in code. The reader lists such rules as "doesn't fit" rather than forcing them into the template.
- **A believable planted rule can't be told apart from a real one by any check.** That's why every rule change needs human approval and should only come from verified payer sources.
- **Prototype only:** files instead of a database, no user accounts or audit log, and accepted fixes last only for the session.

## Next steps

1. **Rule detective:** when denials the rulebook can't explain pile up for a payer, ask Claude for the missing rule and backtest it. On this data it would find Summit's whole-hours rule, the only gap between the AI rulebook and the hand-checked one. Because Exchange4Health sees every agency's denials, it could warn all agencies billing a payer within weeks.
2. **Check earlier in the process:** at scheduling (authorization balance, daily cap) and at clock-out (visit time vs planned units), where those problems are cheaper to fix.
3. **Production shape:**
   - an API inside Exchange4Health's billing screens;
   - an indexed database with a running authorization ledger;
   - results computed when data changes, not when someone logs in;
   - an audit log of approvals;
   - agencies uploading their contracts for the reader.
4. **Measure success after deployment:** clean-claim rate, denial rate, days to cash, and how often billers accept each kind of fix (so safe fix types can earn more autonomy).

## How I worked with Claude Code

I used Claude Code in VS Code throughout: to explore the data, write the code and tests, and run the app. The Claude API (Sonnet 5.5) is used inside the app for the rule reader. I used no other AI tools.

I made the decisions, and `DECISIONS.md` records each one with its evidence and who raised it. Some examples:
- **Reframing the work around fixes,** not just predictions.
- **Challenging whether duplicate rows were real duplicate claims.** We tested both readings.
- **Separating "approve a rule" from "measure accuracy",** since a new rule has no outcomes yet.
- **Insisting the AI flag planted instructions** rather than silently ignore them.
- **Keeping one rulebook version consistent across the whole app.**

Claude Code also got things wrong, and the tests or my questions caught them:
- An unknown payer came out as "paid" with no checks.
- A new weekend rule wrongly ended the weekday rule.
- An evaluation script blocked a correct rule for the wrong reason.
- A claimed 25% slowdown turned out to be measurement noise (4% when measured properly).
