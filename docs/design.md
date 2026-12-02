# Design sketch

![Design sketch](design.svg)

The same diagram as an image: [design.png](design.png) (for slides, or anywhere SVG won't open). Below is a version that GitHub draws from text, followed by what each part does.

**Blue** is rule-based code, **purple** is AI, **orange** is a human decision, **grey** is data.

```mermaid
flowchart LR
    subgraph DATA["Synthetic data pack (read-only)"]
        claims[("Claims<br/>3,830 past + 546 pending")]
        evv[("EVV visits")]
        auths[("Authorizations")]
        docs[/"Payer manuals<br/>and bulletins"/]
    end

    subgraph CHECK["Claims check: for agency billers"]
        load["Clean the exports<br/>duplicates, payer names,<br/>date formats"]
        engine["Rules engine<br/>1. column checks<br/>2. one pass in submission order<br/>(authorization balance, daily cap,<br/>duplicates)"]
        fixes["Fix planner<br/>one step per problem,<br/>then re-check the patient"]
        worklist["Work list<br/>Fix · Hand off · Don't submit"]
        accept{{"Biller accepts fixes<br/>(unit or date changes need<br/>an explicit tick)"}}
        batch[/"Ready-to-submit batch"/]
    end

    subgraph RULES["Rulebook: for Exchange4Health's rules team"]
        reader["AI rule reader<br/>Claude Sonnet 5.5,<br/>structured output"]
        auto["Automatic checks<br/>template · quote word for word ·<br/>numbers · dates · tampering"]
        preview["Impact preview<br/>pending claims that change;<br/>past outcomes, if any exist"]
        approve{{"Rules team approves"}}
        rulebook[("Rulebook<br/>rule type + values +<br/>exact quote, versioned")]
    end

    subgraph PROOF["Validation"]
        backtest["Backtest against<br/>3,830 past outcomes"]
    end

    claims --> load
    evv --> load
    auths --> load
    load --> engine
    rulebook --> engine
    engine --> fixes --> worklist --> accept --> batch

    docs --> reader --> auto --> preview --> approve --> rulebook
    engine --> backtest

    classDef data fill:#efefef,stroke:#c2c2c2,color:#191919
    classDef code fill:#cce3fd,stroke:#257de0,color:#191919
    classDef ai fill:#e6e0fb,stroke:#6a4ce2,color:#191919
    classDef human fill:#fde3d6,stroke:#f47230,color:#191919

    class claims,evv,auths,docs,rulebook,batch data
    class load,engine,fixes,worklist,auto,preview,backtest code
    class reader ai
    class accept,approve human
```

## What each part does

| Part | AI or rules? | Why |
|---|---|---|
| **Cleaning** | Rules | Formats and spellings are known; every fix is counted. Bad data is marked "can't check", never "ready". |
| **Rules engine** | Rules | Payer decisions follow exact rules and depend on earlier claims (authorization balances, daily caps, duplicates). Code is exact, free, the same every time, and auditable. It matches 98.07% of past outcomes. |
| **Fix planner** | Rules | Every fix (the right authorization, the required modifier, the units the visit supports) comes from a lookup. Each fix is re-checked before it's offered. |
| **Rule reader** | **AI** | Turning payer prose into precise rules is a language task. Claude fills in a fixed form; it never writes code or touches a claim. |
| **Automatic checks** | Rules | The AI's output is only trusted once code confirms the quote is in the document and its numbers and dates are really stated. Text aimed at the AI is flagged by Claude *and* by a phrase scan. |
| **Approvals** | **Human** | Rule changes affect every claim, and fixes change what an agency bills, so a person decides both. |

## Key design choices

- **Rule logic is code, rule values are data.** Payer-specific numbers live in the rulebook with their source quote. A new bulletin is a data change, not a code change.
- **The AI runs once per document, not once per claim.** Cost and latency scale with rule changes, not claim volume: about 1 cent per document.
- **All state belongs to a patient.** Checks can be split by patient across machines; a test proves splitting changes nothing. About 25 µs per claim, linear to 437,600 claims.
- **One rulebook version for the whole app.** Every page shows results for the same version, and the demo can roll back to June and replay the bulletins.
