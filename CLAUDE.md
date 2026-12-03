# Exchange4Health claims assistant: project guide

Take-home prototype for Resonance. A pre-submission claims checker for home care agency billers:
- A deterministic rules engine predicts payer denials and suggests verified fixes.
- An AI "rule reader" turns payer documents into rule proposals that a human approves.

The approved design is recorded in `DECISIONS.md` (a local file, kept out of the repo).

## Layout
- `data/raw/`: supplied synthetic data. **Read-only: never modify.** All cleaning happens in code (`src/e4h/load.py`).
- `src/e4h/`: application logic.
  - `load.py`: data cleaning
  - `rules.py`: the rule template (pydantic) and the quote check
  - `engine.py`, `fixes.py`, `backtest.py`
  - `text.py`: shared formatting (dates)
  - `ai/`: `client.py` (the only API caller), `reader.py` (rule reader), `evaluation.py` (measures the reader)
- `config/reference_data.json`: payer spellings and names, and known service codes (data, not code).
- `rulebooks/`: rulebooks as data.
  - `reference.json` is the hand-checked reference rulebook. Claude drafted it from the payer documents; the user reviews it. The AI rule reader is scored against it.
- `app/`: Streamlit UI.
  - `Home.py` is the entry point and sets up navigation by audience.
  - Pages: `pages/claims_check.py` (agency billers); `pages/rulebook.py` and `pages/validation.py` (Exchange4Health).
  - `shared.py` holds the one "rulebook in use" for the whole session, plus cached results per rulebook version.
- `tests/`: pytest.
- `scripts/benchmark.py`: scale benchmark (1×, 10× and 100× copies of the data).
- `scripts/evaluate_reader.py`: scores the AI rule reader against the reference rulebook, the backtest, and a prompt-injection test.
- `scripts/make_predictions.py`: writes `outputs/predictions.csv` (the hand-in file). A test fails if the saved file is out of date.
- `docs/design.md`: the design sketch (Mermaid diagram plus what is AI, rules or human).
- `outputs/ai_cache/`: cached Claude answers. Committed, so the demo runs without a key.
- `outputs/`: generated files (e.g. `predictions.csv`).

## Commands
- Install: `pip install -r requirements.txt` (also installs this project as the `e4h` package, editable)
- Activate the venv: `.\.venv\Scripts\Activate.ps1` (PowerShell)
- Run the tests: `python -m pytest`
- Run the app: `streamlit run app/Home.py`
  - **Restart the app after changing `src/` or `app/shared.py`.** Streamlit reloads page files but keeps imported modules in memory, so a running app shows stale code (e.g. "module 'shared' has no attribute …").

## Code style
- Write code a human can read top to bottom. Use small, single-purpose functions with plain names.
- One step per line. Don't cram several operations onto a line when spreading them out reads better at the same cost.
- Comments read like an engineer's own notes: *why* something is done, or a data quirk worth remembering. Don't narrate the obvious or write in a chatty, explanatory tone.
- Keep it as simple as possible while staying robust. No needless abstraction, classes or type gymnastics.

## Rules for working on this project
- **Rule logic is code; rule parameters are data.**
  - Payer-specific values live in `rulebooks/reference.json`, with source quotes.
  - Rule *types* are Python functions with unit tests.
- **Never use an LLM per claim.** Claim checking must stay deterministic. The LLM is used only to propose rulebook changes, and always behind validation plus human approval.
- **API key:** read only from `E4H_ANTHROPIC_API_KEY` in `.env`, via python-dotenv.
  - Never use the name `ANTHROPIC_API_KEY`.
  - Never print, log or commit the key.
- **Cache LLM responses** to disk so demos and tests don't re-spend credit and work offline.
- **Don't commit or push without the user's explicit approval.**
- **The user is learning:** explain significant code and design decisions in plain terms.
- **Keep the records current:**
  - `DECISIONS.md` (decisions, alternatives, evidence) and `LEARNING.md` (concepts).
  - Record the user's contributions only as they actually happened.
